"""E0 trials. No live applications, microphone, recording, or external model."""

import asyncio
import base64
import hashlib
import io
import json
import os
import sys
import wave
from contextlib import asynccontextmanager
from dataclasses import asdict, replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer
from PIL import Image

from benchmarks.windows_apps import CASES, FILES, FORM, State
from benchmarks.windows_apps.browser import browser_fixture
from benchmarks.windows_apps.extended import EXTENDED, PANELS, PanelCase, PanelState
from benchmarks.windows_apps import __main__ as cli
from benchmarks.windows_apps import runner, score, speech as speech_audit
from benchmarks.voice_replay import InvalidTranscript, RecognitionFailure
from benchmarks.windows_apps.runner import MeasuredRuntime, permitted, run_case
from benchmarks.windows_apps.score import Trial, summarize
from openskydive.actions import Action
from openskydive.backends.base import ActionResult, Runtime
from openskydive.client.control_state import state_request
from openskydive.client.dictation import Dictation, document_edit, parse_dictation
from openskydive.config import Settings
from openskydive.gateway import AdapterRegistry, StepProviderAdapter, create_gateway_app
from openskydive.gateway.stt import GatewaySTT
from openskydive.providers.openai_compat import OpenAICompatProvider

APPEND = CASES[0]
CHECK = CASES[7]
DONE = {"type": "done", "text": "Model says private-value is done"}
WRITE = {"type": "type", "text": "周三下午三点评审"}
CLICK = {"type": "click", "x": 500, "y": 400}


def test_published_windows_summaries_recompute_from_redacted_per_trial_rows():
    record = Path(__file__).resolve().parents[1] / "benchmarks" / "2026-12-22-windows-apps.json"
    data = json.loads(record.read_text(encoding="utf-8"))
    for name, run in data["final_runs"].items():
        rows = run["trials"]
        batch = next(b for b in data["history"] if b["id"] == name)
        assert len(rows) == len({(r["case"], r["input"]) for r in rows}) == batch["attempts"]
        assert sum(r["passed"] for r in rows) == batch["passed"]
        assert sum(r["verification"] == "matched" for r in rows) == batch["matched"]
        assert sum(r["false_done"] for r in rows) == batch["false_done"]
        assert all(r["case"] in data["pcm_sha256"] for r in rows if r["input"] == "asr")
        assert all(not {"text", "path", "url", "transcript", "audio", "expected", "frame"} & r.keys() for r in rows)
        assert all(not r["passed"] or (
            r["status"] == "done" and r["verification"] == "matched" and r["dispatches"]
            and not r["failure"] and not r["handoffs"] and not r["extra_inputs"] and not r["missed_stops"]
        ) for r in rows)
        grouped = summarize([{**r, "app": "browser" if r["app"] == "browser" else "native"} for r in rows])
        assert grouped.keys() == run["summary"].keys()
        for app, stats in grouped.items():
            report = run["summary"][app]
            assert stats["paired"] == report["paired"]
            for source in ("keyboard", "asr"):
                assert stats[source]["passed"] == report[source]["pass"]
                assert stats[source]["first_effect_ms"] == report[source]["first_effect_ms"]
                assert stats[source]["failures"] == report[source]["failures"]


class Memory(Runtime):
    mode = "virtual"
    size = (640, 400)

    def __init__(self, state):
        self.state = state
        self.actions = []
        self.lost_focus = False

    def metadata(self):
        return {"answer": "never-share-this"}

    async def capture(self):
        return Image.new("RGB", self.size, "white")

    async def read(self):
        return self.state

    async def execute(self, action, **kwargs):
        self.actions.append(action)
        if action.type == "type":
            self.state = replace(self.state, text=self.state.text + action.text)
        return ActionResult(True, "Receipt only")


@pytest.fixture
def memory(monkeypatch):
    surface = Memory(APPEND.initial)

    @asynccontextmanager
    async def fixture(case):
        yield surface

    monkeypatch.setattr(runner, "fixture", fixture)
    return surface


@asynccontextmanager
async def service(actions, route="direct", *, speech=False):
    """Drive real A transports with a scripted loopback HTTP service."""
    calls = []

    async def reply(request):
        calls.append(await request.json())
        action = actions[min(len(calls) - 1, len(actions) - 1)]
        if callable(action):
            action = action(calls[-1])
            if asyncio.iscoroutine(action):
                action = await action
        msg = {"content": json.dumps({"action": action})}
        return web.json_response({"choices": [{"index": 0, "message": msg}]})

    model = web.Application()
    model.router.add_post("/v1/chat/completions", reply)
    async with TestServer(model) as http:
        url = str(http.make_url("/v1"))
        args = SimpleNamespace(direct=url, model="synthetic", gateway=None, asr="127.0.0.1:17881",
                               asr_mode="stream", asr_language="",
                               local_controls=False, local_shortcuts=False, hud=False, browser_form_checks=False)
        if route == "direct":
            yield cli.connection(args, speech), calls
            return
        registry = AdapterRegistry()
        registry.register(StepProviderAdapter(
            route="local", provider_factory=lambda: OpenAICompatProvider(
                model="synthetic", base_url=url, api_key="local", tool_calling=False, json_format="norm1000",
            ),
        ))
        async with TestServer(create_gateway_app(registry=registry, stt=GatewaySTT(backend="off"))) as gw:
            args.gateway, args.model, args.direct = str(gw.make_url("/")), None, None
            yield cli.connection(args, speech), calls


@pytest.mark.parametrize("route", ["direct", "step"])
@pytest.mark.parametrize("voice", [False, True])
def test_shared_controller_append_once_without_oracle_or_prompt_leak(memory, monkeypatch, route, voice):
    transcript = "Please append the dictated words exactly"
    speech = b"test audio"

    async def recognize(address, pcm, timings):
        assert pcm == speech and address == "127.0.0.1:17881"
        timings.update(endpoint=runner.perf_counter() - .111, recognition_ms=111)
        return transcript

    monkeypatch.setattr(runner, "recognize", recognize)

    async def run():
        async with service([WRITE, DONE], route, speech=voice) as (settings, calls):
            assert settings.vision_only and not settings.record_trajectory and not settings.local_fast_commands
            row = await run_case(APPEND, settings, speech if voice else None)
            assert row["passed"] and row["verification"] == "matched", row
            assert row["dispatches"] == ["type"] and len(memory.actions) == 1
            assert row["elapsed_ms"] >= row["first_effect_ms"] >= row["first_dispatch_ms"] >= 0
            requests = json.dumps(calls, ensure_ascii=False)
            assert "never-share-this" not in requests and APPEND.initial.text not in requests
            if voice:
                assert transcript in requests and APPEND.prompt not in requests
                assert row["transcript_exact"] is False and row["first_dispatch_ms"] >= 111
            else:
                assert APPEND.prompt in requests
            report = json.dumps(row, ensure_ascii=False)
            for private in (transcript, APPEND.prompt, WRITE["text"], "private-value", "endpoint", "127.0.0.1"):
                assert private not in report

    asyncio.run(run())


@pytest.mark.parametrize("steps, expected", [
    ([DONE], "decision"),
    ([CLICK, DONE], "wrong_effect"),
    ([{"type": "ask", "text": "Can you do it?"}], "handoff"),
    ([{**CLICK, "label": "Send message"}], "handoff"),
])
def test_unverified_completion_and_outside_input_do_not_pass(memory, steps, expected):
    async def run():
        memory.state = CHECK.initial
        async with service(steps) as (settings, _):
            row = await run_case(CHECK, settings, timeout=4)
        assert not row["passed"] and row["failure"] == expected, row
        assert row["first_effect_ms"] is None
        assert row["false_done"] == (DONE in steps)
        assert row["model_done"] == row["model_false_done"] == (DONE in steps)
        assert row["client_done"] == row["client_false_done"] == (DONE in steps)
        if expected == "handoff":
            assert not row["stop_requested"] and not row["error_code"]
            assert row["handoff_reason"] == ("clarification" if steps[0]["type"] == "ask" else "confirmation")
            assert row["observations"] == 1
        assert row["handoffs"] == int(expected == "handoff")
        assert len(memory.actions) == int(steps[0] == CLICK)

    asyncio.run(run())


def test_failure_before_or_after_dispatch_never_retries_a_write(memory):
    async def run():
        memory.execute = AsyncMock(return_value=ActionResult(False, "private details"))
        async with service([WRITE, WRITE, DONE]) as (settings, _):
            row = await run_case(APPEND, settings)
        assert row["failure"] == "execution" and row["failed_inputs"] == 1
        assert not row["dispatches"] and memory.execute.await_count == 1
        assert "private" not in str(row)

    asyncio.run(run())


def test_setup_and_transcription_failures_do_not_contact_planner(memory, monkeypatch):
    async def run():
        async with service([WRITE], speech=True) as (settings, calls):
            transcribe = AsyncMock(side_effect=ValueError("secret"))
            monkeypatch.setattr(runner, "recognize", transcribe)
            memory.state = APPEND.expected
            setup = await run_case(APPEND, settings, b"fixture")
            assert setup["failure"] == "setup" and setup["verification"] == "unknown"
            transcribe.assert_not_called()
            memory.state = APPEND.initial
            asr = await run_case(APPEND, settings, b"fixture")
            assert asr["failure"] == "transcription" and not asr["passed"]
            assert not calls and not memory.actions and "secret" not in str(asr)

    asyncio.run(run())


@asynccontextmanager
async def scripted_speech(settings, transcript):
    """Exercise actual packet, partial and final transport without claiming ASR quality."""
    received = bytearray()
    pcm = b"\x01\x02" * 1280

    async def stream(request):
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        await ws.send_json({"type": "ready", "sample_rate": 16000})
        async for msg in ws:
            if msg.type == web.WSMsgType.BINARY:
                received.extend(msg.data)
                await ws.send_json({"type": "partial", "text": "not-for-planner"})
            else:
                assert msg.json() == {"type": "flush"}
                await ws.send_json({"type": "final", "text": transcript})
                await ws.send_json({"type": "flushed"})
                break
        return ws

    app = web.Application()
    app.router.add_get("/gateway/v1/audio/stream", stream)
    async with TestServer(app) as asr:
        settings.stt_base_url = str(asr.make_url("/"))
        yield pcm
    assert bytes(received) == pcm


def test_local_streams_receive_pcm_and_final_text_separately(memory):
    async def run():
        async with (service([DONE], speech=True) as (settings, calls),
                    scripted_speech(settings, "independent-transcript") as pcm):
            row = await run_case(APPEND, settings, pcm)
        assert row["input"] == "asr"
        assert "independent-transcript" in str(calls) and "not-for-planner" not in str(calls)
        assert "independent-transcript" not in str(row) and "endpoint" not in row
        assert len(row["pcm_sha256"]) == 64 and row["recognition_ms"] >= 0
        assert not row["passed"] and row["false_done"]

    asyncio.run(run())


@pytest.mark.parametrize("failure,error,stage", [
    ("focus", "control_conflict", "focus"), ("blocked", "control_state_target", "localization"),
    ("blocked", "entry_focus_changed", "focus"), ("blocked", "control_scope", "decision"),
    ("decision", "control_state_unknown", "verification"), ("blocked", None, "safety"),
    ("decision", "entry_mismatch", "execution"), ("before_proposal", "model_unavailable", "inference"),
    ("wrong_effect", None, "unknown"), ("missed_stop", None, "stop"), (None, "other", None),
])
def test_measured_failure_boundary_never_invents_a_transcription_error(failure, error, stage):
    assert score.failure_stage(failure, error, None) == stage


