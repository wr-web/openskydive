"""Exercise read-only Wayland on a private headless compositor without a session bus."""

from __future__ import annotations

import asyncio
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path


def isolated_env(root: Path) -> dict[str, str]:
    return {
        "PATH": "/usr/bin:/bin", "HOME": str(root), "TMPDIR": str(root),
        "XDG_RUNTIME_DIR": str(root), "XDG_CONFIG_HOME": str(root),
        "XDG_SESSION_TYPE": "wayland", "GDK_BACKEND": "wayland", "GSETTINGS_BACKEND": "memory",
        "LANG": "C.UTF-8", "NO_AT_BRIDGE": "1", "PYTHONNOUSERSITE": "1",
        "WLR_BACKENDS": "headless", "WLR_HEADLESS_OUTPUTS": "1",
        "WLR_LIBINPUT_NO_DEVICES": "1", "WLR_RENDERER": "pixman",
    }


def check_isolation(env) -> None:
    root = Path(env.get("TMPDIR", ""))
    name = env.get("WAYLAND_DISPLAY", "")
    if (not root.is_absolute() or root.resolve() != root or not root.name.startswith("osd-wayland-")
            or not root.is_dir() or root.stat().st_mode & 0o077 or root.stat().st_uid != os.getuid()
            or any(env.get(key) != str(root) for key in ("XDG_RUNTIME_DIR", "HOME", "XDG_CONFIG_HOME"))
            or any(key in env for key in ("DISPLAY", "XAUTHORITY", "WAYLAND_SOCKET", "SWAYSOCK",
                                          "DBUS_SESSION_BUS_ADDRESS", "AT_SPI_BUS_ADDRESS"))
            or env.get("WLR_BACKENDS") != "headless" or env.get("GDK_BACKEND") != "wayland"
            or env.get("XDG_SESSION_TYPE") != "wayland" or not re.fullmatch(r"wayland-[0-9]+", name)
            or (root / name).is_symlink() or not (root / name).is_socket()):
        raise RuntimeError("A private headless Wayland compositor is required")


async def probe() -> None:
    # No GTK or runtime imports until the private socket has been verified.
    check_isolation(os.environ)
    import gi

    gi.require_version("Gtk", "3.0")
    gi.require_version("Gdk", "3.0")
    from gi.repository import Gdk, Gtk

    from openskydive.actions import Action
    from openskydive.backends.real import RealRuntime

    window = Gtk.Window()
    assert window.get_display().__gtype__.name == "GdkWaylandDisplay"
    events = []
    window.add_events(Gdk.EventMask.BUTTON_PRESS_MASK | Gdk.EventMask.KEY_PRESS_MASK)
    for name in ("button-press-event", "key-press-event"):
        window.connect(name, lambda _window, event: events.append(event.type))
    style = Gtk.CssProvider()
    window.get_style_context().add_provider(style, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
    window.fullscreen()
    window.show_all()
    runtime = RealRuntime()

    async def expect_frame(color):
        style.load_from_data(("window { background: rgb(%d,%d,%d); }" % color).encode("ascii"))
        window.queue_draw()
        deadline = time.monotonic() + 6
        while time.monotonic() < deadline:
            while Gtk.events_pending():
                Gtk.main_iteration_do(False)
            await asyncio.sleep(.035)
            with await runtime.capture() as image:
                assert image.size == runtime.size == (800, 600)
                pixel = image.getpixel((400, 300))
                if all(abs(x - y) < 16 for x, y in zip(pixel, color)):
                    return
        raise AssertionError("The compositor did not present the expected fixture frame")

    try:
        await expect_frame((24, 180, 75))
        for action in (Action("click", x=400, y=300), Action("key", keys="space"),
                       Action("type", text="isolated"), Action("mouse_down", button="left")):
            result = await runtime.execute(action)
            assert result.cancelled and not result.ok and result.code == "permission_denied", result.code
        await runtime.release_inputs()
        assert runtime.held_inputs() == ((), False)
        await expect_frame((180, 32, 102))
        assert not events
        # Reuse the same relative name, but change only its parent directory.
        original = os.environ["XDG_RUNTIME_DIR"]
        with tempfile.TemporaryDirectory(dir=original) as other:
            os.environ["XDG_RUNTIME_DIR"] = other
            try:
                with await runtime.capture():
                    raise AssertionError("A changed runtime directory was accepted")
            except RuntimeError as exc:
                assert "session changed" in str(exc)
            finally:
                os.environ["XDG_RUNTIME_DIR"] = original
        await expect_frame((33, 104, 201))
        assert not events
    finally:
        window.destroy()
    print("Wayland: three independent frames, four input refusals, changed binding rejected")


def main() -> None:
    if not __debug__ or not sys.platform.startswith("linux") or os.getuid() == 0:
        raise RuntimeError("Use an unprivileged Linux worker with assertions enabled")
    with tempfile.TemporaryDirectory(prefix="osd-wayland-", dir="/tmp") as folder:
        root = Path(folder)
        env = isolated_env(root)
        config = root / "config"
        config.write_text("xwayland disable\noutput * mode 800x600\n", encoding="ascii")
        with subprocess.Popen(["sway", "-c", str(config)], env=env, cwd=root,
                              stdin=subprocess.DEVNULL, start_new_session=True) as compositor:
            try:
                deadline = time.monotonic() + 8
                while compositor.poll() is None and time.monotonic() < deadline:
                    sockets = [path for path in root.glob("wayland-*") if path.is_socket()]
                    if len(sockets) == 1:
                        env["WAYLAND_DISPLAY"] = sockets[0].name
                        break
                    time.sleep(.05)
                check_isolation(env)
                child = "import asyncio; from benchmarks.linux_wayland_smoke import probe; asyncio.run(probe())"
                subprocess.run([sys.executable, "-u", "-c", child], env=env, check=True, timeout=40)
            finally:
                if compositor.poll() is None:
                    compositor.terminate()
                    try:
                        compositor.wait(timeout=4)
                    except subprocess.TimeoutExpired:
                        compositor.kill()


if __name__ == "__main__":
    main()
