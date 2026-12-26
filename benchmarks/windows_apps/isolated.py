"""Controller adapter for private Win32 control trials. No real application or input APIs."""

from __future__ import annotations

import asyncio
import ctypes
import time
from collections import deque
from contextlib import asynccontextmanager
from ctypes import wintypes as w
from types import SimpleNamespace

from openskydive.actions import Action
from openskydive.backends.base import ActionResult, Runtime
from openskydive.backends.real import RealRuntime, _enable_dpi_awareness
from openskydive.backends.windows_text import notepad_range, short_document_text
from benchmarks.windows_private import FixtureReader
from . import FILES, State
from .runner import permitted
from .win32 import BODY, SIZE, Window, window


class _PinnedReader(FixtureReader):
    """Bind editor inspection to our specific keyboard-focus HWND, even on a hidden desktop."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.checks = deque(maxlen=24)

    async def activate(self, snapshot, target, allowed):
        # All input must pass through PrivateControls.execute and its envelope.
        return ActionResult(False, "UIA activation is excluded from private trials", cancelled=True)

    async def prepare_editor(self, window, handle):
        """Bind the private provider once. Do not cache a node or inspect a selection."""
        def ready(client, valid):
            if not valid() or self.foreground() != window or self.keyboard_focus(window) != handle:
                return False
            node = client.api.GetFocusedElement()
            if (not node or node.CurrentProcessId != window[1] or node.CurrentNativeWindowHandle != handle
                    or not valid()):
                return False
            pattern = node.GetCurrentPattern(client.u.UIA_TextPatternId)
            return bool(pattern and valid() and self.foreground() == window and self.keyboard_focus(window) == handle)

        return await self._call(ready, 5)

    async def _call(self, func, timeout):
        def invoke(client, valid):
            def focused():
                handle = self.keyboard_focus(self.foreground())
                return client.api.ElementFromHandle(handle) if handle and valid() else None

            # Keep production snapshot, pointer and text checks. Never ask COM
            # for a global focused element on a machine running other apps.
            class LocalClient:
                api = SimpleNamespace(GetFocusedElement=focused)

                def __getattr__(self, name):
                    return getattr(client, name)

            return func(LocalClient(), valid)

        # A failed observation and a failed post-dispatch read need different
        # investigations. Keep only the phase, elapsed time and deadline.
        phase = getattr(func, "__qualname__", "").split(".<locals>")[0].split(".")[-1]
        if phase not in {"prepare_editor", "observe", "verify", "editor_focus", "verify_insertion", "read_effect", "bind"}:
            phase = "other"
        started = time.perf_counter()
        available = False
        try:
            result = await super()._call(invoke, timeout)
            available = result is not None and result is not False
            return result
        finally:
            self.checks.append((phase, round((time.perf_counter() - started) * 1000, 1), round(timeout * 1000), available))


class PrivateControls(Runtime):
    """Expose only the test control to the same client gates used for native input."""

    mode = "real"  # Exercise native permissions. The report identifies this as an isolated fixture.
    SUPPORTED_ACTIONS = frozenset({"click", "key", "type", "ask", "noop", "done"})
    size = SIZE

    def __init__(self, desktop, fixture: Window, files: tuple[str, ...]):
        self.window = fixture
        self.files = files
        self.lost_focus = self.clicked = False
        self.denial_reason = ""
        self.editor_setup_ms: float | None = None
        self.range_checks_ms: deque[tuple[float, str]] = deque(maxlen=24)
        self.app = "explorer" if files else "notepad"
        self.controls = _PinnedReader(self.foreground_window_id, RealRuntime._top_window,
                                      keyboard_focus=self._keyboard_focus)
        self.controls.desktop = desktop

    def diagnostics(self, engine):
        """Describe fixture failures without event messages, labels, IDs or document contents."""
        session = engine.session
        keys = ("code", "cause", "category", "status", "ok", "planner", "step", "approved", "superseded")
        events = engine.store.get_events(session.id)
        return {
            "session": session.status, "stop": engine.stop_reason, "entry": session.text_verification,
            "selection": session.control_verification, "lost_focus": self.lost_focus, "clicked": self.clicked,
            "uia": self.controls.status, "count": self.controls.count, "denial": self.denial_reason,
            "checks_ms": list(self.controls.checks),
            "range_checks_ms": list(self.range_checks_ms),
            "events": [(e["type"], {k: e["data"][k] for k in keys if k in e["data"]}) for e in events],
        }

    def close(self):
        self.controls.close()
        if self.controls._thread:
            self.controls._thread.join(timeout=2)
            if self.controls._thread.is_alive():
                raise RuntimeError("UIA reader failed to exit")

    def start_esc_watcher(self, callback):
        # Never subscribe to input on another desktop. The caller can
        # terminate the bounded private process at any time.
        return lambda: None

    def current(self):
        if not self.window.focused():
            self.lost_focus = True
        return not self.lost_focus

    def foreground_window_id(self):
        return self.window.identity if self.current() else (0, 0)

    def foreground_window_title(self):
        return "Test folder" if self.files else "Fixture.txt - Notepad"

    def _keyboard_focus(self, identity):
        return self.window.body if self.current() and identity == self.window.identity else 0

    def editor_window_role(self, identity, editor):
        return "editor" if self.app == editor == "notepad" and self._keyboard_focus(identity) else "other"

    def notepad_selection(self, identity):
        if self.editor_window_role(identity, "notepad") != "editor":
            return None
        started = time.perf_counter()
        value = notepad_range(ctypes.windll.user32, identity, self.window.body, self.foreground_window_title())
        elapsed = round((time.perf_counter() - started) * 1000, 1)
        focused = self.current()
        # Keep timings out of observations and result rows. A missing range
        # is not proof of a timeout, even when the caller was descheduled.
        status = "available" if value is not None else "unavailable"
        self.range_checks_ms.append((elapsed, status if focused else "focus_lost"))
        return value if focused else None

    def checked_notepad_text(self, selection):
        if self.notepad_selection(selection.window) != selection:
            return None
        text = short_document_text(ctypes.windll.user32, selection)
        return text if self.notepad_selection(selection.window) == selection else None

    async def capture(self):
        if not self.current():
            raise RuntimeError("Lost private fixture")
        return self.window.render()

    async def read(self) -> State | None:
        """Independently read the full text or the selected index and complete list inventory."""
        if not self.current():
            return None
        if not self.files:
            return State(text=self.window.text())
        values = self.window.items()
        selected = self.window.send(0x0188)  # LB_GETCURSEL
        if not -1 <= selected < len(values):
            return None
        return State(selected=() if selected == -1 else (values[selected],), files_intact=values == self.files)

    async def execute(self, action: Action, *, target_guard=None, document_range=None, **_):
        if action.type in {"noop", "release"}:
            return ActionResult(True)
        # Native guards can ask the event loop for a fresh UIA hit. Run them
        # on a worker attached only to the private desktop.
        return await asyncio.to_thread(self._dispatch, action, target_guard, document_range)

    def _dispatch(self, action, guard, selection):
        def deny(reason):
            self.denial_reason = reason
            return ActionResult(False, "Private fixture rejected input", cancelled=True, code="trial_denied")

        if not permitted(action, self.app) or not self.current():
            return deny("input_envelope")
        if guard is not None and (not guard() or not self.current()):
            return deny("guard")
        if selection is not None and self.notepad_selection(self.window.identity) != selection:
            return deny("range")
        send = self.window.send
        if action.type == "click":
            x, y = action.x - BODY[0], action.y - BODY[1]
            if not (0 <= x < BODY[2] and 0 <= y < BODY[3]):
                return deny("outside_fixture")
            if self.files:
                if self.clicked:
                    return deny("second_click")
                index = self.window.row_at(x, y)
                if index is None:
                    return deny("outside_fixture")
                self.clicked = True
                if send(0x0186, index) != index:  # LB_SETCURSEL
                    return ActionResult(False, "Selection failed")
            else:
                point = w.POINT(x, y)
                offset = send(0x0427, 0, ctypes.addressof(point))  # EM_CHARFROMPOS
                if offset < 0:
                    return deny("outside_fixture")
                send(0x00B1, offset, offset)  # EM_SETSEL
        elif action.type == "key":
            key = action.keys.lower()
            if key == "ctrl+a":
                send(0x00B1, 0, -1)
            elif key in ("ctrl+home", "ctrl+end"):
                pos = 0 if key == "ctrl+home" else 0x7FFFFFFF
                send(0x00B1, pos, pos)
            else:
                return deny("unsupported_key")
        elif action.type == "type":
            value = ctypes.create_unicode_buffer(action.text)
            send(0x00C2, 0, ctypes.addressof(value))  # EM_REPLACESEL
        else:
            return deny("input_envelope")
        return ActionResult(True, "Sent to the isolated control")


@asynccontextmanager
async def controls_fixture(desktop, app: str, initial: State, *, files=FILES, assisted=False):
    if not desktop or app not in {"notepad", "explorer"} or (app == "explorer" and not files):
        raise ValueError("Missing private desktop or unsupported fixture")
    items = tuple(files) if app == "explorer" else ()
    with window(desktop, text=initial.text, items=items) as fixture:
        surface = PrivateControls(desktop, fixture, items)
        try:
            if assisted and app == "notepad":
                started = time.perf_counter()
                if not await surface.controls.prepare_editor(fixture.identity, fixture.body):
                    raise RuntimeError("Could not prepare the private UIA editor")
                surface.editor_setup_ms = round((time.perf_counter() - started) * 1000, 1)
            elif assisted and not await surface.controls._call(lambda client, valid: valid(), 5):
                raise RuntimeError("Could not prepare UIA")
            yield surface
        finally:
            surface.close()


async def run_batch(desktop, args, cases, recordings):
    """Entry point inside the isolated child. Never fall through to native applications."""
    from .__main__ import write_report

    if not desktop or not args.isolated or args.live or args.check_fixtures or args.check_speech:
        raise ValueError("Expected a private control trial")
    _enable_dpi_awareness()
    return await write_report(args, cases, recordings, desktop=desktop)