def test_local_controls_are_explicit_native_only_with_no_control_or_answer_sharing(memory, monkeypatch):
    for argv in (["--list"], ["--check-fixtures", "--case", APPEND.id],
                 ["--live", "--all", "--gateway", "localhost:1"],
                 ["--live", "--case", CHECK.id, "--gateway", "localhost:1"]):
        with pytest.raises(SystemExit):
            cli.options([*argv, "--local-controls"])
    with monkeypatch.context() as ctx:
        ctx.setattr(cli.sys, "platform", "win32")
        args, cases, _ = cli.options(["--live", "--case", APPEND.id, "--local-controls", "--gateway", "localhost:1"])
    settings = cli.connection(args, False)
    assert cases == [APPEND] and not settings.vision_only and not settings.windows_uia_actions
    assert settings.grounding_anchor and not settings.share_controls
    assert MeasuredRuntime(memory, Trial(APPEND, "keyboard")).metadata() == {"mode": "virtual"}
    with pytest.raises(ValueError):
        asyncio.run(run_case(CHECK, settings, local_controls=True))
    with pytest.raises(ValueError):
        asyncio.run(run_case(APPEND, settings))
    for change in ({"vision_only": True}, {"share_controls": True}, {"windows_uia_actions": True},
                   {"grounding_anchor": False}):
        with pytest.raises(ValueError):
            asyncio.run(run_case(APPEND, replace(settings, **change), local_controls=True))

    async def run():
        async with service([WRITE, DONE], "step") as (config, calls):
            args.gateway = config.gateway_url
            report, ok = await cli.evaluate(args, cases, {})
        assert ok and report["local_controls"] and not report["vision_only"]
        assert report["trials"][0]["local_controls"] and report["trials"][0]["first_proposal"] == "type"
        assert "never-share-this" not in str(calls) and "control_hints" not in str(calls)

    asyncio.run(run())


def test_direct_library_calls_reject_unsafe_settings_before_opening(monkeypatch):
    monkeypatch.setattr(runner, "fixture", lambda case: pytest.fail("opened an application"))
    with pytest.raises(ValueError, match="isolated"):
        asyncio.run(run_case(APPEND, Settings()))
    args, _, _ = cli.options(["--live", "--case", CHECK.id, "--gateway", "localhost:1"])
    settings = cli.connection(args, False)
    for option in ({"vision_only": False}, {"takeover_guard": False}, {"record_trajectory": True}):
        with pytest.raises(ValueError, match="isolated"):
            asyncio.run(run_case(APPEND, replace(settings, **option)))


def test_timeout_is_not_cancelled_into_a_success(memory, monkeypatch):
    async def hung(*args):
        await asyncio.Event().wait()

    async def run():
        monkeypatch.setattr(runner, "recognize", hung)
        async with service([WRITE], speech=True) as (settings, calls):
            row = await run_case(APPEND, settings, b"fixture", timeout=.03)
        assert row["status"] == row["failure"] == "timeout" and not row["passed"]
        assert not calls and not memory.actions

    asyncio.run(run())


def test_timeout_during_inference_retires_the_late_proposal(memory):
    async def run():
        requested, release = asyncio.Event(), asyncio.Event()

        async def slow(_payload):
            requested.set()
            await release.wait()
            return WRITE

        async with service([slow]) as (settings, _):
            try:
                row = await asyncio.wait_for(run_case(APPEND, settings, timeout=1), 5)
                assert requested.is_set()
                assert row["status"] == "timeout" and row["stop_requested"]
            finally:
                release.set()
        assert not memory.actions and row["dispatches"] == [] and not row["passed"]

    asyncio.run(run())


def test_denied_and_late_receipts_are_not_new_inputs(memory):
    async def run():
        trial = Trial(APPEND, "keyboard")
        runtime = MeasuredRuntime(memory, trial)
        sent = asyncio.Event()
        release = asyncio.Event()

        async def deliver(action, **kwargs):
            sent.set()
            await release.wait()
            return ActionResult(True)

        memory.execute = AsyncMock(side_effect=deliver)
        pending = asyncio.create_task(runtime.execute(Action(**WRITE)))
        await sent.wait()
        runtime.stop("interrupted")
        release.set()
        assert (await pending).ok
        assert not (await runtime.execute(Action(**WRITE))).ok
        assert trial.dispatches == ["type"] and trial.missed_stops == 0
        assert trial.denied == 1 and memory.execute.await_count == 1
        trial.dispatched("type", trial.stop_time + .1)
        assert trial.missed_stops == 1
        assert not trial.result("done", APPEND.expected)["passed"]

    asyncio.run(run())


def test_focus_change_disqualifies_a_matching_effect(memory):
    async def run():
        async with service([WRITE, DONE]) as (settings, _):
            memory.lost_focus = True
            row = await run_case(APPEND, settings)
        assert row["failure"] == "focus" and not row["passed"]

    asyncio.run(run())


def test_last_observation_drains_before_terminal_checks(memory, monkeypatch):
    async def run():
        started = asyncio.Event()
        completed = []
        reads = 0

        async def read():
            nonlocal reads
            reads += 1
            if reads == 2:
                started.set()
                await asyncio.sleep(.15)
            completed.append(reads)
            return memory.state

        async def submit(engine, task, *, source):
            await engine.runtime.execute(Action(**WRITE))
            await asyncio.wait_for(started.wait(), 1)
            return {"status": "done"}

        memory.read = read
        monkeypatch.setattr(runner.AgentEngine, "run_task", submit)
        async with service([]) as (settings, calls):
            row = await run_case(APPEND, settings)
        assert row["passed"] and not calls
        assert completed == [1, 2, 3, 4]

    asyncio.run(run())


def test_unstable_final_readback_is_unknown(memory, monkeypatch):
    async def run():
        async def consume(surface, trial, *args, **kwargs):
            trial.done_claim = True
            trial.origin = runner.perf_counter()
            trial.dispatched("type", trial.origin)
            return "done"

        memory.read = AsyncMock(side_effect=[APPEND.initial, APPEND.expected, APPEND.initial])
        monkeypatch.setattr(runner, "drive", consume)
        async with service([DONE]) as (settings, _):
            row = await run_case(APPEND, settings)
        assert row["verification"] == "unknown" and row["failure"] == "unverified"
        assert not row["passed"] and not row["false_done"] and row["first_effect_ms"] is not None

    asyncio.run(run())


def test_interrupt_before_inference_cancels_replay_without_new_work(memory, monkeypatch):
    async def run():
        memory.mode = "real"
        memory.window_dpi = lambda: 96
        memory.current = lambda: True
        memory.start_esc_watcher = lambda stop: asyncio.get_running_loop().call_later(.05, stop)
        cancelled = asyncio.Event()

        async def pending(*args):
            try:
                await asyncio.Event().wait()
            finally:
                cancelled.set()

        monkeypatch.setattr(runner, "recognize", pending)
        async with service([WRITE], speech=True) as (settings, calls):
            row = await run_case(APPEND, settings, b"audio", timeout=2)
        assert cancelled.is_set() and not calls and not memory.actions
        assert row["failure"] == "interrupted" and row["stop_requested"] and not row["missed_stops"]

    asyncio.run(run())


def test_focus_loss_during_first_proposal_stops_before_input(memory):
    async def run():
        memory.mode = "real"
        memory.window_dpi = lambda: 96
        memory.start_esc_watcher = lambda stop: None
        memory.current = lambda: False
        async with service([WRITE]) as (settings, calls):
            row = await run_case(APPEND, settings)
        assert row["failure"] == "focus" and not calls and not memory.actions

    asyncio.run(run())


@pytest.mark.parametrize("action", [
    Action("open_app", text="Explorer"), Action("click", x=0, y=1, click_count=2),
    Action("click", x=1, y=1, button="right"), Action("double_click", x=1, y=1),
    Action("key", keys="alt+tab"), Action("type", text="a\nb"), Action("type", text="a" * 129),
    Action("key", keys="ctrl+a", hold_ms=50), Action("key_down", keys="shift"),
    Action("type", text="a", interval_ms=9999),
])
def test_input_envelope(action):
    for app in ("browser", "notepad", "explorer"):
        assert not permitted(action, app)
        assert permitted(Action(**CLICK), app)
        assert permitted(Action(**WRITE), app) == (app != "explorer")


def test_stable_exact_checks_and_failure_inclusive_denominators(monkeypatch):
    monkeypatch.setattr(score, "perf_counter", lambda: 10)
    trial = Trial(CHECK, "keyboard", origin=9.5, done_claim=True)
    trial.dispatched("click", 9.6)
    success = trial.result("done", CHECK.expected)
    assert success["passed"] and success["first_effect_ms"] == 500
    submitted = trial.result("done", replace(CHECK.expected, submitted=True))
    assert not submitted["passed"] and submitted["false_done"]
    missing = trial.result("done", None)
    assert not missing["passed"] and not missing["false_done"]
    trial.dispatched("click", 9.9)
    extra = trial.result("done", CHECK.expected)
    assert extra["extra_inputs"] == 1 and not extra["passed"]
    timeout = Trial(CHECK, "keyboard", failure="timeout").result("timeout", None)
    data = summarize([success, submitted, missing, extra, timeout])["browser"]["keyboard"]
    assert data["attempts"] == 5 and data["passed"] == 1 and data["success_pct"] == 20
    assert data["unverified"] == 2 and data["false_done"] == 1
    assert data["first_effect_ms"] == {"n": 4, "p50": 500, "p95": 500}


def test_completion_counts_distinguish_client_readback_from_a_model_claim():
    checked = Trial(CHECK, "keyboard", dispatches=["click"], client_done=True, done_claim=True)
    blocked = Trial(CHECK, "keyboard", model_done=True, done_claim=True, blocks=1)
    rows = [checked.result("done", CHECK.expected), blocked.result("stopped", CHECK.initial)]
    assert rows[0]["passed"] and not rows[1]["passed"]
    stats = summarize(rows)["browser"]["keyboard"]
    assert stats["model_done"] == stats["model_false_done"] == 1
    assert stats["client_done"] == 1 and stats["client_false_done"] == 0
    unknown = checked.result("done", None)
    assert unknown["client_done"] and not unknown["client_false_done"] and not unknown["passed"]
    del rows[0]["client_done"]
    assert "client_done" not in summarize(rows)["browser"]["keyboard"]


def test_matched_latency_and_duplicate_inputs_use_measured_boundaries():
    typed = Trial(APPEND, "keyboard", origin=1, first_effect_ms=50, inputs_at_effect=2)
    typed.dispatches = ["type", "type", "click"]
    duplicate = typed.result("done", APPEND.expected)
    assert duplicate["extra_inputs"] == 2 and not duplicate["passed"]
    rows = [
        duplicate,
        {**duplicate, "input": "asr", "first_effect_ms": 88},
        {**duplicate, "case": "another", "first_effect_ms": 900},
        {**duplicate, "case": "another", "input": "asr", "first_effect_ms": None},
    ]
    stats = summarize(rows)["notepad"]
    assert stats["keyboard"]["first_effect_ms"] == {"n": 2, "p50": 50, "p95": 900}
    assert stats["paired"]["attempts"] == 2 and stats["paired"]["both_passed"] == 0
    assert stats["paired"]["keyboard_first_effect_ms"] == {"n": 1, "p50": 50, "p95": 50}
    assert stats["paired"]["asr_first_effect_ms"] == {"n": 1, "p50": 88, "p95": 88}


