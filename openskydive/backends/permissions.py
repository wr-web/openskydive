"""Non-interactive desktop preflights. Never open a display, record a frame or request access."""

from __future__ import annotations

import ctypes
import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from functools import lru_cache

_GRAPHICS = "/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics"
_SERVICES = "/System/Library/Frameworks/ApplicationServices.framework/ApplicationServices"


@lru_cache(maxsize=2)
def _framework(path):
    # Cache the library only. Grants can change while a session is running.
    return ctypes.CDLL(path)


def _probe(path, name, *, options=False) -> bool | None:
    try:
        check = getattr(_framework(path), name)
        check.restype = ctypes.c_bool
        check.argtypes = [ctypes.c_void_p] if options else []
        return bool(check(None) if options else check())
    except (OSError, AttributeError, ValueError, ctypes.ArgumentError):
        return None


def mac_capture() -> bool | None:
    return _probe(_GRAPHICS, "CGPreflightScreenCaptureAccess")


def mac_access() -> dict[str, bool | None]:
    return {
        "screen": mac_capture(),
        "accessibility": _probe(_SERVICES, "AXIsProcessTrustedWithOptions", options=True),
        "post_events": _probe(_GRAPHICS, "CGPreflightPostEventAccess"),
    }


class _Rect(ctypes.Structure):
    _fields_ = [(key, ctypes.c_double) for key in ("x", "y", "width", "height")]


def mac_size() -> tuple[int, int] | None:
    """Match the main display's logical coordinates, without asking Finder for automation access."""
    try:
        graphics = _framework(_GRAPHICS)
        main = graphics.CGMainDisplayID
        main.argtypes = []
        main.restype = ctypes.c_uint32
        bounds = graphics.CGDisplayBounds
        bounds.argtypes = [ctypes.c_uint32]
        bounds.restype = _Rect
        rect = bounds(main())
        if rect.x == rect.y == 0 and 0 < rect.width <= 65535 and 0 < rect.height <= 65535:
            return int(rect.width), int(rect.height)
    except (OSError, AttributeError, ValueError, ctypes.ArgumentError):
        pass
    return None


@dataclass(frozen=True)
class LinuxSession:
    """Keep the exact display binding local. Tool discovery alone never selects a protocol."""

    kind: str
    display: str = field(repr=False)
    wayland: str = field(repr=False)
    selectors: tuple[str | None, ...] = field(repr=False)

    @property
    def capture_tools(self) -> tuple[str, ...]:
        if self.kind == "wayland":
            return ("grim", "gnome-screenshot")
        if self.kind == "x11":
            return ("gnome-screenshot", "scrot", "import")
        return ()


def linux_session(env: Mapping[str, str] | None = None) -> LinuxSession:
    env = os.environ if env is None else env
    session = env.get("XDG_SESSION_TYPE", "").strip().casefold()
    display = env.get("DISPLAY", "")
    wayland = env.get("WAYLAND_DISPLAY", "")
    # A descriptor is local to its parent. A subprocess could otherwise
    # interpret a reused descriptor or fall through to the inherited X server.
    if "WAYLAND_SOCKET" in env:
        kind = "unknown"
    elif wayland or session == "wayland":
        kind = "wayland"
    elif display.strip() and session in ("x11", ""):
        kind = "x11"
    else:
        kind = "unknown"
    selectors = tuple(env.get(key) for key in (
        "XDG_SESSION_TYPE", "XDG_SESSION_ID", "XDG_RUNTIME_DIR", "XAUTHORITY",
        "HOME", "DBUS_SESSION_BUS_ADDRESS", "WAYLAND_SOCKET",
    ))
    return LinuxSession(kind, display, wayland, selectors)


_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_TOKEN_QUERY = 0x0008
_TOKEN_INTEGRITY_LEVEL = 25
_GA_ROOT = 2
_ERROR_ACCESS_DENIED = 5
_HIGH_MANDATORY_RID = 0x3000
_CURRENT_INTEGRITY_RID: int | None = None


def _win_process_integrity_rid(handle: Any, advapi32: Any) -> int | None:
    """Read the mandatory integrity RID from a Win32 process handle."""
    token = ctypes.c_void_p()
    if not advapi32.OpenProcessToken(handle, _TOKEN_QUERY, ctypes.byref(token)):
        return None
    kernel32 = ctypes.windll.kernel32
    try:
        needed = ctypes.c_ulong(0)
        advapi32.GetTokenInformation(token, _TOKEN_INTEGRITY_LEVEL, None, 0, ctypes.byref(needed))
        if not needed.value or needed.value > 4096:
            return None
        buf = ctypes.create_string_buffer(needed.value)
        if not advapi32.GetTokenInformation(token, _TOKEN_INTEGRITY_LEVEL, buf, needed.value, ctypes.byref(needed)):
            return None
        # TOKEN_MANDATORY_LABEL starts with SID_AND_ATTRIBUTES { PSID Sid; DWORD Attributes; }.
        sid_ptr = ctypes.cast(buf, ctypes.POINTER(ctypes.c_void_p)).contents
        if not sid_ptr:
            return None
        count_ptr = advapi32.GetSidSubAuthorityCount(sid_ptr)
        if not count_ptr:
            return None
        sub_count = int(count_ptr.contents.value)
        if sub_count < 1:
            return None
        rid_ptr = advapi32.GetSidSubAuthority(sid_ptr, sub_count - 1)
        return int(rid_ptr.contents.value) if rid_ptr else None
    finally:
        kernel32.CloseHandle(token)


