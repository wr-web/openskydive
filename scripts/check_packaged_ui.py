"""Verify the extracted Windows UI with its embedded daemon and a virtual desktop."""

from __future__ import annotations

import io
import json
from pathlib import Path
import secrets
import shutil
import subprocess
import sys
import urllib.parse
import urllib.request


def verify_editor(jpeg: bytes, text: str) -> None:
    """Run under the extracted Python. Only the observed virtual frame comes from the daemon."""
    from PIL import Image

    from openskydive.backends.base import encode_jpeg
    from openskydive.backends.virtual import VirtualDesktop

    def editor(data: bytes) -> bytes:
        with Image.open(io.BytesIO(data)) as image:
            if image.format != "JPEG":
                raise ValueError("Expected a virtual JPEG")
            return image.crop(VirtualDesktop.editor_rect()).tobytes()

    def expected(value: str) -> bytes:
        desktop = VirtualDesktop(active_app="notes", focus="notes:editor", notes_text=value)
        return editor(encode_jpeg(desktop.render()))

    actual = editor(jpeg)
    if actual != expected(text) or actual in (expected(""), expected(text + text)):
        raise ValueError("Packaged virtual Notes did not show exactly one copy of the requested text")


def verify_events(detail: dict, text: str) -> None:
    """Check both delivery and receipts. The separate image comparison verifies the effect."""
    session = detail["session"]
    events = detail["events"]
    tasks = [event["data"] for event in events if event["type"] == "task"]
    actions = [event["data"] for event in events if event["type"] == "action"]
    endings = [event["data"]["status"] for event in events if event["type"] == "session_end"]
    if (session["mode"] != "virtual" or session["status"] != "done" or endings != ["done"]
            or session["task"] != f"Write a note: {text}" or len(tasks) != 1
            or tasks[0]["source"] != "text" or tasks[0]["text"] != session["task"]):
        raise ValueError("Expected exactly one completed virtual keyboard task")
    if ([row["action"]["type"] for row in actions] != ["click", "type", "done"]
            or any(row["ok"] is not True for row in actions) or actions[1]["action"]["text"] != text):
        raise ValueError("Unexpected packaged virtual note actions")


def run_renderer(
    work: Path,
    package: Path,
    origin: str,
    task: str,
    env: dict[str, str],
    *,
    ui_port: int = 0,
    token: str = "",
) -> None:
    # Keep the deployed entry point intact. The test process cannot start the
    # production tray, register hotkeys, or launch another daemon.
    runtime = work / "test-runtime"

    def ignore(directory: str, _names: list[str]) -> set[str]:
        if Path(directory) == package / "resources":
            return {"app", "python"}
        return {"profile"} if Path(directory) == package else set()

    shutil.copytree(package, runtime, ignore=ignore)
    entry = runtime / "resources/app"
    entry.mkdir()
    (entry / "package.json").write_text(json.dumps({
        "name": "portable-check", "version": "0.0.0", "main": "index.cjs",
    }), encoding="utf-8")
    shutil.copyfile(Path(__file__).resolve().parents[1] / "desktop/tests/portable-smoke.cjs", entry / "index.cjs")
    profile = work / "electron-profile"
    profile.mkdir()
    status = work / "renderer-status"
    status.write_text("starting", encoding="utf-8")
    child_env = {
        k: v for k, v in env.items()
        if not k.startswith(("ELECTRON_", "NODE_", "CHROME_", "OPENSKYDIVE_"))
    }
    child_env.update(
        PROBE_APP=str(package / "resources/app"),
        PROBE_ORIGIN=origin,
        PROBE_TASK=task,
        PROBE_STATUS=str(status),
    )
    if ui_port:
        child_env["PROBE_UI_PORT"] = str(ui_port)
    if token:
        child_env["PROBE_TOKEN"] = token
    try:
        result = subprocess.run([
            runtime / "OpenSkydive.exe", f"--user-data-dir={profile}", "--disable-background-networking",
            "--disable-component-update", "--no-proxy-server", "--no-error-dialogs",
        ], cwd=runtime, env=child_env, timeout=55, creationflags=subprocess.CREATE_NO_WINDOW)
    except subprocess.TimeoutExpired as exc:
        stage = status.read_text(encoding="utf-8")
        raise RuntimeError(f"Packaged renderer check timed out at {stage}") from exc
    stage = status.read_text(encoding="utf-8")
    if result.returncode != 0 or stage != "completed":
        raise RuntimeError(f"Packaged renderer check failed at {stage} (exit={result.returncode})")


def check(
    work: Path,
    package: Path,
    python: Path,
    origin: str,
    env: dict[str, str],
    *,
    ui_port: int = 0,
    token: str = "",
) -> None:
    """Require a fresh profile and a virtual daemon before opening any hidden window."""
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    headers = {"Authorization": f"Bearer {token}"} if token else {}

    def get(path: str) -> bytes:
        request = urllib.request.Request(origin + "/api/" + path, headers=headers)
        with opener.open(request, timeout=10) as response:
            return response.read()

    if (json.loads(get("health"))["runtime"] != "virtual" or json.loads(get("sessions"))["sessions"]
            or (work / "profile/recordings").exists()):
        raise ValueError("Expected an unused virtual profile")
    if not (1 <= ui_port <= 65535):
        raise ValueError("Expected a valid loopback UI port for the packaged renderer check")
    text = "Portable " + secrets.token_hex(8)
    run_renderer(work, package, origin, f"Write a note: {text}", env, ui_port=ui_port, token=token)
    sessions = json.loads(get("sessions"))["sessions"]
    if len(sessions) != 1 or (work / "profile/recordings").exists():
        raise ValueError("Expected one isolated session with recording off")
    key = urllib.parse.quote(sessions[0]["id"], safe="")
    verify_events(json.loads(get("sessions/" + key)), text)
    subprocess.run([python, "-I", Path(__file__).resolve(), text], check=True, timeout=30, env=env,
                   cwd=work, input=get("frame.jpg"))
    print("Verified hidden Electron HUD, settings, overlay, virtual keyboard delivery and Notes pixels.")


if __name__ == "__main__":
    verify_editor(sys.stdin.buffer.read(), sys.argv[1])