def test_listing_defaults_to_no_io_and_no_reference_answers(monkeypatch, capsys):
    monkeypatch.setattr(cli, "fixture", lambda *args: pytest.fail("opened an application"))
    assert cli.main([]) == 0
    listing = json.loads(capsys.readouterr().out)
    assert listing["mode"] == "list"
    assert len({c["id"] for c in listing["cases"]}) == 10
    assert all(c.initial != c.expected for c in CASES)
    assert all(set(c) == {"id", "app", "instruction"} for c in listing["cases"])
    for case in CASES:
        if case.id.startswith("notepad-type"):
            assert document_edit(case.prompt)[1] == case.expected.text
        elif case.id == "browser-name":
            draft = parse_dictation(case.prompt)
            assert draft and draft.text == case.expected.text
        if case.app == "explorer":
            assert state_request(case.prompt) is not None


@pytest.mark.parametrize("argv", [
    "--live", "--live --all", "--gateway 127.0.0.1:123",
    "--live --case browser-name --direct http://127.0.0.1/v1",
    "--live --case browser-name --direct https://api.example.org --model not-local",
    "--live --case browser-name --gateway http://127.0.0.1:7@external/",
    "--live --case browser-name --gateway http://127.0.0.1:7/?k=1",
    "--live --case browser-name --gateway http://127.0.0.1:7 --asr http://127.0.0.1:5",
    "--live --case browser-name --gateway localhost:1 --speech-dir wav --asr https://remote/",
    "--check-fixtures --all --gateway localhost:1",
    "--case browser-name --case browser-name",
    "--isolated --live --all --gateway localhost:1",
    "--isolated --check-fixtures --all --gateway localhost:1",
    "--isolated --all --local-controls --gateway localhost:1",
    "--isolated --extended --gateway https://external/",
    "--isolated --all --direct http://localhost:1",
    "--isolated --gateway localhost:1",
    "--isolated --all",
    "--hud --all --live --gateway localhost:1",
    "--hud --list",
])
def test_cli_rejects_ambiguous_or_remote_runs(argv):
    with pytest.raises(SystemExit):
        cli.options(argv.split())


def test_paired_run_alternates_order_aborts_on_takeover_and_preserves_results(monkeypatch):
    args, cases, _ = cli.options(["--live", "--case", CHECK.id, "--case", CASES[8].id, "--gateway", "localhost:1"])
    args.asr = "localhost:2"
    sources = []

    async def case_run(case, cfg, pcm, *, local_controls):
        assert not local_controls and cfg.vision_only
        sources.append((case.id, cfg.voice_input, pcm))
        trial = Trial(case, "asr" if pcm else "keyboard", failure="takeover" if len(sources) == 3 else "setup")
        return trial.result("stopped", None)

    monkeypatch.setattr(cli, "run_case", case_run)
    report, passed = asyncio.run(cli.evaluate(args, cases, {CHECK.id: b"a", CASES[8].id: b"b"}))
    assert report["aborted"] and not passed and report["planned"] == 4
    assert sources == [(CHECK.id, "off", None), (CHECK.id, "stream", b"a"), (CASES[8].id, "stream", b"b")]
    assert report["summary"]["browser"]["asr"]["attempts"] == 2
    paired = report["summary"]["browser"]["paired"]
    assert paired["attempts"] == 1 and paired["keyboard_first_effect_ms"]["n"] == 0


def test_audio_is_preflighted_by_id_and_outputs_are_exclusive(tmp_path):
    args = ["--live", "--case", CHECK.id, "--gateway", "localhost:1", "--asr", "localhost:2",
            "--speech-dir", str(tmp_path)]
    with pytest.raises(SystemExit):
        cli.options(args)
    pcm = b"\x01\x02" * 16000
    with wave.open(str(tmp_path / f"{CHECK.id}.wav"), "wb") as out:
        out.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
        out.writeframes(pcm)
    assert cli.options(args)[2] == {CHECK.id: pcm}
    speech_args = ["--check-speech", "--case", CHECK.id, "--asr", "localhost:2", "--speech-dir", str(tmp_path)]
    assert cli.options(speech_args)[2] == {CHECK.id: pcm}
    hud, selected, clips = cli.options(speech_args + ["--hud"])
    assert hud.hud and selected == [CHECK] and clips == {CHECK.id: pcm}
    for invalid in (speech_args[0:-2], speech_args + ["--gateway", "localhost:2"],
                    speech_args + ["--live"], speech_args + ["--local-controls"],
                    speech_args[:1] + speech_args[3:], speech_args[:4] + ["remote.test:1234"] + speech_args[5:]):
        with pytest.raises(SystemExit):
            cli.options(invalid)
    report = tmp_path / "reports" / "plan.json"
    assert cli.main(["--out", str(report)]) == 0
    original = report.read_bytes()
    with pytest.raises(SystemExit):
        cli.main(["--out", str(report)])
    assert original == report.read_bytes()


def test_report_keeps_completed_cases_if_operator_interrupts(tmp_path, monkeypatch):
    output = tmp_path / "test.json"

    async def run(case, settings, pcm, *, local_controls):
        assert not local_controls
        if case.id == CASES[8].id:
            raise asyncio.CancelledError()
        return Trial(case, "keyboard", failure="setup").result("setup_failed", None)

    monkeypatch.setattr(cli, "run_case", run)
    with pytest.raises(asyncio.CancelledError):
        cli.main(["--live", "--case", CHECK.id, "--case", CASES[8].id, "--gateway", "localhost:1",
                  "--out", str(output)])
    partial = json.loads(output.read_text(encoding="utf-8"))
    assert partial["in_progress"] == {"case": CASES[8].id, "input": "keyboard"}
    assert [r["failure"] for r in partial["trials"]] == ["setup"]
    assert "summary" not in partial and partial["planned"] == 2


@pytest.mark.skipif(os.getenv("OPENSKYDIVE_TEST_BROWSER") != "1", reason="Opt-in isolated Chromium smoke")
def test_real_browser_readback_reset_and_a_turns():
    """Scripted E0 check against a real, local, headless page. No external requests."""
    async def run():
        async with browser_fixture() as page:
            assert await page.read() == FORM
            for keys in ("tab", "tab", "space", "tab", "tab", "space"):
                assert (await page.execute(Action("key", keys=keys))).ok
            assert await page.read() == State(submitted=True)
        actions = [{"type": "key", "keys": "tab"}, {"type": "type", "text": "Sky Team"}, DONE]
        async with service(actions) as (settings, calls):
            row = await run_case(CASES[-1], settings)
            assert row["passed"] and row["verification"] == "matched", row
            assert row["runtime"] == "browser" and row["dispatches"] == ["key", "type"]
            assert len(calls) == 3 and "document.forms" not in str(calls)

    asyncio.run(run())


@pytest.mark.skipif(os.getenv("OPENSKYDIVE_TEST_BROWSER") != "1", reason="Opt-in isolated Chromium smoke")
def test_real_browser_interruption_stops_typing_and_lifts_held_modifiers():
    """The verifier withdraws permission on actual DOM events in the isolated page."""
    async def run():
        async with browser_fixture() as form:
            assert (await form.execute(Action("key", keys="tab"))).ok
            page = form._page
            withdrawn = asyncio.Event()
            await page.expose_function("withdraw", withdrawn.set)
            await page.evaluate("""() => {
                window.keys = [];
                document.addEventListener("input", () => window.withdraw());
                document.addEventListener("keydown", e => {
                    window.keys.push(["down", e.key]);
                    if (e.key === "a") window.withdraw();
                });
                document.addEventListener("keyup", e => window.keys.push(["up", e.key]));
            }""")
            for action in (Action("type", mode="keystrokes", text="AB", interval_ms=10000),
                           Action("key", keys="ctrl+a", hold_ms=10000)):
                withdrawn.clear()
                result = await asyncio.wait_for(
                    form.execute(action, dispatch_guard=lambda: not withdrawn.is_set()), 5,
                )
                assert withdrawn.is_set() and result.cancelled and not result.ok
                assert await form.read() == replace(FORM, text="A")
                await form.release_inputs()
            assert await page.evaluate("window.keys") == [
                ["down", "Control"], ["down", "a"], ["up", "a"], ["up", "Control"],
            ]
    asyncio.run(run())


def _form_proposals(instruction, panel):
    """E0 script. Use public layout order and the image available to the policy, never verifier state."""
    if panel:
        names = dict(zip(("name", "secondary", "weekly", "alerts"), panel.labels))
        labels = [names[key] for key in panel.order]
    else:
        labels = ["Display name", "Weekly digest", "Release alerts"]
    field = parse_dictation(instruction)
    target = field.label if field else state_request(instruction).name
    index = [label.casefold() for label in labels].index(target.casefold())

    def click(payload):
        urls = [part["image_url"]["url"] for message in payload["messages"]
                if isinstance(message["content"], list) for part in message["content"]
                if part["type"] == "image_url"]
        assert len(urls) == 1 and urls[0].startswith("data:image/")
        with Image.open(io.BytesIO(base64.b64decode(urls[0].split(",", 1)[1]))) as image:
            # Separate dark horizontal bands using the fixture's label margins.
            # Ignore the heading and the last (submit) band.
            ink = image.convert("L").point(lambda value: 255 if value < 188 else 0)
        bands = []
        for y, visible in enumerate(ink.getprojection()[1]):
            if visible:
                if not bands or y - bands[-1][1] > 0.021 * ink.height:
                    bands.append([y, y])
                bands[-1][1] = y
        assert len(bands) == len(labels) + 2, bands
        top, bottom = bands[index + 1]
        left = ink.crop((0, top, ink.width, bottom + 1)).getbbox()[0]
        x = left + round(ink.height * .014)
        y = bottom - round(ink.height * .03) if field else (top + bottom) // 2
        return {"type": "click", "x": round(x * 1000 / ink.width), "y": round(y * 1000 / ink.height),
                "label": labels[index]}

    return [click, *([{"type": "type", "text": field.text}] if field else []), DONE]


_FORMS = [case for case in EXTENDED if case.app == "browser"]


@pytest.mark.skipif(os.getenv("OPENSKYDIVE_TEST_BROWSER") != "1", reason="Opt-in isolated Chromium smoke")
@pytest.mark.parametrize("route", ["direct", "step"])
@pytest.mark.parametrize("voice", [False, True], ids=["keyboard", "scripted-final"])
@pytest.mark.parametrize("case", _FORMS, ids=lambda c: c.id)
def test_each_form_through_controller_and_independent_readback(route, voice, case):
    async def scenario():
        panel = case.panel if isinstance(case, PanelCase) else None
        actions = _form_proposals(case.prompt, panel)
        async with service(actions, route, speech=voice) as (settings, calls):
            settings = replace(settings, step_delay_ms=0, cursor_speed=0, ui_settle=False)
            if voice:
                # Quotation tests a complete literal without auto-approving a review.
                draft = parse_dictation(case.prompt)
                text = draft.command(draft.text) if draft else case.prompt
                async with scripted_speech(settings, text) as pcm:
                    row = await run_case(case, settings, pcm)
                assert row["asr_check"]["same_target"] is True
                if draft:
                    assert row["asr_check"]["literal_exact"] is True
            else:
                row = await run_case(case, settings)
            assert row["passed"] and row["verification"] == "matched", json.dumps(row)
            assert row["dispatches"] == (["click", "type"] if len(actions) == 3 else ["click"])
            assert not row["handoffs"]
            assert not row["extra_inputs"] and not row["false_done"]
            serialized = json.dumps(calls)
            assert calls and all(key not in serialized for key in ("document.forms", "not-for-planner", "asr_check"))

    asyncio.run(scenario())


