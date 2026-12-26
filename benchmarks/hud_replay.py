"""Built HUD, real daemon sockets and isolated apps. No physical audio or desktop input."""

from __future__ import annotations

import argparse
import asyncio
import base64
import hashlib
import io
import json
import os
import platform
import re
import sys
import wave
from contextlib import AsyncExitStack, asynccontextmanager
from pathlib import Path
from types import SimpleNamespace

from aiohttp import web
from aiohttp.test_utils import TestServer

from benchmarks.browser_server import browser_origin
from benchmarks.continuous_smoke import loopback
from benchmarks.flash_compare import _percentiles
from benchmarks.run_info import revision
from benchmarks.voice_replay import whisper_endpoint
from openskydive.agent import AgentEngine
from openskydive.backends.virtual import VirtualDesktop, VirtualRuntime
from openskydive.config import Settings
from openskydive.gateway import AdapterRegistry, StepProviderAdapter, create_gateway_app
from openskydive.gateway.stt import GatewaySTT
from openskydive.providers.base import Provider
from openskydive.server import create_app
from openskydive.store import Store

DESKTOP = Path(__file__).parents[1] / "desktop"


def _script_literal(task: str) -> str:
    text = task.strip()
    match = re.search(r'"([^"]+)"', text)
    if match:
        return match.group(1)
    if text.lower().startswith("type:"):
        return text.split(":", 1)[1].strip()
    return ""


class Script(Provider):
    """Type a requested literal once. The independent assertion reads virtual Notes."""

    def __init__(self):
        super().__init__()
        self.tasks = []
        self.hold = False
        self.inference = asyncio.Event()
        self.late = 0
        self.gesture = None

    async def stream_raw(self, ctx):
        self.tasks.append(ctx.task)
        if self.hold:
            self.inference.set()
            try:
                await asyncio.sleep(15)
            except asyncio.CancelledError:
                # Simulate an uncooperative upstream that returns input after cancellation.
                self.late += 1
        literal = _script_literal(ctx.task)
        action = {"type": "type", "text": literal} if literal and not ctx.history else {"type": "done"}
        if self.gesture and not ctx.history:
            action = self.gesture
        yield json.dumps({"actions": [action]})


class Speech:
    def __init__(self):
        self.app = web.Application()
        self.app.router.add_get("/gateway/v1/audio/stream", self.stream)
        self.app.router.add_post("/{path:.*}", self.wav)
        self.peer = None
        self.transcript = ""
        self.http_status = 200
        self.media = asyncio.Event()
        self.flush_requested = asyncio.Event()
        self.bytes = 0

    async def stream(self, request):
        socket = self.peer = web.WebSocketResponse()
        await socket.prepare(request)
        await socket.send_json({"type": "ready", "backend": "fixture", "sample_rate": 16000})
        async for msg in socket:
            if msg.type == web.WSMsgType.BINARY:
                self.bytes += len(msg.data)
                self.media.set()
            elif msg.type == web.WSMsgType.TEXT and msg.json().get("type") == "flush":
                self.flush_requested.set()
        return socket

    async def wav(self, request):
        data = await request.read()
        assert b"RIFF" in data
        self.bytes += len(data)
        self.media.set()
        return web.json_response({"text": self.transcript}, status=self.http_status)

    async def finish(self, text):
        await self.peer.send_json({"type": "vad", "speaking": True})
        await self.peer.send_json({"type": "vad", "speaking": False})
        await self.peer.send_json({"type": "final", "text": text})


