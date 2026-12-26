"""Disposable Win32 editor and list. Never attach to a caller's desktop or open a file."""

from __future__ import annotations

import ctypes
import os
import threading
from concurrent.futures import Future
from contextlib import contextmanager
from ctypes import wintypes as w
from dataclasses import dataclass
from functools import lru_cache

from PIL import Image, ImageChops

from openskydive.backends.real import RealRuntime, _enable_dpi_awareness
from openskydive.backends.windows_text import notepad_range
from benchmarks.windows_private import FixtureReader, attach, run_isolated


SIZE = (768, 416)
BODY = (20, 66, 728, 326)  # left, top, width, height


@lru_cache(maxsize=1)
def _api():
    ui = ctypes.WinDLL("user32", use_last_error=True)
    ui.CreateWindowExW.argtypes = [
        w.DWORD, w.LPCWSTR, w.LPCWSTR, w.DWORD, *([ctypes.c_int] * 4),
        w.HWND, w.HMENU, w.HINSTANCE, w.LPVOID,
    ]
    ui.CreateWindowExW.restype = w.HWND
    ui.DestroyWindow.argtypes = [w.HWND]
    ui.ShowWindow.argtypes = [w.HWND, ctypes.c_int]
    ui.SetFocus.argtypes = [w.HWND]
    ui.GetFocus.restype = w.HWND
    ui.GetGUIThreadInfo.argtypes = [w.DWORD, w.LPVOID]
    ui.IsChild.argtypes = [w.HWND, w.HWND]
    ui.IsWindowVisible.argtypes = [w.HWND]
    ui.IsWindowEnabled.argtypes = [w.HWND]
    ui.GetWindowRect.argtypes = [w.HWND, ctypes.POINTER(w.RECT)]
    ui.SendMessageW.argtypes = [w.HWND, w.UINT, w.WPARAM, w.LPARAM]
    ui.SendMessageW.restype = ctypes.c_ssize_t
    ui.GetMessageW.argtypes = [ctypes.POINTER(w.MSG), w.HWND, w.UINT, w.UINT]
    ui.SetTimer.argtypes = [w.HWND, ctypes.c_size_t, w.UINT, w.LPVOID]
    ui.SetTimer.restype = ctypes.c_size_t
    ui.KillTimer.argtypes = [w.HWND, ctypes.c_size_t]
    ui.FillRect.argtypes = [w.HDC, ctypes.POINTER(w.RECT), w.HBRUSH]
    return ui


@lru_cache(maxsize=1)
def _graphics():
    gdi = ctypes.WinDLL("gdi32", use_last_error=True)
    gdi.CreateCompatibleDC.argtypes = [w.HDC]
    gdi.CreateCompatibleDC.restype = w.HDC
    gdi.CreateDIBSection.argtypes = [w.HDC, w.LPVOID, w.UINT, w.LPVOID, w.HANDLE, w.DWORD]
    gdi.CreateDIBSection.restype = w.HBITMAP
    gdi.SelectObject.argtypes = [w.HDC, w.HANDLE]
    gdi.SelectObject.restype = w.HANDLE
    gdi.DeleteObject.argtypes = [w.HANDLE]
    gdi.DeleteDC.argtypes = [w.HDC]
    gdi.SetViewportOrgEx.argtypes = [w.HDC, ctypes.c_int, ctypes.c_int, w.LPVOID]
    gdi.GetStockObject.restype = w.HANDLE
    gdi.CreateFontW.argtypes = [ctypes.c_int] * 5 + [w.DWORD] * 8 + [w.LPCWSTR]
    gdi.CreateFontW.restype = w.HFONT
    return gdi