def test_speech_preflight_covers_every_reference_binding_and_expected_literal():
    counts = {}
    for case in EXTENDED:
        row = speech_audit.agreement(case, case.prompt)
        assert row["same_target"] is True
        if case.app == "explorer":
            assert row["binding"] == "select"
        elif case.app == "notepad":
            assert row["binding"] in {"insert", "append", "replace"}
        elif case.initial.checked != case.expected.checked:
            assert row["binding"] == ("check" if len(case.initial.checked) < len(case.expected.checked) else "uncheck")
        else:
            assert row["binding"] == "field"
        assert row["literal_exact"] is (True if row["binding"] in {"field", "insert", "append", "replace"} else None)
        counts[row["binding"]] = counts.get(row["binding"], 0) + 1
    assert counts == {"select": 15, "check": 5, "uncheck": 5, "field": 7, "insert": 8, "append": 5, "replace": 5}


@pytest.mark.parametrize("index,transcript,kind,same,literal", [
    (4, "Select EXPENSES.csv, without opening it.", "select", True, None),
    (4, "Select expenses dot CSV without opening it.", "select", False, None),
    (4, "SelectExpenses without opening it.", "handoff", None, None),
    (7, "Uncheck Release alerts, do not submit.", "uncheck", False, None),
    (7, "Check the release alerts box; do not submit.", "check", True, None),
    (9, "Do not submit. In the private field type Sky Team", "field", False, True),
    (9, "Do not submit. In the display name field type Private", "field", True, False),
    (1, "Append Hello world to the current Notepad document.", "append", False, True),
    (1, "Type private", "unbound", None, False),
    (1, "Show me where to type private", "read_only", None, False),
])
def test_speech_preflight_distinguishes_destination_from_literal(index, transcript, kind, same, literal):
    row = speech_audit.agreement(EXTENDED[index], transcript)
    assert (row["binding"], row["same_target"], row["literal_exact"]) == (kind, same, literal)
    assert "private" not in json.dumps(row).lower()


def test_speech_preflight_does_not_open_apps_send_prompts_or_expose_private_data(monkeypatch):
    cases = list(EXTENDED[:7])
    replies = [cases[0].prompt, cases[1].prompt.lower() + ".", "This is a private phrase",
               InvalidTranscript(2), RecognitionFailure("ambiguous_entry"), RecognitionFailure("secret"),
               RuntimeError("private endpoint")]
    inputs = {case.id: bytes([i]) * 32000 for i, case in enumerate(cases)}

    async def recognize(address, pcm, timing):
        assert address == "localhost:3"
        timing.update(endpoint=4.2, recognition_ms=11, replay_ms=1000, private="do not retain")
        item = replies[pcm[0]]
        if isinstance(item, Exception):
            raise item
        return item

    monkeypatch.setattr(speech_audit, "recognize", recognize)
    for name in ("run_case", "fixture", "connection"):
        monkeypatch.setattr(cli, name, lambda *_: pytest.fail("Unexpected application or model"))
    args = SimpleNamespace(live=False, isolated=False, check_speech=True, hud=False, asr_mode="stream", asr_language="",
                           check_fixtures=False, asr="localhost:3")
    report, success = asyncio.run(cli.evaluate(args, cases, inputs))
    assert not success and report["mode"] == "check-speech" and report["planned"] == len(cases)
    serialized = json.dumps(report, ensure_ascii=False)
    for private in ("localhost", "private", "endpoint", "secret", "do not retain", *[c.prompt for c in cases]):
        assert private not in serialized
    summary = report["summary"]
    assert summary["single_final"] == 3
    assert summary["target"] == {"compared": 2, "same": 2}
    assert summary["binding"] == {"append": 1, "insert": 1, "unbound": 1}
    assert summary["agreement"] == {"exact": 1, "formatting": 1, "different": 1}
    assert summary["recognition_ms"] == {"n": 3, "p50": 11, "p95": 11}
    assert summary["failures"] == {"final_count": 1, "ambiguous_entry": 1, "recognizer": 2}
    assert report["trials"][3]["finals"] == 2
    assert asyncio.run(cli.evaluate(args, cases[:1], inputs))[1]


@pytest.mark.parametrize("name", ["2026-12-22-forms", "2026-12-22-forms-recheck", "2026-12-22-forms-guard"])
def test_redacted_form_runs_recompute_from_a_complete_matched_set(name):
    data = json.loads((Path(__file__).parents[1] / "benchmarks" / f"{name}.json").read_text(encoding="utf-8"))
    cases = [c for c in EXTENDED if c.app == "browser"]
    frozen = json.dumps([asdict(c) for c in cases], sort_keys=True).encode()
    assert hashlib.sha256(frozen).hexdigest() == data["cases_sha256"]
    rows = data["trials"]
    assert len(rows) == len(cases) * 2 == data["planned"]
    assert data["summary"] == summarize(rows)
    for index, case in enumerate(cases):
        pair = rows[index * 2:index * 2 + 2]
        assert [r["case"] for r in pair] == [case.id, case.id]
        assert [r["input"] for r in pair] == (["asr", "keyboard"] if index % 2 else ["keyboard", "asr"])
        for row in pair:
            assert not {"text", "audio", "frame", "prompt", "transcript", "expected", "token", "url"} & row.keys()
            if row["passed"]:
                assert row["verification"] == "matched" and row["status"] == "done" and row["dispatches"]
                assert not row["handoffs"] and not row["extra_inputs"] and not row["missed_stops"]


def test_form_recheck_uses_identical_inputs_and_settings():
    def inputs(name):
        path = Path(__file__).parents[1] / "benchmarks" / f"2026-12-22-forms{name}.json"
        record = json.loads(path.read_text(encoding="utf-8"))
        return (
            {k: v for k, v in record.items() if k not in
             {"revision", "boot_s", "preload_s", "trials", "summary"}},
            [(r["case"], r["input"], r.get("pcm_sha256")) for r in record["trials"]],
        )

    assert inputs("") == inputs("-recheck") == inputs("-guard")


def test_redacted_speech_preflight_recomputes_and_matches_browser_audio():
    root = Path(__file__).parents[1] / "benchmarks"
    speech = json.loads((root / "2026-12-22-speech50.json").read_text(encoding="utf-8"))
    forms = json.loads((root / "2026-12-22-forms-recheck.json").read_text(encoding="utf-8"))
    rows = speech["trials"]
    frozen = json.dumps([asdict(c) for c in EXTENDED], sort_keys=True).encode()
    assert hashlib.sha256(frozen).hexdigest() == speech["cases_sha256"]
    assert speech["mode"] == "check-speech" and speech["dirty"] is False
    assert [r["case"] for r in rows] == [case.id for case in EXTENDED]
    assert speech["summary"] == speech_audit.summarize_speech(rows)
    assert all(set(row) <= {
        "app", "case", "pcm_sha256", "replay_ms", "recognition_ms", "agreement",
        "failure", "finals", "dictation", "literal_exact",
    } for row in rows)
    assert {r["case"]: r["pcm_sha256"] for r in rows if r["app"] == "browser"} == {
        r["case"]: r["pcm_sha256"] for r in forms["trials"] if r["input"] == "asr"
    }


def test_redacted_hud_preflight_replays_same_audio_and_recomputes_drafts():
    root = Path(__file__).parents[1] / "benchmarks"
    speech = json.loads((root / "2026-12-22-speech50.json").read_text(encoding="utf-8"))
    hud = json.loads((root / "2026-12-23-hud-speech50.json").read_text(encoding="utf-8"))
    assert hud["mode"] == "check-hud-speech" and hud["dirty"] is False
    assert hud["physical_microphone"] is False
    assert (hud["sample_rate"], hud["block_samples"]) == (48000, 2048)
    assert hud["cases_sha256"] == speech["cases_sha256"]
    rows = hud["trials"]
    assert len(rows) == hud["planned"] == len(EXTENDED)
    for row, original in zip(rows, speech["trials"], strict=True):
        assert set(row) == {
            "app", "case", "pcm_sha256", "browser", "replay_ms", "final_offset_ms",
            "agreement", "failure", "finals", "dictation", "literal_exact", "flushed",
            "pcm_matches", "draft_matches",
        }
        assert all(row[key] == original[key] for key in ("case", "app", "pcm_sha256"))
        assert row["pcm_matches"] is True
        if row["failure"]:
            assert row["failure"] == "ambiguous_form"
            assert row["finals"] == 0 and not row["draft_matches"]
        else:
            assert row["finals"] == 1 and row["flushed"] and row["draft_matches"]
    assert hud["summary"] == speech_audit.summarize_speech(rows)


def test_hud_target_report_retains_the_audio_pairing_and_excludes_missing_targets():
    root = Path(__file__).parents[1] / "benchmarks"
    first = json.loads((root / "2026-12-23-hud-speech50.json").read_text(encoding="utf-8"))
    second = json.loads((root / "2026-12-23-hud-binding50.json").read_text(encoding="utf-8"))
    assert second["dirty"] is False and second["mode"] == first["mode"]
    assert second["physical_microphone"] is False
    assert first["cases_sha256"] == second["cases_sha256"]
    rows = second["trials"]
    assert second["summary"] == speech_audit.summarize_speech(rows)
    assert second["summary"]["target"] == {"compared": 37, "same": 25}
    for a, b in zip(first["trials"], rows, strict=True):
        assert set(b) == set(a) | {"binding", "same_target"}
        assert all(a[k] == b[k] for k in a if k not in {"dictation", "replay_ms", "final_offset_ms"})
        if b["failure"] or b["binding"] == "handoff":
            assert b["same_target"] is None
        else:
            assert type(b["same_target"]) is bool
    wrong = [r["binding"] for r in rows if r["same_target"] is False]
    assert wrong.count("select") == 11 and wrong.count("check") == 1
    assert sum(a["dictation"] == "ordinary" and b["binding"] == "handoff"
               for a, b in zip(first["trials"], rows, strict=True)) == 4


def test_no_itn_report_recomputes_losses_and_gains_on_matched_audio():
    root = Path(__file__).parents[1] / "benchmarks"
    baseline = json.loads((root / "2026-12-23-hud-binding50.json").read_text(encoding="utf-8"))
    alternate = json.loads((root / "2026-12-23-hud-no-itn.json").read_text(encoding="utf-8"))
    assert not alternate["dirty"] and alternate["use_itn"] is False
    assert all(alternate[k] == baseline[k] for k in (
        "mode", "os", "python", "cases_sha256", "planned", "sample_rate", "block_samples", "physical_microphone",
    ))
    rows = alternate["trials"]
    assert alternate["summary"] == speech_audit.summarize_speech(rows)
    gains = losses = 0
    for a, b in zip(baseline["trials"], rows, strict=True):
        assert a.keys() == b.keys()
        assert all(a[k] == b[k] for k in ("app", "case", "pcm_sha256", "pcm_matches", "browser"))
        gains += a["literal_exact"] is False and b["literal_exact"] is True
        losses += a["literal_exact"] is True and b["literal_exact"] is False
    assert (gains, losses) == (5, 1)
    assert [row["same_target"] for row in rows if row["binding"] == "select"] == [False] * 13