def _win_current_integrity_rid(advapi32: Any) -> int | None:
    global _CURRENT_INTEGRITY_RID
    if _CURRENT_INTEGRITY_RID is not None:
        return _CURRENT_INTEGRITY_RID
    kernel32 = ctypes.windll.kernel32
    kernel32.GetCurrentProcess.restype = ctypes.c_void_p
    rid = _win_process_integrity_rid(kernel32.GetCurrentProcess(), advapi32)
    if rid is not None:
        _CURRENT_INTEGRITY_RID = rid
    return rid


def _setup_win_uipi_protos(user32: Any, kernel32: Any, advapi32: Any) -> None:
    user32.GetWindowThreadProcessId.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_ulong)]
    user32.GetWindowThreadProcessId.restype = ctypes.c_ulong
    user32.GetAncestor.argtypes = [ctypes.c_void_p, ctypes.c_uint]
    user32.GetAncestor.restype = ctypes.c_void_p
    kernel32.OpenProcess.argtypes = [ctypes.c_ulong, ctypes.c_int, ctypes.c_ulong]
    kernel32.OpenProcess.restype = ctypes.c_void_p
    kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
    kernel32.CloseHandle.restype = ctypes.c_int
    advapi32.OpenProcessToken.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.POINTER(ctypes.c_void_p)]
    advapi32.OpenProcessToken.restype = ctypes.c_int
    advapi32.GetTokenInformation.argtypes = [
        ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p, ctypes.c_ulong, ctypes.POINTER(ctypes.c_ulong),
    ]
    advapi32.GetTokenInformation.restype = ctypes.c_int
    advapi32.GetSidSubAuthorityCount.argtypes = [ctypes.c_void_p]
    advapi32.GetSidSubAuthorityCount.restype = ctypes.POINTER(ctypes.c_ubyte)
    advapi32.GetSidSubAuthority.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
    advapi32.GetSidSubAuthority.restype = ctypes.POINTER(ctypes.c_ulong)


def win_window_elevated(hwnd: int | None) -> bool:
    """Return True if *hwnd* runs at a strictly higher integrity level than this process."""
    if os.name != "nt" or not hwnd:
        return False
    try:
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        advapi32 = ctypes.windll.advapi32
        _setup_win_uipi_protos(user32, kernel32, advapi32)
        my_rid = _win_current_integrity_rid(advapi32)
        if my_rid is None:
            return False
        my_pid = os.getpid()
        targets = [ctypes.c_void_p(int(hwnd))]
        root = user32.GetAncestor(targets[0], _GA_ROOT)
        if root and int(root) != int(hwnd):
            targets.append(ctypes.c_void_p(int(root)))
        seen_pids: set[int] = set()
        for handle in targets:
            pid = ctypes.c_ulong(0)
            user32.GetWindowThreadProcessId(handle, ctypes.byref(pid))
            pid_val = int(pid.value)
            if not pid_val or pid_val == my_pid or pid_val in seen_pids:
                continue
            seen_pids.add(pid_val)
            proc = kernel32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, 0, pid_val)
            if not proc:
                if ctypes.get_last_error() == _ERROR_ACCESS_DENIED and my_rid < _HIGH_MANDATORY_RID:
                    return True
                err_fn = getattr(kernel32, "GetLastError", None)
                if callable(err_fn) and int(err_fn()) == _ERROR_ACCESS_DENIED and my_rid < _HIGH_MANDATORY_RID:
                    return True
                continue
            try:
                other_rid = _win_process_integrity_rid(proc, advapi32)
            finally:
                kernel32.CloseHandle(proc)
            if other_rid is not None and other_rid > my_rid:
                return True
    except (OSError, AttributeError, ValueError, ctypes.ArgumentError):
        return False
    return False


def win_point_elevated(x: int, y: int) -> bool:
    """Return True if the window at screen point *(x, y)* is elevated above this process."""
    if os.name != "nt":
        return False
    try:
        user32 = ctypes.windll.user32

        class _Point(ctypes.Structure):
            _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]

        user32.WindowFromPoint.argtypes = [_Point]
        user32.WindowFromPoint.restype = ctypes.c_void_p
        hwnd = user32.WindowFromPoint(_Point(int(x), int(y)))
        if not hwnd:
            return False
        return win_window_elevated(int(hwnd))
    except (OSError, AttributeError, ValueError, ctypes.ArgumentError):
        return False
