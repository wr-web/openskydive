"""The Wayland fixture must never connect to a developer's desktop."""

import os
import socket
import tempfile
from pathlib import Path

import pytest

from benchmarks.linux_wayland_smoke import check_isolation, isolated_env


def test_headless_compositor_drops_the_callers_display_and_bus(tmp_path, monkeypatch):
    sensitive = ("DISPLAY", "WAYLAND_DISPLAY", "WAYLAND_SOCKET", "XAUTHORITY", "SWAYSOCK",
                 "DBUS_SESSION_BUS_ADDRESS", "AT_SPI_BUS_ADDRESS", "GDK_BACKEND", "WLR_BACKENDS")
    for name in sensitive:
        monkeypatch.setenv(name, "foreign")
    env = isolated_env(tmp_path)
    assert "foreign" not in env.values()
    assert env["GDK_BACKEND"] == env["XDG_SESSION_TYPE"] == "wayland"
    assert env["WLR_BACKENDS"] == "headless" and env["WLR_RENDERER"] == "pixman"
    assert env["XDG_RUNTIME_DIR"] == str(tmp_path)
    with pytest.raises(RuntimeError, match="private headless"):
        check_isolation(env)


@pytest.mark.skipif(os.name != "posix", reason="A POSIX private directory and Unix socket are required")
def test_only_a_local_socket_in_the_private_directory_can_reach_gtk():
    # Use a short path so it fits the platform's Unix socket limit.
    with tempfile.TemporaryDirectory(prefix="osd-wayland-", dir="/tmp") as path:
        root = Path(path).resolve()
        env = isolated_env(root)
        env["WAYLAND_DISPLAY"] = "wayland-1"
        target = root / "wayland-1"
        with socket.socket(socket.AF_UNIX) as server:
            server.bind(str(target))
            check_isolation(env)
            (root / "wayland-2").symlink_to(target)
            (root / "wayland-3").touch()
            for key, value in (
                ("DISPLAY", ":100"), ("WAYLAND_SOCKET", "3"), ("SWAYSOCK", "/other"),
                ("DBUS_SESSION_BUS_ADDRESS", "foreign"), ("XAUTHORITY", "/Xauth"),
                ("XDG_RUNTIME_DIR", "/tmp"), ("HOME", "/other"), ("WLR_BACKENDS", "wayland"),
                ("XDG_SESSION_TYPE", "x11"), ("GDK_BACKEND", "x11"),
                ("WAYLAND_DISPLAY", str(target)), ("WAYLAND_DISPLAY", "../wayland-1"),
                ("WAYLAND_DISPLAY", "wayland-2"), ("WAYLAND_DISPLAY", "wayland-3"),
                ("WAYLAND_DISPLAY", "wayland-4"),
            ):
                with pytest.raises(RuntimeError, match="private headless"):
                    check_isolation({**env, key: value})
            root.chmod(0o750)
            with pytest.raises(RuntimeError, match="private headless"):
                check_isolation(env)