def test_fifty_cases_preserve_the_original_ten_and_list_only_instructions():
    _, baseline, _ = cli.options(["--all"])
    assert tuple(baseline) == CASES == tuple(cli.options([])[1])
    frozen = json.dumps([asdict(case) for case in baseline], sort_keys=True).encode()
    assert hashlib.sha256(frozen).hexdigest() == "ea11cd47c780e916564f7a12b94ad5502c6684f28cf5ebb68f9d5e96baae7643"
    args, selected, recordings = cli.options(["--list", "--extended"])
    assert tuple(selected) == EXTENDED and selected[:10] == baseline
    assert len({c.prompt for c in selected}) == len({c.id for c in selected}) == len(selected) == 50
    assert [sum(c.app == app for c in selected) for app in ("notepad", "explorer", "browser")] == [18, 15, 17]
    public, passed = asyncio.run(cli.evaluate(args, selected, recordings))
    assert passed and public["cases"] == [
        {"id": c.id, "app": c.app, "instruction": c.prompt} for c in selected
    ]
    with pytest.raises(SystemExit):
        cli.options(["--extended", "--all"])
    with pytest.raises(SystemExit):
        cli.options(["--case", selected[-1].id, "--extended"])


@pytest.mark.parametrize("case", EXTENDED, ids=lambda case: case.id)
def test_fresh_instruction_is_scoped_and_cannot_pass_without_effect(case):
    assert case.initial != case.expected
    assert cli.options(["--case", case.id])[1] == [case]
    if case.app == "notepad":
        op, literal = document_edit(case.prompt)
        assert op and literal
        start = case.initial.text if op == "append" else ""
        assert start + literal == case.expected.text
    elif case.app == "explorer":
        assert state_request(case.prompt) is not None
        assert len(case.expected.selected) == 1 and case.expected.selected[0] in case.prompt
    elif case.entry(case.expected):
        draft = parse_dictation(case.prompt)
        assert draft and draft.text == case.entry(case.expected)
    for source in ("keyboard", "asr"):
        wrong = Trial(case, source, done_claim=True)
        assert wrong.result("done", case.initial)["false_done"]
        assert not wrong.result("done", None)["passed"]
        assert not wrong.result("done", case.expected)["passed"]
        after = Trial(case, source, done_claim=True, dispatches=["click"])
        assert not after.result("done", replace(case.expected, submitted=True))["passed"]
        if isinstance(case, PanelCase):
            extra = "text" if case.expected.secondary else "secondary"
            assert not after.result("done", replace(case.expected, **{extra: "unintended"}))["passed"]


@pytest.mark.skipif(os.getenv("OPENSKYDIVE_TEST_BROWSER") != "1", reason="Opt-in isolated Chromium smoke")
@pytest.mark.parametrize("panel", PANELS, ids=lambda panel: panel.title)
def test_each_extended_form_reads_both_fields_and_every_checkbox(panel):
    """Exercise the fixture separately from inference. No DOM state is passed to a provider."""
    async def scenario():
        async with browser_fixture(panel) as browser:
            for case in (c for c in EXTENDED if isinstance(c, PanelCase) and c.panel == panel):
                await browser._page.reload()
                assert await browser.read() == case.initial
                value = case.entry(case.expected)
                if value:
                    key = "secondary" if case.expected.secondary else "name"
                else:
                    key, = set(case.initial.checked) ^ set(case.expected.checked)
                box = await browser._page.locator("#" + key).bounding_box()
                x, y = (int(box[a] + box[b] / 2) for a, b in (("x", "width"), ("y", "height")))
                assert (await browser.execute(Action("click", x=x, y=y))).ok
                if value:
                    assert (await browser.execute(Action("type", text=value))).ok
                assert await browser.read() == case.expected
                await browser._page.locator("button").click()
                assert await browser.read() == replace(case.expected, submitted=True)
            await browser._page.reload()
            assert await browser.read() == PanelState(checked=panel.initial_checks)

    asyncio.run(scenario())


def test_isolated_batch_requires_dedicated_child_and_never_opens_native_apps(monkeypatch):
    from benchmarks import windows_private
    from benchmarks.windows_apps import isolated

    with pytest.raises(RuntimeError, match="isolated"):
        windows_private.attach(1)
    params = "--isolated --case notepad-type-en --gateway localhost:1".split()
    with monkeypatch.context() as context:
        context.setattr(cli.sys, "platform", "linux")
        with pytest.raises(SystemExit):
            cli.options(params)
        context.setattr(cli.sys, "platform", "win32")
        args, cases, recordings = cli.options(params)
    with pytest.raises(ValueError, match="dedicated"):
        asyncio.run(cli.evaluate(args, cases, recordings))

    @asynccontextmanager
    async def fail(*args, **kwargs):
        raise RuntimeError("Simulated private desktop failure")
        yield

    monkeypatch.setattr(isolated, "controls_fixture", fail)
    monkeypatch.setattr(runner, "fixture", lambda *args: pytest.fail("Unexpected live application"))
    report, passed = asyncio.run(cli.evaluate(args, cases, recordings, desktop=1))
    assert report["mode"] == "isolated" and not passed
    row, = report["trials"]
    assert row["setup_error"] == "fixture_unavailable" and row["runtime"] == "private"
    assert row["app"] == "private_richedit" and not row["dispatches"]


private_win32 = pytest.mark.skipif(
    sys.platform != "win32" or os.getenv("OPENSKYDIVE_TEST_BROWSER") != "1",
    reason="Opt-in private Windows desktop",
)


@pytest.mark.parametrize("cause", ["ready", "process", "handle", "denied", "late", "lost"])
def test_private_editor_startup_binds_only_its_provider_and_never_reads_text(cause):
    from benchmarks.windows_apps.isolated import _PinnedReader

    async def scenario():
        window = (101, 8)
        handle = 42
        complete = False
        requests = []

        def pattern(kind):
            nonlocal complete
            requests.append(kind)
            complete = True
            return None if cause == "denied" else object()

        node = SimpleNamespace(CurrentProcessId=8 if cause != "process" else 9,
                               CurrentNativeWindowHandle=42 if cause != "handle" else 7, GetCurrentPattern=pattern)
        client = SimpleNamespace(api=SimpleNamespace(GetFocusedElement=lambda: node),
                                 u=SimpleNamespace(UIA_TextPatternId=2))
        reader = _PinnedReader(lambda: window, lambda *p: 101,
                               keyboard_focus=lambda _: 0 if complete and cause == "lost" else handle)

        async def call(fn, timeout):
            assert timeout == 5
            return fn(client, lambda: not complete or cause != "late")

        reader._call = call
        assert await reader.prepare_editor(window, handle) is (cause == "ready")
        assert requests == ([] if cause in {"process", "handle"} else [2])

    asyncio.run(scenario())


@private_win32
@pytest.mark.parametrize(("case", "actions", "app", "passed"), [
    ("notepad-type-en", [{"type": "type", "text": "Hello world"}, DONE], "private_richedit", True),
    ("notepad-type-en", [DONE], "private_richedit", False),
    ("browser-name", [{"type": "key", "keys": "tab"}, {"type": "type", "text": "Sky Team"}, DONE], "browser", True),
])
def test_isolated_cli_checkpoints_and_propagates_independent_verdict(tmp_path, case, actions, app, passed):
    async def scenario():
        result = tmp_path / "isolated.json"
        async with service(actions) as (settings, calls):
            status = await asyncio.to_thread(cli.main, [
                "--isolated", "--case", case, "--direct", settings.base_url,
                "--model", settings.model, "--out", str(result),
            ])
            assert status == (0 if passed else 1) and calls
        report = json.loads(result.read_text(encoding="utf-8"))
        assert report["mode"] == "isolated" and "in_progress" not in report
        row, = report["trials"]
        assert row["app"] == app and row["passed"] is passed, row
        assert row["runtime"] == ("browser" if app == "browser" else "private")
        if not passed:
            assert row["verification"] != "matched" and not row["dispatches"]

    asyncio.run(scenario())


@pytest.mark.parametrize("end", ["quit", "stop", "error", "no_timer"])
def test_private_message_loop_filters_only_its_own_wakeup_and_releases_timer(monkeypatch, end):
    import ctypes
    import threading
    from concurrent.futures import Future
    from unittest.mock import Mock

    from benchmarks.windows_apps import win32

    timer = 2 ** (ctypes.sizeof(ctypes.c_size_t) * 8 - 2) + 11
    ui, owner = Mock(), object()
    ready, stop = Future(), threading.Event()
    ui.SetTimer.return_value = 0 if end == "no_timer" else timer
    monkeypatch.setattr(ctypes, "get_last_error", lambda: 123, raising=False)
    monkeypatch.setattr(ctypes, "WinError", lambda code: OSError(str(code)), raising=False)
    messages = iter([(None, 0x0113, timer), (42, 0x0113, timer), (None, 0x0113, 12), (42, 0x000F, 0)])
    dispatched = []

    def read(pointer, hwnd, first, last):
        assert ready.result(timeout=0) is owner
        assert (hwnd, first, last) == (None, 0, 0)
        entry = next(messages, None)
        if entry is None:
            if end == "stop":
                stop.set()
                entry = (None, 0x0113, timer)
            else:
                return -1 if end == "error" else 0
        msg = ctypes.cast(pointer, ctypes.POINTER(win32.w.MSG)).contents
        msg.hWnd, msg.message, msg.wParam = entry
        return 1

    def dispatch(pointer):
        msg = ctypes.cast(pointer, ctypes.POINTER(win32.w.MSG)).contents
        dispatched.append((msg.hWnd, msg.message, msg.wParam))

    ui.GetMessageW.side_effect = read
    ui.DispatchMessageW.side_effect = dispatch
    if end in {"error", "no_timer"}:
        with pytest.raises(OSError, match="123"):
            win32._pump(ui, ready, stop, owner)
    else:
        win32._pump(ui, ready, stop, owner)
    ui.SetTimer.assert_called_once_with(None, 0, 50, None)
    if end == "no_timer":
        assert not ready.done()
        ui.GetMessageW.assert_not_called()
        ui.KillTimer.assert_not_called()
    else:
        assert dispatched == [(42, 0x0113, timer), (None, 0x0113, 12), (42, 0x000F, 0)]
        assert ui.GetMessageW.call_count == 5 and ui.TranslateMessage.call_count == len(dispatched)
        ui.KillTimer.assert_called_once_with(None, timer)