@asynccontextmanager
async def isolated_renderer(app, name="hud", width=421, height=540):
    """Mount a built page in a fresh loopback-only browser context."""
    from playwright.async_api import async_playwright

    built = DESKTOP / "dist"
    assert (built / f"{name}.html").is_file(), "Run npm --prefix desktop run build:web first"
    async with AsyncExitStack() as stack:
        app.router.add_static("/test-hud", built)
        origin = await stack.enter_async_context(browser_origin(app))
        driver = await stack.enter_async_context(async_playwright())
        options = {"channel": "msedge"} if sys.platform == "win32" else {}
        browser = await driver.chromium.launch(headless=True, chromium_sandbox=True, **options)
        stack.push_async_callback(browser.close)
        context = await browser.new_context(viewport={"width": width, "height": height}, permissions=[],
                                            accept_downloads=False, service_workers="block")
        stack.push_async_callback(context.close)
        errors = []

        async def isolate(route):
            if route.request.url.startswith(origin + "/"):
                await route.continue_()
            else:
                errors.append("unexpected nonlocal request")
                await route.abort()

        await context.route("**/*", isolate)
        page = await context.new_page()
        page.set_default_timeout(6500)
        page.on("pageerror", lambda error: errors.append(str(error)))
        await page.add_init_script(path=DESKTOP / "tests" / "hud-fixture.js")
        await page.goto(origin + f"/test-hud/{name}.html")
        try:
            yield page, browser.version
            assert not errors
        finally:
            await page.evaluate("rig.disconnect()")
            await page.goto("about:blank")


def observe_uploads(app) -> list[dict]:
    """Observe daemon-bound WAVs in memory. Do not intercept or alter replies."""
    uploads = []

    @web.middleware
    async def measure_upload(request, handler):
        if request.path != "/api/audio/transcribe" or request.method != "POST":
            return await handler(request)
        # aiohttp caches read(). Observe the original bytes without
        # intercepting the daemon's recognition or modifying a reply.
        item = {"wav": await request.read()}
        uploads.append(item)
        response = await handler(request)
        if response.status == 200:
            data = json.loads(response.body)
            if data.get("ok") is True and isinstance(data.get("text"), str):
                item["text"] = data["text"].strip()
        return response

    app.middlewares.append(measure_upload)
    return uploads


@asynccontextmanager
async def hud(transport="direct", mode="stream", auto=True, *, draft_asr: str = "", active_input=False,
              wait_ready=True, private_case=None, voice_lang="", policy: str = "balanced"):
    if voice_lang and (mode != "whisper" or not draft_asr):
        raise ValueError("Language hints require explicit draft file transcription")
    if private_case is not None and (active_input or draft_asr or sys.platform != "win32"):
        raise ValueError("Private control replays require Windows and the scripted recognizer")
    async with AsyncExitStack() as stack:
        if draft_asr:
            if auto or active_input or mode not in {"stream", "whisper"}:
                raise ValueError("External recognizers can only produce unsent drafts")
            speech = None
            address = whisper_endpoint(draft_asr) if mode == "whisper" else loopback(draft_asr)
            key = os.getenv("OPENSKYDIVE_ASR_TOKEN", "")
        else:
            speech = Speech()
            stt = await stack.enter_async_context(TestServer(speech.app))
            address, key = str(stt.make_url("/")), "fixture"
        settings = Settings(
            provider="mock", policy=policy, voice_input=mode, voice_auto_send=auto, stt_base_url=address,
            voice_lang=voice_lang, stt_api_key=key, local_fast_commands=False, step_delay_ms=0,
            cursor_speed=0, monitor="off", ui_settle=False, memory_enabled=False, record_trajectory=False,
        )
        script = Script()
        if transport == "gateway":
            registry = AdapterRegistry()
            registry.register(StepProviderAdapter(route="test-only", provider_factory=lambda: script))
            gateway = create_gateway_app(registry=registry, stt=GatewaySTT(backend="off"))
            api = await stack.enter_async_context(TestServer(gateway))
            settings.update({"gateway_url": str(api.make_url("/")), "gateway_profile": "step"})
        desktop = VirtualDesktop(active_app="notes", focus="notes:editor")
        if private_case is not None:
            from benchmarks.windows_apps import FILES
            from benchmarks.windows_apps.isolated import controls_fixture
            from openskydive.backends.real import _enable_dpi_awareness

            handle, case = private_case
            _enable_dpi_awareness()
            runtime = await stack.enter_async_context(controls_fixture(
                handle, case.app, case.initial, assisted=True, files=getattr(case, "files", FILES),
            ))
            desktop = None
            settings.update({"local_fast_commands": True, "local_macros": True, "grounding_anchor": True,
                             "vision_only": False, "windows_uia_actions": True})
        elif active_input:
            from benchmarks.windows_apps.browser import browser_fixture

            runtime = await stack.enter_async_context(browser_fixture())
        else:
            runtime = VirtualRuntime(desktop)
        store = Store(":memory:")
        engine = AgentEngine(settings, runtime, store, provider=script if transport == "direct" else None)
        app = create_app(settings, runtime=runtime, store=store, engine=engine, persist_settings=False)
        uploads = observe_uploads(app) if draft_asr and mode == "whisper" else []
        page, version = await stack.enter_async_context(isolated_renderer(app))
        try:
            if wait_ready:
                await page.wait_for_function("rig.toggle && document.querySelector('.pill-input')?.disabled === false")
            yield SimpleNamespace(
                page=page, desktop=desktop, engine=engine, model=script, speech=speech, browser=version, uploads=uploads,
                draft=page.locator(".pill-input"), review=page.locator(".review-value"),
                approve=page.locator(".confirm-box .allow"), decline=page.locator(".confirm-box .deny"),
            )
        finally:
            if engine.active:
                await engine.stop()