@contextmanager
def _bitmap(gdi):
    """A fresh top-down RGB surface. No window DC or desktop pixels are read."""
    width, height = SIZE
    info = (w.DWORD * 10)(40, width, -height, (32 << 16) | 1)
    data = w.LPVOID()
    dc = gdi.CreateCompatibleDC(None)
    if not dc:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        bitmap = gdi.CreateDIBSection(dc, info, 0, ctypes.byref(data), None, 0)
        if not bitmap:
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            previous = gdi.SelectObject(dc, bitmap)
            if not previous:
                raise ctypes.WinError(ctypes.get_last_error())
            try:
                yield dc, data
            finally:
                gdi.SelectObject(dc, previous)
        finally:
            gdi.DeleteObject(bitmap)
    finally:
        gdi.DeleteDC(dc)


@dataclass(frozen=True)
class Window:
    parent: int
    heading: int
    body: int
    thread: int

    @property
    def identity(self):
        return self.parent, os.getpid()

    def owns_controls(self) -> bool:
        ui = _api()
        return (RealRuntime._window_identity(self.parent) == self.identity and ui.IsWindowVisible(self.parent)
                and all(ui.IsChild(self.parent, h) and ui.IsWindowEnabled(h) and ui.IsWindowVisible(h)
                        for h in (self.heading, self.body)))

    def focused(self) -> bool:
        from openskydive.backends.real import _GUITHREADINFO

        info = _GUITHREADINFO()
        info.cbSize = ctypes.sizeof(info)
        return bool(self.thread and self.owns_controls()
                    and _api().GetGUIThreadInfo(self.thread, ctypes.byref(info))
                    and info.hwndActive == self.parent and info.hwndFocus == self.body
                    and not info.hwndMenuOwner and not info.hwndMoveSize)

    def send(self, message: int, first: int = 0, last: int = 0) -> int:
        if not self.owns_controls():
            raise RuntimeError("Private control no longer belongs to the fixture")
        return _api().SendMessageW(self.body, message, first, last)

    def text(self) -> str:
        length = self.send(0x000E)  # WM_GETTEXTLENGTH
        if not 0 <= length <= 4096:
            raise RuntimeError("Invalid editor length")
        value = ctypes.create_unicode_buffer(length + 1)
        copied = self.send(0x000D, length + 1, ctypes.addressof(value))  # WM_GETTEXT
        if copied != length:
            raise RuntimeError("Editor changed while reading")
        return value.value.replace("\r\n", "\n").replace("\r", "\n")

    def items(self) -> tuple[str, ...]:
        count = self.send(0x018B)  # LB_GETCOUNT
        if not 0 < count <= 16:
            raise RuntimeError("Invalid list")
        values = []
        for index in range(count):
            length = self.send(0x018A, index)  # LB_GETTEXTLEN
            if not 0 < length <= 256:
                raise RuntimeError("Unexpected label")
            value = ctypes.create_unicode_buffer(257)
            if self.send(0x0189, index, ctypes.addressof(value)) != length:  # LB_GETTEXT
                raise RuntimeError("List changed while reading")
            values.append(value.value)
        return tuple(values)

    def row_at(self, x: int, y: int) -> int | None:
        # LB_ITEMFROMPOINT alone can return the nearest row for a blank area.
        hit = self.send(0x01A9, 0, (y << 16) | x)
        if hit < 0 or hit >> 16:
            return None
        rect = w.RECT()
        if (self.send(0x0198, hit, ctypes.addressof(rect)) != -1  # LB_GETITEMRECT
                and rect.left <= x < rect.right and rect.top <= y < rect.bottom):
            return hit
        return None

    def render(self) -> Image.Image:
        if not self.owns_controls():
            raise RuntimeError("Lost the private fixture window")
        ui = _api()
        gdi = _graphics()
        with _bitmap(gdi) as (dc, data):
            target = w.RECT(0, 0, *SIZE)
            if not ui.FillRect(dc, ctypes.byref(target), gdi.GetStockObject(0)):
                raise ctypes.WinError(ctypes.get_last_error())
            for item in (self.heading, self.body):
                box = w.RECT()
                if not ui.GetWindowRect(item, ctypes.byref(box)):
                    raise ctypes.WinError(ctypes.get_last_error())
                if not gdi.SetViewportOrgEx(dc, box.left, box.top, None):
                    raise ctypes.WinError(ctypes.get_last_error())
                # WM_PRINT, client and background only. Never send to a supplied handle.
                ui.SendMessageW(item, 0x0317, dc, 0x04 | 0x08)
            gdi.GdiFlush()
            pixels = ctypes.string_at(data, SIZE[0] * SIZE[1] * 4)
            return Image.frombytes("RGB", SIZE, pixels, "raw", "BGRX")