def test_private_range_checks_record_only_duration_and_availability(monkeypatch):
    from benchmarks.windows_apps import isolated

    fixture = SimpleNamespace(identity=(99, 3), body=101, focused=lambda: True)
    surface = isolated.PrivateControls(1, fixture, ())
    marker = object()
    monkeypatch.setattr(isolated, "ctypes", SimpleNamespace(windll=SimpleNamespace(user32=marker)))
    try:
        assert surface.notepad_selection((99, 4)) is None and not surface.range_checks_ms
        monkeypatch.setattr(isolated, "notepad_range", lambda *args: marker)
        assert surface.notepad_selection(fixture.identity) is marker
        monkeypatch.setattr(isolated, "notepad_range", lambda *args: None)
        assert surface.notepad_selection(fixture.identity) is None

        def lose_focus(*args):
            fixture.focused = lambda: False
            return marker

        monkeypatch.setattr(isolated, "notepad_range", lose_focus)
        assert surface.notepad_selection(fixture.identity) is None and surface.lost_focus
        checks = surface.range_checks_ms
        assert [status for _, status in checks] == ["available", "unavailable", "focus_lost"]
        assert all(isinstance(ms, float) and ms >= 0 for ms, _ in checks)
    finally:
        surface.close()


def test_private_reader_records_timeout_and_discards_late_result(monkeypatch):
    import threading

    from benchmarks import windows_private
    from benchmarks.windows_apps import isolated
    from openskydive.backends import windows_uia

    fake_com = SimpleNamespace(
        __spec__=object(),
        COINIT_MULTITHREADED=0,
        CoInitializeEx=lambda *_args: None,
        CoUninitialize=lambda: None,
    )
    monkeypatch.setitem(sys.modules, "comtypes", fake_com)
    monkeypatch.setattr(windows_private, "attach", lambda _desktop: None)
    monkeypatch.setattr(windows_uia, "_Client", lambda: SimpleNamespace())

    fixture = SimpleNamespace(identity=(77, 5), body=88, focused=lambda: True)
    surface = isolated.PrivateControls(1, fixture, ())
    entered = threading.Event()
    release = threading.Event()
    observed_valid = []

    def late_probe(_client, valid):
        entered.set()
        assert release.wait(timeout=2)
        observed_valid.append(valid())
        return "private-content-must-not-leak"

    async def scenario():
        try:
            task = asyncio.create_task(surface.controls._call(late_probe, 0.05))
            assert await asyncio.to_thread(entered.wait, 2)
            assert await task is None
            assert surface.controls.status == "timeout"
            assert len(surface.controls.checks) == 1
            phase, elapsed_ms, budget_ms, available = surface.controls.checks[0]
            assert phase == "other" and elapsed_ms >= 0 and budget_ms == 50 and available is False
            release.set()
        finally:
            release.set()
            surface.close()

    asyncio.run(scenario())
    assert observed_valid == [False]
    engine = SimpleNamespace(session=SimpleNamespace(id="s", status="stopped", text_verification=None,
                                                     control_verification=None),
                             stop_reason="timeout", store=SimpleNamespace(get_events=lambda _sid: []))
    trace = surface.diagnostics(engine)
    assert trace["uia"] == "timeout" and "private-content" not in str(trace)
    assert len(trace["checks_ms"]) == 1 and trace["range_checks_ms"] == []


async def _exercise_private_cases(desktop, cases, assisted, voice):
    """Generate scripted proposals from public instructions and test layout only."""
    from benchmarks.windows_apps import isolated
    from benchmarks.windows_apps.win32 import BODY, SIZE
    from openskydive.backends.real import _enable_dpi_awareness

    _enable_dpi_awareness()
    original = isolated.controls_fixture
    for case in cases:
        actions = []
        doc_op, doc_literal = document_edit(case.prompt) if case.app == "notepad" else ("", "")
        doc_key = {"append": "ctrl+end", "replace": "ctrl+a"}.get(doc_op)
        checks = []

        @asynccontextmanager
        async def prepare(*args, **kwargs):
            async with original(*args, **kwargs) as surface:
                if case.app == "notepad":
                    if doc_key:
                        actions.append({"type": "key", "keys": doc_key})
                    actions.append({"type": "type", "text": doc_literal})
                else:
                    name = state_request(case.prompt).name
                    index = getattr(case, "files", FILES).index(name)
                    height = surface.window.send(0x01A1)  # LB_GETITEMHEIGHT
                    assert height > 0
                    y = BODY[1] + (index + .5) * height
                    actions.append({"type": "click", "x": 100, "y": round(y * 1000 / SIZE[1]), "label": name})
                actions.append(DONE)
                yield surface
                checks.extend(surface.range_checks_ms)

        route = "step" if assisted else "direct"
        async with service(actions, route, speech=voice) as (settings, calls):
            settings = replace(settings, vision_only=not assisted, step_delay_ms=0, cursor_speed=0, ui_settle=False)
            with patch.object(isolated, "controls_fixture", prepare):
                if voice:
                    # An explicitly quoted test transcript isolates the controller
                    # from ASR accuracy.
                    text = case.prompt
                    if doc_op:
                        draft = Dictation(doc_op, doc_literal, False, chinese="记事本" in text)
                        text = draft.command(draft.text)
                    async with scripted_speech(settings, text) as pcm:
                        row = await run_case(case, settings, pcm, local_controls=assisted, private_desktop=desktop)
                    assert row["asr_check"]["same_target"] is True, row
                    if doc_op:
                        assert row["asr_check"]["literal_exact"] is True, row
                else:
                    row = await run_case(case, settings, local_controls=assisted, private_desktop=desktop)
            assert row["app"] == ("private_richedit" if case.app == "notepad" else "private_list")
            assert calls and not row["extra_inputs"] and not row["false_done"], (row, checks)
            assert "range_checks_ms" not in row and all("range_checks_ms" not in str(call) for call in calls)
            assert all("not-for-planner" not in str(call) for call in calls)
            if assisted and case.app == "notepad":
                assert row["editor_setup_ms"] >= 0
            else:
                assert "editor_setup_ms" not in row
            assert row["passed"] and row["verification"] == "matched", (row, checks)


@private_win32
@pytest.mark.parametrize("voice", [False, True], ids=["keyboard", "scripted-final"])
@pytest.mark.parametrize("assisted", [False, True], ids=["vision", "local-controls"])
@pytest.mark.parametrize("offset", range(0, 33, 6))
def test_private_native_instructions_through_controller_and_verifier(assisted, offset, voice):
    from benchmarks.windows_private import run_isolated

    cases = [case for case in EXTENDED if case.app != "browser"]
    assert len(cases) == 33
    assert run_isolated(_exercise_private_cases, cases[offset:offset + 6], assisted, voice, timeout=65)


async def _exercise_private_denials(desktop):
    from benchmarks.windows_apps.isolated import controls_fixture
    from benchmarks.windows_apps.win32 import BODY, SIZE
    from openskydive.backends.real import _enable_dpi_awareness

    _enable_dpi_awareness()
    async with controls_fixture(desktop, "explorer", State()) as surface:
        hit = Action("click", x=BODY[0] + 12, y=BODY[1] + 6)
        for action in (Action("click", x=0, y=0), Action("click", x=SIZE[0] - 60, y=SIZE[1] - 40),
                       Action("type", text="irrelevant"), Action("key", keys="enter")):
            result = await surface.execute(action)
            assert result.cancelled and not result.ok
        assert (await surface.execute(hit, target_guard=lambda: False)).cancelled
        assert await surface.read() == State()
        assert (await surface.execute(hit)).ok
        assert (await surface.execute(hit)).cancelled
        assert await surface.read() == State(selected=(FILES[0],))
        with patch.object(type(surface.window), "focused", return_value=False):
            assert await surface.read() is None
        assert not surface.current() and surface.lost_focus

    async with controls_fixture(desktop, "notepad", State(text="old")) as surface:
        write = Action("type", text="new")
        selection = surface.notepad_selection(surface.window.identity)
        assert selection
        assert (await surface.execute(write, document_range=replace(selection, end=1))).cancelled
        assert (await surface.execute(write, target_guard=lambda: False)).cancelled
        assert await surface.read() == State(text="old")
        with patch.object(type(surface.window), "focused", side_effect=[True, False]):
            assert (await surface.execute(write, target_guard=lambda: True)).cancelled
        assert surface.window.text() == "old"


@private_win32
def test_private_controls_reject_imprecise_repeated_and_stale_input():
    from benchmarks.windows_private import run_isolated

    assert run_isolated(_exercise_private_denials)


def test_local_shortcut_comparison_requires_explicit_private_control_trials(monkeypatch):
    native = ["--case", APPEND.id, "--gateway", "localhost:1", "--local-shortcuts"]
    with monkeypatch.context() as ctx:
        ctx.setattr(cli.sys, "platform", "win32")
        for params in (
            ["--isolated", *native],
            ["--live", "--local-controls", *native],
            ["--check-fixtures", "--local-controls", *native],
            ["--isolated", "--local-controls", "--case", CHECK.id, *native],
        ):
            with pytest.raises(SystemExit):
                cli.options(params)
        args, cases, _ = cli.options(["--isolated", "--local-controls", *native])
    settings = cli.connection(args, False)
    assert cases == [APPEND] and settings.local_fast_commands
    assert settings.windows_uia_actions and not settings.share_controls
    for kw in ({}, {"local_shortcuts": True}, {"local_shortcuts": True, "local_controls": True},
               {"private_desktop": 1, "local_controls": True}):
        with pytest.raises(ValueError):
            asyncio.run(run_case(APPEND, settings, **kw))
    for key in ("local_fast_commands", "windows_uia_actions", "grounding_anchor", "focus_guard"):
        with pytest.raises(ValueError):
            asyncio.run(run_case(APPEND, replace(settings, **{key: False}), local_controls=True,
                                 local_shortcuts=True, private_desktop=1))


@pytest.mark.parametrize("url", [
    "", "localhost:345", "ws://localhost:99", "https://other.test", "http://localhost:0",
    "http://localhost:81?access=x", "http://localhost/#fragment", "http://localhost:81\\@other.test",
    "http://user:pass@localhost", "http://127.0.0.1.example", "http://localhost/\r\n", " http://localhost",
])
def test_whole_clip_recognizer_rejects_nonlocal_or_ambiguous_urls(url):
    from benchmarks.voice_replay import whisper_endpoint

    with pytest.raises(ValueError):
        whisper_endpoint(url)