async def start_speech(test):
    await test.page.evaluate("rig.toggle()")
    await test.page.wait_for_function("rig.processor && document.querySelector('.mic-btn.recording')")
    await test.page.evaluate("rig.feed(0, 14)")


def _signal(pcm: bytes) -> bytes:
    """Trim only complete digital-zero samples at the ends of a PCM16 signal."""
    start = (len(pcm) - len(pcm.lstrip(b"\0"))) & ~1
    end = (len(pcm.rstrip(b"\0")) + 1) & ~1
    return pcm[start:end]


def _file_delivery(pcm: bytes, uploads: list[dict], draft: str) -> dict:
    """No waveform, destination, recognition text or error payload leaves this check."""
    text = uploads[0].get("text") if len(uploads) == 1 else None
    report = dict(uploads=len(uploads), finals=sum(bool(u.get("text")) for u in uploads),
                  pcm_matches=False, signal_matches=False, draft_matches=bool(text) and draft == text)
    if len(uploads) != 1:
        return dict(report, error="upload_count")
    try:
        raw = uploads[0]["wav"]
        with wave.open(io.BytesIO(raw), "rb") as audio:
            if (audio.getnchannels(), audio.getsampwidth(), audio.getframerate()) != (1, 2, 16000):
                raise ValueError
            actual = audio.readframes(audio.getnframes())
            if len(actual) != 2 * audio.getnframes() or len(raw) != 44 + len(actual):
                raise ValueError
    except (wave.Error, EOFError, ValueError):
        return dict(report, error="wav_format")
    signal = _signal(pcm)
    report.update(pcm_matches=actual == pcm, signal_matches=bool(signal) and _signal(actual) == signal,
                  uploaded_samples=len(actual) // 2, uploaded_sha256=hashlib.sha256(actual).hexdigest())
    return dict(report, error="recognizer" if text is None else "")


async def play_into_draft(page, mode: str, pcm: bytes, uploads: list[dict]) -> tuple[str, dict]:
    """Play synthetic callbacks into the built HUD. Never press a submit button."""
    await page.evaluate("rig.toggle()")
    await page.wait_for_function("rig.processor && document.querySelector('.mic-btn.recording')")
    file = mode == "whisper"
    result = await asyncio.wait_for(
        page.evaluate("args => rig.replayPcm(...args)", [base64.b64encode(pcm).decode("ascii"), file]),
        timeout=len(pcm) / 32000 + (35 if file else 10),
    )
    draft = await page.locator(".pill-input").input_value()
    if file:
        report = _file_delivery(pcm, uploads, draft)
        error = result["error"] or report["error"] or ("timing" if result["request_ms"] is None else "")
        result.update(report)
        result["error"] = error
    return draft, result


async def draft_replay(test, pcm: bytes) -> tuple[str, dict]:
    """Observe only the editable draft. Fail if any part of the UI starts a task."""
    if (not isinstance(test.engine.runtime, VirtualRuntime) or test.engine.settings.voice_auto_send
            or test.engine.settings.record_trajectory or test.engine.active):
        raise ValueError("Expected a virtual, idle draft-only test")
    draft, result = await play_into_draft(test.page, test.engine.settings.voice_input, pcm, test.uploads)
    if (test.model.tasks or test.engine.active or test.desktop.notes_text or test.desktop.messages
            or await test.page.evaluate("rig.actions.length || rig.sent.length || rig.events.includes('task')")):
        raise AssertionError("The HUD submitted a task during draft-only replay")
    return draft, result


async def interrupt(test, mode: str, phase: str, index: int) -> dict:
    """Give the real HUD two sub-threshold blocks, then one detecting block."""
    page, engine, script = test.page, test.engine, test.model
    script.hold = phase == "inference"
    script.inference.clear()
    before = script.late
    active = phase in {"typing", "hold"}
    prev_policy = engine.settings.policy
    if active:
        target = engine.runtime._page
        await target.evaluate("""() => {
            document.forms[0].reset();
            document.forms[0].elements.name.focus();
            window.received = [];
        }""")
        typing = phase == "typing"
        script.gesture = ({"type": "type", "text": "AB", "mode": "keystrokes", "interval_ms": 1000}
                          if typing else {"type": "key", "keys": "ctrl+a", "hold_ms": 10000})
        original = asyncio.create_task(engine.run_task('Type "AB"' if typing else "Press Ctrl+A"))
    elif script.hold:
        original = asyncio.create_task(engine.run_task('Type "retired"'))
        await asyncio.wait_for(script.inference.wait(), 4)
        await page.wait_for_function(
            "n => rig.events.filter(e => e === 'observation').length === n", arg=len(script.tasks),
        )
    else:
        engine.settings.policy = "strict"
        original = asyncio.create_task(engine.run_task('Type "rain"', source="voice"))
        await test.decline.wait_for()
    expected = f"Use a different field {index}"
    test.speech.transcript = expected
    try:
        await page.evaluate("rig.feed(0, 14); rig.feed(0.4, 2)")
        if active:
            await target.wait_for_function("n => window.received.length >= n", arg=1 if typing else 2, timeout=6000)
            await page.wait_for_function("n => rig.events.filter(e => e === 'task').length === n", arg=index + 1)
        assert not original.done() and await page.evaluate("rig.sent.length") == index
        await page.evaluate("rig.feed(0.4, 1)")
        result = await asyncio.wait_for(asyncio.shield(original), 4)
        assert result["status"] == "stopped" and result["stop_reason"] == "speech_onset"
        await test.decline.wait_for(state="hidden")
        if mode == "stream":
            await test.speech.finish(expected)
            await test.speech.peer.send_json({"type": "final", "text": "duplicate stale command"})
        else:
            await page.evaluate("rig.feed(0.4, 4); rig.feed(0, 23)")
        await page.wait_for_function("t => document.querySelector('.pill-input').value === t", arg=expected)
        await page.wait_for_function("n => rig.interrupts.length === n", arg=index + 1)
        metrics = await page.evaluate("""() => ({
            send: rig.interrupts.at(-1), callback: rig.callbackAcks.at(-1),
            sends: rig.sent.filter(x => x === "speech_interrupt").length,
            messages: rig.sent.length, actions: rig.actions.length
        })""")
        assert metrics["sends"] == metrics["messages"] == index + 1
        assert not test.desktop.notes_text and not test.desktop.messages
        assert not engine.active and test.speech.bytes
        assert not any(e["type"] == "done" for e in result["events"])
        extra = {}
        if active:
            from dataclasses import replace
            from benchmarks.windows_apps import FORM

            received = await target.evaluate("window.received")
            expected_input = ["input:A"] if typing else ["down:Control", "down:a", "up:a", "up:Control"]
            assert received == expected_input, received
            assert await engine.runtime.read() == replace(FORM, text="A" if typing else "")
            actions = [e["data"] for e in result["events"] if e["type"] == "action"]
            assert len(actions) == 1 and not actions[0]["ok"]
            assert len(script.tasks) == index + 1
            extra = {"page_events": received, "extra_input": 0, "missed_stop": False}
        else:
            assert metrics["actions"] == 0 and not any(e["type"] == "action" for e in result["events"])
        assert script.late - before == int(script.hold)
        assert metrics["callback"] >= metrics["send"] >= 0
        await test.draft.fill("")
        return {
            "callback_to_ack_ms": round(metrics["callback"], 3),
            "send_to_ack_ms": round(metrics["send"], 3),
            "late_proposals": script.late - before,
            **extra,
        }
    finally:
        engine.settings.policy = prev_policy
        if not original.done():
            await engine.stop()
            await asyncio.gather(original, return_exceptions=True)


def summary(rows: list[dict]) -> dict:
    return {
        "interrupts": len(rows),
        "late_proposals": sum(r["late_proposals"] for r in rows),
        **{key: _percentiles([r[key] for r in rows]) for key in ("callback_to_ack_ms", "send_to_ack_ms")},
    }


async def measure(mode: str, transport: str, phase: str, repetitions: int) -> dict:
    active = phase in {"typing", "hold"}
    async with hud(transport, mode, auto=False, active_input=active) as test:
        if active:
            # This independent event log is solely for the verifier. The model
            # receives the browser's normal pixel observations.
            await test.engine.runtime._page.evaluate("""() => {
                window.received = [];
                document.addEventListener("input", e => received.push("input:" + e.target.value));
                document.addEventListener("keydown", e => received.push("down:" + e.key));
                document.addEventListener("keyup", e => received.push("up:" + e.key));
            }""")
        await start_speech(test)
        if mode == "stream":
            await asyncio.wait_for(test.speech.media.wait(), 3)
        rows = [await interrupt(test, mode, phase, index) for index in range(repetitions)]
        return {
            "browser": test.browser, "mode": mode, "transport": transport, "phase": phase,
            "summary": summary(rows), "trials": rows,
        }


async def evaluate(repetitions: int, active_input: bool = False) -> dict:
    report = {
        **revision(), "level": "E0", "python": platform.python_version(),
        "os": [platform.system(), platform.version()], "sample_rate": 48000, "block_samples": 2048,
        "detection_blocks": 3, "runtime": "browser" if active_input else "virtual", "physical_microphone": False,
        "previews": False, "recognizer": "scripted", "model": "scripted", "groups": [],
    }
    cases = ([(t, p) for t in ("direct", "gateway") for p in ("typing", "hold")] if active_input else
             [("direct", "review"), ("direct", "inference"), ("gateway", "inference")])
    for mode in ("stream", "whisper"):
        for transport, phase in cases:
            group = await measure(mode, transport, phase, repetitions)
            report["groups"].append(group)
            print(mode, transport, phase, group["summary"], flush=True)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--active-input", action="store_true",
                        help="Interrupt ongoing page typing or a held chord in a local headless browser")
    parser.add_argument("--repetitions", type=int, default=20, help="Interruptions per group")
    parser.add_argument("--out", type=Path, required=True, help="New JSON file for all timing samples")
    args = parser.parse_args()
    if not __debug__:
        parser.error("Run without -O so every handoff and input invariant is checked.")
    if not 1 <= args.repetitions <= 200:
        parser.error("Use between one and 200 repetitions.")
    if args.out.exists():
        parser.error("Choose a fresh output file.")
    report = asyncio.run(evaluate(args.repetitions, active_input=args.active_input))
    with args.out.open("x", encoding="utf-8") as handle:
        json.dump(report, handle, indent=2)
        handle.write("\n")


if __name__ == "__main__":
    main()