def _pump(ui, ready, stop, owner):
    # GetMessage dispatches sent messages inside User32. Returning to Python
    # before each EM_GETSEL can consume the controller's entire read budget.
    # A thread timer only wakes an idle queue to notice fixture shutdown.
    timer = ui.SetTimer(None, 0, 50, None)
    if not timer:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        msg = w.MSG()
        ready.set_result(owner)
        while not stop.is_set():
            result = ui.GetMessageW(ctypes.byref(msg), None, 0, 0)
            if result < 0:
                raise ctypes.WinError(ctypes.get_last_error())
            if not result:
                break
            if not msg.hWnd and msg.message == 0x0113 and msg.wParam == timer:  # WM_TIMER
                continue
            ui.TranslateMessage(ctypes.byref(msg))
            ui.DispatchMessageW(ctypes.byref(msg))
    finally:
        ui.KillTimer(None, timer)


def _serve(desktop, ready, stop, text: str, items: tuple[str, ...]):
    ui, gdi = _api(), _graphics()
    parent = font = None
    try:
        attach(desktop)
        ctypes.WinDLL("Msftedit.dll")
        # Topmost private popup at origin. UIA and the bitmap use the same physical pixels.
        parent = ui.CreateWindowExW(0x88, "STATIC", "", 0x80000000, 0, 0, *SIZE, None, None, None, None)
        if not parent:
            raise ctypes.WinError(ctypes.get_last_error())
        title = "File name" if items else "Document"
        heading = ui.CreateWindowExW(0, "STATIC", title, 0x50000000, 20, 14, 728, 36, parent, 1, None, None)
        kind = "LISTBOX" if items else "RICHEDIT50W"
        style = 0x101 if items else 0x04  # LBS_NOINTEGRALHEIGHT | LBS_NOTIFY, or ES_MULTILINE
        body = ui.CreateWindowExW(0, kind, "", 0x50000000 | style, *BODY, parent, 2, None, None)
        font = gdi.CreateFontW(-24, 0, 0, 0, 400, 0, 0, 0, 1, 0, 0, 0, 0, "Microsoft YaHei UI")
        if not heading or not body or not font:
            raise ctypes.WinError(ctypes.get_last_error())
        for handle in (heading, body):
            ui.SendMessageW(handle, 0x0030, font, 1)  # WM_SETFONT
        if items:
            for index, name in enumerate(items):
                value = ctypes.create_unicode_buffer(name)
                if ui.SendMessageW(body, 0x0180, 0, ctypes.addressof(value)) != index:  # LB_ADDSTRING
                    raise RuntimeError("Could not populate private list")
        else:
            value = ctypes.create_unicode_buffer(text)
            if not ui.SendMessageW(body, 0x000C, 0, ctypes.addressof(value)):  # WM_SETTEXT
                raise RuntimeError("Could not seed private editor")
            ui.SendMessageW(body, 0x00B1, 0, 0)  # EM_SETSEL
        ui.ShowWindow(parent, 4)  # SW_SHOWNOACTIVATE. Focus only the private child below.
        ui.SetFocus(body)
        if ui.GetFocus() != body:
            raise RuntimeError("Could not focus the private control")
        _pump(ui, ready, stop, Window(parent, heading, body, threading.get_native_id()))
    except Exception as exc:
        if not ready.done():
            ready.set_exception(exc)
        else:
            raise
    finally:
        if parent:
            ui.DestroyWindow(parent)
        if font:
            gdi.DeleteObject(font)