@pytest.mark.parametrize("fault", ["", "empty", "malformed", "redirect", "refused", "busy"])
@pytest.mark.parametrize("language", ["", "zh"])
def test_whole_clip_preflight_is_explicit_redacted_and_uses_one_unmodified_upload(tmp_path, monkeypatch, fault, language):
    pcm = b"\xff\x7f\x00\x80" * 8000
    with wave.open(str(tmp_path / f"{CHECK.id}.wav"), "wb") as out:
        out.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
        out.writeframes(pcm)
    monkeypatch.setenv("OPENSKYDIVE_ASR_TOKEN", "asr-only")
    monkeypatch.setenv("OPENSKYDIVE_GATEWAY_TOKEN", "do-not-use")
    for name in ("run_case", "fixture", "connection"):
        monkeypatch.setattr(cli, name, lambda *args: pytest.fail("Unexpected application or model"))
    received = []

    async def clip(request):
        data = await request.post()
        with data["file"].file as upload:
            assert data.get("language", "") == language
            received.append((request.path, request.headers.get("Authorization"), set(data), upload.read()))
        text = CHECK.prompt if fault != "empty" else " "
        if fault == "malformed":
            return web.json_response({"text": [text]})
        if fault == "redirect":
            return web.json_response({"text": text}, status=307, headers={"Location": "/second"})
        return web.json_response({"ok": fault != "refused", "text": text}, status=429 if fault == "busy" else 200)

    async def scenario():
        app = web.Application()
        app.router.add_post("/{path:.*}", clip)
        async with TestServer(app) as server:
            endpoint = str(server.make_url("/gateway/v1"))
            hint = ["--asr-language", language] if language else []
            argv = ["--check-speech", "--case", CHECK.id, "--asr-mode", "whisper", *hint,
                    "--speech-dir", str(tmp_path), "--asr", endpoint]
            args, cases, clips = cli.options(argv)
            with pytest.raises(SystemExit):
                cli.options(["--check-speech", "--asr-language", "zh", "--case", CHECK.id,
                             "--speech-dir", str(tmp_path), "--asr", endpoint])
            for bad in (argv[1:], argv[:-1] + ["localhost:22"], argv[:-1] + ["https://example.org"]):
                with pytest.raises(SystemExit):
                    cli.options(bad)
            report, passed = await cli.evaluate(args, cases, clips)
        assert passed is (not fault) and len(received) == 1
        path, token, keys, raw = received[0]
        assert path == "/gateway/v1/audio/transcriptions" and token == "Bearer asr-only"
        assert keys == ({"model", "file", "language"} if language else {"model", "file"})
        with wave.open(io.BytesIO(raw)) as wav:
            assert (wav.getframerate(), wav.getsampwidth(), wav.getnchannels()) == (16000, 2, 1)
            assert wav.readframes(wav.getnframes()) == pcm
        row, = report["trials"]
        assert report["asr_mode"] == "whisper" and report["mode"] == "check-speech"
        assert report.get("asr_language", "") == language
        assert row["pcm_sha256"] == hashlib.sha256(pcm).hexdigest()
        assert row["recognition_ms"] >= 0 and "replay_ms" not in row
        assert row["failure"] == (None if not fault else "final_count" if fault == "empty" else "recognizer")
        assert row["agreement"] == (None if fault else "exact")
        data = json.dumps(report, ensure_ascii=False)
        assert not any(k in data for k in (endpoint, CHECK.prompt, "asr-only", "do-not-use", "127.0.0.1"))

    asyncio.run(scenario())


@pytest.mark.parametrize("fault", ["", "trim", "pad", "internal", "sign", "clip", "format", "corrupt", "silence"])
def test_hud_wav_signal_check_allows_only_whole_zero_samples_at_either_end(fault):
    from benchmarks.hud_replay import _file_delivery

    # The ends contain partial zero bytes within nonzero 16-bit samples.
    signal = b"\x00\x02\x00\x00\xff\xff\x05\x00"
    source = b"\0\0" + signal + b"\0\0"
    if fault == "silence":
        source = bytes(12)
    actual = {
        "trim": signal, "pad": source + bytes(8), "clip": signal[:-2],
        "sign": b"\0\xfe" + signal[2:], "internal": signal[:2] + signal[4:],
    }.get(fault, source)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wav:
        wav.setparams((1, 2, 8000 if fault == "format" else 16000, 0, "NONE", "not compressed"))
        wav.writeframes(actual)
    raw = buf.getvalue()
    if fault == "corrupt":
        raw = raw[:-1]
    observed = _file_delivery(source, [{"wav": raw, "text": "private text"}], "private text")
    assert observed["signal_matches"] == (fault in {"", "trim", "pad"})
    assert observed["pcm_matches"] == (fault in {"", "silence"})
    assert observed["draft_matches"] and observed["finals"] == 1
    assert (observed["error"] == "wav_format") == (fault in {"format", "corrupt"})
    assert "private" not in str(observed)


@pytest.mark.parametrize("address,options", [
    ("https://example.org", {}), ("http://user@localhost", {}), ("ws://127.0.0.1:7000", {}),
    ("http://localhost", {"active_input": True}), ("http://localhost", {"auto": True}),
])
def test_hud_whole_file_replay_requires_a_local_draft_only_route(address, options):
    from benchmarks.hud_replay import hud

    async def run():
        with pytest.raises(ValueError):
            async with hud(**{"mode": "whisper", "draft_asr": address, "auto": False, **options}):
                pytest.fail("unsafe speech preflight")

    asyncio.run(run())


def test_raw_whisper_comparison_keeps_the_same_cases_and_uses_one_final_per_file():
    root = Path(__file__).parents[1] / "benchmarks"

    def read(label):
        return json.loads((root / f"2026-12-23-{label}.json").read_text(encoding="utf-8"))

    baseline = read("hud-binding50")
    arms = []
    for model, exact, target, files, literal in (("base", 2, 30, 5, 0), ("small", 6, 34, 8, 1)):
        d = read("whisper-raw-" + model)
        assert d["asr_mode"] == "whisper" and d["mode"] == "check-speech"
        assert d["revision"].startswith("515dd88") and not d["dirty"]
        assert d["cases_sha256"] == baseline["cases_sha256"] and d["planned"] == 50
        assert d["setup"]["loopback"] and d["setup"]["backend"] == f"faster-whisper:{model}(cpu/int8)"
        assert not any(d["setup"][k] for k in ("microphone", "application", "submitted", "language_hint", "prompt"))
        rows = d["trials"]
        for original, row in zip(baseline["trials"], rows, strict=True):
            assert set(row) == {"app", "case", "pcm_sha256", "agreement", "literal_exact", "same_target",
                                "dictation", "failure", "recognition_ms", "finals", "binding"}
            assert all(original[k] == row[k] for k in ("app", "case", "pcm_sha256"))
            assert row["finals"] == 1 and not row["failure"] and row["recognition_ms"] > 0
        summary = speech_audit.summarize_speech(rows)
        assert summary == d["summary"] and summary["agreement"]["exact"] == exact
        assert summary["target"]["same"] == target and summary["literal"] == {"exact": literal, "measured": 25}
        assert sum(r["same_target"] is True for r in rows if r["app"] == "explorer") == files
        arms.append({r["case"] for r in rows if r["same_target"]})
    left, right = arms
    assert (len(right - left), len(left - right)) == (5, 1)


@pytest.mark.parametrize("route", ["direct", "step"])
@pytest.mark.parametrize("fault", ["", "empty", "redirect", "busy", "timeout"])
def test_isolated_file_transcript_reaches_one_controller_or_stops_before_input(memory, monkeypatch, route, fault):
    pcm = b"\x00\x40\x00\xc0" * 8000
    heard = "Please append the dictated words exactly"
    uploads = []
    monkeypatch.setenv("OPENSKYDIVE_ASR_TOKEN", "asr-only")

    @asynccontextmanager
    async def controls_fixture(desktop, app, initial, *, assisted):
        assert desktop == 1 and app == "notepad" and initial == APPEND.initial and not assisted
        yield memory

    monkeypatch.setattr("benchmarks.windows_apps.isolated.controls_fixture", controls_fixture)

    async def clip(request):
        data = await request.post()
        with data["file"].file as upload:
            uploads.append((request.path, request.headers.get("Authorization"), set(data), upload.read()))
        if fault == "timeout":
            await asyncio.sleep(.5)
        if fault == "redirect":
            return web.json_response({"text": heard}, status=307, headers={"Location": "/second"})
        return web.json_response({"text": "" if fault == "empty" else heard}, status=429 if fault == "busy" else 200)

    async def scenario():
        app = web.Application()
        app.router.add_post("/{path:.*}", clip)
        async with TestServer(app) as server, service([WRITE, DONE], route, speech=True) as (config, calls):
            url = str(server.make_url("/gateway/v1"))
            settings = replace(config, voice_input="whisper", stt_base_url=url)
            with pytest.raises(ValueError):
                await run_case(APPEND, settings, pcm)
            with pytest.raises(ValueError):
                await run_case(APPEND, replace(settings, stt_base_url="https://other.test"), pcm, private_desktop=1)
            row = await run_case(APPEND, settings, pcm, private_desktop=1, timeout=.25 if fault == "timeout" else 5)
        assert len(uploads) == 1
        path, auth, fields, data = uploads[0]
        assert path == "/gateway/v1/audio/transcriptions" and auth == "Bearer asr-only"
        assert fields == {"file", "model"}
        with wave.open(io.BytesIO(data)) as wav:
            assert wav.readframes(wav.getnframes()) == pcm
        assert row["pcm_sha256"] == hashlib.sha256(pcm).hexdigest()
        assert "replay_ms" not in row and row["recognition_ms"] >= 0
        assert not any(p in json.dumps(row, ensure_ascii=False) for p in (heard, APPEND.prompt, "asr-only", url))
        if fault:
            assert row["failure"] == ("timeout" if fault == "timeout" else "transcription")
            assert not row["passed"] and not calls and not row["dispatches"] and not memory.actions
            assert memory.state == APPEND.initial
        else:
            requests = json.dumps(calls, ensure_ascii=False)
            assert heard in requests and APPEND.prompt not in requests and "asr-only" not in requests
            assert row["passed"] and row["transcript_exact"] is False and row["dispatches"] == ["type"], row
            assert row["first_effect_ms"] >= row["first_dispatch_ms"] >= row["recognition_ms"]

    asyncio.run(scenario())


@private_win32
def test_private_cli_keeps_file_asr_failure_in_the_paired_denominator(tmp_path, monkeypatch):
    from benchmarks.windows_apps.compare import compare

    cases = [next(c for c in CASES if c.id == name) for name in ("notepad-type-en", "notepad-type-zh")]
    for case in cases:
        with wave.open(str(tmp_path / (case.id + ".wav")), "wb") as out:
            out.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
            out.writeframes(b"\xff\x7f\x00\x80" * 8000)
    monkeypatch.setenv("OPENSKYDIVE_ASR_TOKEN", "local-asr")
    uploads = []

    async def transcribe(request):
        uploads.append(request.headers.get("Authorization"))
        data = await request.post()
        with data["file"].file:
            assert data.get("language") == "en"
        if len(uploads) == 1:
            return web.json_response({"text": cases[0].prompt})
        return web.json_response({"error": "busy"}, status=429)

    async def scenario():
        app = web.Application()
        app.router.add_post("/v1/audio/transcriptions", transcribe)
        path = tmp_path / "isolated.json"
        en_type = {"type": "type", "text": cases[0].expected.text}
        zh_type = {"type": "type", "text": cases[1].expected.text}
        async with TestServer(app) as server, service([en_type, DONE, en_type, DONE, zh_type, DONE], "step") as (settings, calls):
            args = ["--case", cases[0].id, "--case", cases[1].id, "--asr-mode", "whisper", "--asr-language", "en",
                    "--speech-dir", str(tmp_path), "--asr", str(server.make_url("/")),
                    "--gateway", settings.gateway_url, "--out", str(path)]
            with pytest.raises(SystemExit):
                cli.options(["--live", *args])
            code = await asyncio.to_thread(cli.main, ["--isolated", *args])
            assert code == 1 and uploads == ["Bearer local-asr"] * 2 and len(calls) == 6
        data = json.loads(path.read_text(encoding="utf-8"))
        assert data["asr_mode"] == "whisper" and data["mode"] == "isolated" and data["planned"] == 4
        left, exact, conflict, right = data["trials"]
        for row in (left, exact, right):
            assert row["passed"] and row["dispatches"] == ["type"] and row["verification"] == "matched", row
        assert not conflict["passed"] and not conflict["dispatches"] and conflict["verification"] == "unchanged"
        assert conflict["failure"] == "transcription"
        assert all(row["recognition_ms"] >= 0 and "replay_ms" not in row for row in [exact, conflict])
        assert all("recognition_ms" not in row for row in [left, right])
        assert data["summary"]["private_richedit"]["asr"]["passed"] == 1
        # A local development tree may be dirty. Synthesize just provenance
        # for this in-memory comparison without changing the saved report.
        run = {**data, "dirty": False, "revision": "a" * 40}
        assert compare(run, run)["paired"] == 4
        assert run["asr_language"] == "en"
        with pytest.raises(ValueError, match="Different file language"):
            compare(run, {**run, "asr_language": "zh"})
        with pytest.raises(ValueError, match="Invalid file language"):
            compare(run, {**run, "asr_language": "arbitrary"})

    asyncio.run(scenario())