@contextmanager
def window(desktop, *, text: str = "", items: tuple[str, ...] = ()):
    if len(items) > 16 or any(not s or "\0" in s or len(s.encode("utf-16-le")) > 512 for s in items):
        raise ValueError("Private list labels must fit the readback buffer")
    ready = Future()
    stop = threading.Event()
    worker = threading.Thread(target=_serve, args=(desktop, ready, stop, text, items), daemon=True)
    worker.start()
    try:
        yield ready.result(timeout=5)
    finally:
        stop.set()
        worker.join(timeout=3)
        if worker.is_alive():
            raise RuntimeError("Private window failed to close")


async def check(desktop):
    """Compare a UIA read with Win32 rectangles, native selection and rendered pixels."""
    _enable_dpi_awareness()
    with window(desktop, text="One\n中文🐦") as editor:
        assert editor.focused() and editor.text() == "One\n中文🐦"
        before = editor.render()
        value = ctypes.create_unicode_buffer("First")
        editor.send(0x00B1, 0, 3)  # EM_SETSEL
        editor.send(0x00C2, 0, ctypes.addressof(value))  # EM_REPLACESEL
        assert editor.text() == "First\n中文🐦"
        diff = ImageChops.difference(before, editor.render()).getbbox()
        assert diff and diff[1] >= BODY[1], diff

    for sample in ("Draft", "A\n", "A\nB\nC", "汉字🐦\nEnglish", "word " * 28):
        with window(desktop, text=sample) as editor:
            def selection():
                return notepad_range(ctypes.windll.user32, editor.identity, editor.body, "Fixture")

            before = selection()
            assert before and before.length == len(sample.encode("utf-16-le")) // 2
            editor.send(0x00B1, 0x7FFFFFFF, 0x7FFFFFFF)
            assert selection() == before.prepared("ctrl+end")
            editor.send(0x00B1, 0, -1)
            selected = selection()
            assert selected == before.prepared("ctrl+a")
            value = ctypes.create_unicode_buffer("After🐦")
            editor.send(0x00C2, 0, ctypes.addressof(value))
            assert selected.accepts_insertion(selection(), value.value)
            assert editor.text() == value.value

    names = ("team.md", "team 2.md", "计划.txt", "team 12.md")
    with window(desktop, items=names) as listing:
        assert listing.focused() and listing.items() == names
        assert listing.row_at(20, BODY[3] - 1) is None
        assert listing.send(0x0188) == -1  # LB_GETCURSEL
        reader = FixtureReader(lambda: listing.identity, RealRuntime._top_window)
        reader.desktop = desktop
        try:
            assert await reader._call(lambda client, valid: valid(), 5)
            snapshot = await reader.observe(listing.identity, SIZE)
            assert snapshot.status == "ready", snapshot.status
            assert [row.name for row in snapshot.items] == list(names)
            for index, row in enumerate(snapshot.items):
                assert row.pattern == "SelectionItem" and row.state == 0
                x, y = row.center
                assert listing.row_at(x - BODY[0], y - BODY[1]) == index
                assert await reader.verify(snapshot, row)
            before = listing.render()
            assert listing.send(0x0186, 2) == 2  # LB_SETCURSEL
            assert listing.send(0x0188) == 2 and listing.items() == names
            assert not await reader.verify(snapshot, snapshot.items[2])
            after = await reader.observe(listing.identity, SIZE)
            assert [item.state for item in after.items] == [0, 0, 1, 0]
            assert ImageChops.difference(before, listing.render()).getbbox()
        finally:
            reader.close()
            if reader._thread:
                reader._thread.join(timeout=2)
                assert not reader._thread.is_alive()
    print("Passed: isolated rendering, editor replacement, native list hit testing and selection readback.")


if __name__ == "__main__":
    run_isolated(check)