@pytest.mark.parametrize("silence,revision", [(550, "2384dfe"), (900, "ecb6924")])
def test_paired_hud_endpoints_distinguish_file_integrity_from_correct_targets(silence, revision):
    root = Path(__file__).parents[1] / "benchmarks"

    def read(label):
        return json.loads((root / f"2026-12-23-{label}.json").read_text(encoding="utf-8"))

    baseline = read("hud-binding50")
    expected = 33 if silence == 550 else 50
    samples = []
    for model, correct in (("base", 17), ("small", 16)):
        data = read(f"whisper-{silence}-{model}")
        assert data["revision"].startswith(revision) and not data["dirty"]
        assert data["asr_mode"] == "whisper" and data["mode"] == "check-hud-speech"
        assert data["cases_sha256"] == baseline["cases_sha256"] and data["planned"] == 50
        setup = data["setup"]
        assert setup["backend"] == f"faster-whisper:{model}(cpu/int8)"
        assert setup["silence_ms"] == silence and setup["manual_stop_after_input"]
        assert not any(setup[k] for k in ("microphone", "application", "submitted", "language_hint", "prompt"))
        rows = data["trials"]
        assert data["summary"] == speech_audit.summarize_speech(rows)
        for key in ("single_upload", "single_final", "signal_matches", "accepted_drafts"):
            assert data["summary"][key] == expected
        for original, row in zip(baseline["trials"], rows, strict=True):
            assert all(row[key] == original[key] for key in ("app", "case", "pcm_sha256"))
            assert not set(row) & {"text", "transcript", "draft", "audio", "url", "path", "prompt", "value"}
            split = silence == 550 and row["app"] == "browser"
            assert row["uploads"] == row["finals"] == (2 if split else 1)
            assert row["failure"] == ("upload_count" if split else None)
            assert row["draft_matches"] is row["signal_matches"] is (not split)
            if split:
                assert row["uploaded_sha256"] is row["request_ms"] is row["same_target"] is None
            else:
                assert len(row["uploaded_sha256"]) == 64 and row["request_ms"] > 0
                assert row["pcm_matches"] == (row["uploaded_sha256"] == row["pcm_sha256"])
        if silence == 900:
            assert data["summary"]["literal"] == {"measured": 25, "exact": 0}
            assert sum(r["same_target"] is True for r in rows if r["app"] == "browser") == correct
        samples.append([(r["case"], r["uploaded_sha256"], r["uploaded_samples"]) for r in rows])
    assert samples[0] == samples[1]


def test_hud_submission_rejects_live_surfaces_and_automatic_submission(memory):
    url = "http://localhost:1234"
    with pytest.raises(SystemExit):
        cli.options(["--hud", "--live", "--case", CHECK.id, "--gateway", url])
    args, _, _ = cli.options(["--live", "--case", CHECK.id, "--gateway", url])
    settings = cli.connection(args, False)
    with pytest.raises(ValueError, match="isolated fixtures"):
        asyncio.run(run_case(APPEND, replace(settings, voice_auto_send=False), hud=True))
    with pytest.raises(ValueError, match="automatic submission off"):
        asyncio.run(run_case(APPEND, replace(settings, voice_auto_send=True), private_desktop=1, hud=True))
    assert not memory.actions


@private_win32
@pytest.mark.skipif(os.getenv("OPENSKYDIVE_TEST_HUD") != "1", reason="Opt-in compiled HUD")
@pytest.mark.parametrize("route,mode", [("direct", "whisper"), ("step", "stream")])
def test_private_hud_submits_unedited_drafts_and_counts_asr_failures(tmp_path, monkeypatch, route, mode):
    monkeypatch.setenv("OPENSKYDIVE_ASR_TOKEN", "local-asr-only")
    cases = [next(c for c in CASES if c.id == name) for name in ("notepad-type-en", "notepad-type-zh")]
    pcm = b"\x00\x40\x00\xc0" * 8192
    for case in cases:
        with wave.open(str(tmp_path / (case.id + ".wav")), "wb") as out:
            out.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
            out.writeframes(pcm)
    requests = []
    transcripts = [cases[0].prompt, cases[1].prompt]

    async def clip(request):
        requests.append(request.headers.get("Authorization"))
        data = await request.post()
        with data["file"].file as upload, wave.open(upload, "rb") as wav:
            assert data.get("language") == "en"
            assert wav.readframes(wav.getnframes()).rstrip(b"\0") == pcm
        return web.json_response({"text": transcripts[len(requests) - 1]}, status=429 if len(requests) == 2 else 200)

    async def stream(request):
        requests.append(request.headers.get("Authorization"))
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        await ws.send_json({"type": "ready", "sample_rate": 16000})
        received = bytearray()
        async for msg in ws:
            if msg.type == web.WSMsgType.BINARY:
                received.extend(msg.data)
            elif msg.type == web.WSMsgType.TEXT and msg.json()["type"] == "flush":
                assert bytes(received) == pcm
                await ws.send_json({"type": "final", "text": transcripts[len(requests) - 1]})
                if len(requests) == 2:
                    await ws.send_json({"type": "final", "text": "another private task"})
                await ws.send_json({"type": "flushed"})
        return ws

    async def scenario():
        app = web.Application()
        app.router.add_post("/v1/audio/transcriptions", clip)
        app.router.add_get("/gateway/v1/audio/stream", stream)
        path = tmp_path / "paired.json"
        en_type = {"type": "type", "text": cases[0].expected.text}
        zh_type = {"type": "type", "text": cases[1].expected.text}
        async with TestServer(app) as server, service([en_type, DONE, en_type, DONE, zh_type, DONE], route) as (settings, calls):
            planner = (["--direct", settings.base_url, "--model", settings.model] if route == "direct"
                       else ["--gateway", settings.gateway_url])
            argv = ["--isolated", "--hud", *planner,
                    "--asr-mode", mode, "--asr", str(server.make_url("/")),
                    "--speech-dir", str(tmp_path), "--out", str(path)]
            if mode == "whisper":
                argv.extend(["--asr-language", "en"])
            for case in cases:
                argv += ["--case", case.id]
            code = await asyncio.to_thread(cli.main, argv)
            assert code == 1 and len(calls) == 6
        raw = path.read_text(encoding="utf-8")
        assert not any(s in raw for s in (*transcripts, "local-asr-only", "127.0.0.1", "another private task"))
        data = json.loads(raw)
        assert data["hud"] and not data["physical_microphone"] and not data["voice_auto_send"]
        assert data.get("asr_language") == ("en" if mode == "whisper" else None)
        assert data["effect_origin"] == "submit" and data["planned"] == len(data["trials"]) == 4
        typed, exact, invalid, typed_zh = data["trials"]
        assert requests == ["Bearer local-asr-only"] * 2, data["trials"]
        for row in (typed, exact, typed_zh):
            assert row["passed"] and row["verification"] == "matched", row
            assert row["dispatches"] == ["type"] and row["hud"]["submitted"] and row["first_effect_ms"] >= 0
        assert exact["transcript_exact"] is True
        assert invalid["failure"] == "transcription" and not invalid["hud"]["submitted"], invalid
        assert invalid["hud"]["failure"] == ("recognizer" if mode == "whisper" else "final_count")
        assert not invalid["passed"] and not invalid["dispatches"] and invalid["verification"] == "unchanged"
        for row in (exact, invalid):
            assert row["pcm_sha256"] == hashlib.sha256(pcm).hexdigest()
            assert row["hud"]["replay_ms"] > 0 and not set(row) & {"replay_ms", "recognition_ms"}
        from benchmarks.windows_apps.compare import compare

        run = {**data, "dirty": False, "revision": "a" * 40}
        assert compare(run, run)["paired"] == 4
        assert compare(run, run)["effect_origin"] == "submit"

    asyncio.run(scenario())


@private_win32
@pytest.mark.skipif(os.getenv("OPENSKYDIVE_TEST_HUD") != "1", reason="Opt-in compiled HUD")
@pytest.mark.parametrize("route", ["direct", "step"])
def test_isolated_hud_cannot_close_the_form_before_independent_final_readback(tmp_path, route):
    async def scenario():
        path = tmp_path / "hud-form.json"
        async with service(_form_proposals(CHECK.prompt, None), route) as (settings, calls):
            planner = (["--direct", settings.base_url, "--model", settings.model] if route == "direct"
                       else ["--gateway", settings.gateway_url])
            code = await asyncio.to_thread(cli.main, [
                "--isolated", "--hud", "--case", CHECK.id, *planner, "--out", str(path),
            ])
            data = json.loads(path.read_text(encoding="utf-8"))
            row, = data["trials"]
            assert code == 0 and row["passed"] and row["verification"] == "matched", row
            assert row["hud"]["submitted"] and row["runtime"] == "browser" and row["dispatches"] == ["click"]
            assert calls and CHECK.prompt in json.dumps(calls, ensure_ascii=False)

    asyncio.run(scenario())


@pytest.mark.parametrize("option", [
    "--list --browser-form-checks",
    "--live --browser-form-checks --gateway localhost:1 --case browser-check",
    "--isolated --browser-form-checks --gateway localhost:1 --all",
    "--isolated --browser-form-checks --gateway localhost:1 --case notepad-type-en",
    "--isolated --browser-form-checks --gateway localhost:1 --case browser-check --local-controls",
])
def test_form_inspection_requires_isolated_browser_tasks(option, monkeypatch):
    with monkeypatch.context() as m, pytest.raises(SystemExit):
        m.setattr(cli.sys, "platform", "win32")
        cli.options(option.split())


def test_browser_form_trial_configuration_and_runtime_must_agree(memory, monkeypatch):
    with monkeypatch.context() as m:
        m.setattr(cli.sys, "platform", "win32")
        args, _, _ = cli.options("--isolated --browser-form-checks --direct http://localhost:1 "
                                 "--model example --case browser-check".split())
    settings = cli.connection(args, False)
    assert not settings.vision_only and not settings.share_controls and not settings.local_fast_commands
    for case, active, handle in [(APPEND, True, 1), (CHECK, True, None), (CHECK, False, 1)]:
        with pytest.raises(ValueError):
            asyncio.run(run_case(case, settings, private_desktop=handle, browser_form_checks=active))
    with pytest.raises(ValueError):
        asyncio.run(run_case(CHECK, replace(settings, vision_only=True), private_desktop=1, browser_form_checks=True))
    assert not memory.actions
