import asyncio
import json

import pytest

from openskydive.agent import AgentEngine
from openskydive.backends.virtual import VirtualRuntime
from openskydive.config import Settings
from openskydive.providers.base import PlanContext, Provider, Usage
from openskydive.providers.mock import MockProvider
from openskydive.store import Store


def make_engine(tmp_path=None, *, provider=None, settings=None, runtime=None):
    settings = settings or Settings(provider="mock", step_delay_ms=0, cursor_speed=0)
    runtime = runtime or VirtualRuntime()
    store = Store(tmp_path / "agent.db" if tmp_path is not None else ":memory:")
    events = []
    control = {"approve": True, "on_event": None}
    holder = {}

    async def broadcaster(ev):
        events.append(ev)
        cb = control.get("on_event")
        if cb is not None:
            await cb(ev)
        if ev["type"] == "confirm_request":
            asyncio.get_running_loop().call_soon(holder["engine"].resolve_confirmation, control["approve"])

    engine = AgentEngine(settings, runtime, store, broadcaster=broadcaster, provider=provider)
    holder["engine"] = engine
    return engine, runtime, store, events, control


class UsageDoneProvider(Provider):
    name = "usage-done"
    streaming = True

    async def stream_raw(self, ctx: PlanContext):
        self.last_usage = Usage(input_tokens=8, output_tokens=5, total_tokens=13)
        yield json.dumps({"action": {"type": "done", "text": "ok"}})


def test_non_streaming_usage_is_counted_once(tmp_path):
    settings = Settings(provider="mock", step_delay_ms=0, cursor_speed=0, stream_actions=False)
    engine, rt, store, events, control = make_engine(tmp_path, provider=UsageDoneProvider(), settings=settings)
    result = asyncio.run(engine.run_task("usage"))
    assert result["status"] == "done"
    assert result["input_tokens"] == 8
    assert result["output_tokens"] == 5
    usage_events = [e for e in events if e["type"] == "usage"]
    assert len(usage_events) == 1
    assert usage_events[0]["data"]["total_tokens"] == 13


@pytest.mark.parametrize("budget", [0, 10])
def test_streaming_done_counts_trailing_usage_before_budget_check(budget):
    async def scenario():
        reported = asyncio.Event()

        class LateUsageProvider(Provider):
            async def stream_raw(self, ctx):
                yield '{"message":"finished","action":{"type":"done","text":"ok"}}'
                # The usage delta only arrives after the consumer saw the action.
                await reported.wait()
                yield '{"type":"click","x":76,"y":124,"label":"stale"}'
                self.last_usage = Usage(input_tokens=8, output_tokens=5, total_tokens=13)

        settings = Settings(provider="mock", step_delay_ms=0, cursor_speed=0, budget_tokens=budget)
        engine, rt, store, events, control = make_engine(provider=LateUsageProvider(), settings=settings)

        async def on_event(ev):
            if ev["type"] == "message":
                reported.set()

        control["on_event"] = on_event
        result = await asyncio.wait_for(engine.run_task("finish"), timeout=3)
        assert (result["input_tokens"], result["output_tokens"]) == (8, 5)
        assert result["status"] == ("stopped" if budget else "done")
        assert result["stop_reason"] == ("budget" if budget else None)
        assert [ev["data"]["total_tokens"] for ev in events if ev["type"] == "usage"] == [13]
        assert not any(ev["type"] == "action" and ev["data"]["action"]["type"] == "click" for ev in events)
        assert sum(ev["type"] == "done" for ev in events) == int(not budget)
        assert engine._stream_task is None

    asyncio.run(scenario())


@pytest.mark.parametrize("stop", [False, True])
def test_streaming_done_does_not_block_on_stalled_usage(monkeypatch, stop):
    from openskydive import agent

    async def scenario():
        monkeypatch.setattr(agent, "USAGE_DRAIN_TIMEOUT_S", 10 if stop else 0.05)
        closed = asyncio.Event()
        waiting = asyncio.Event()

        class StalledProvider(Provider):
            async def stream_raw(self, ctx):
                try:
                    yield '{"message":"finished","action":{"type":"done"}}'
                    await asyncio.Event().wait()
                finally:
                    closed.set()

        engine, _, _, events, control = make_engine(provider=StalledProvider())

        async def on_event(ev):
            if ev["type"] == "message":
                waiting.set()

        control["on_event"] = on_event
        task = asyncio.create_task(engine.run_task("finish"))
        await asyncio.wait_for(waiting.wait(), timeout=2)
        if stop:
            await asyncio.wait_for(engine.stop("user"), timeout=2)
        result = await asyncio.wait_for(task, timeout=2)
        assert result["status"] == ("stopped" if stop else "done")
        assert result["stop_reason"] == ("user" if stop else None)
        assert sum(ev["type"] == "done" for ev in events) == int(not stop)
        assert closed.is_set() and engine._stream_task is None

    asyncio.run(scenario())


def test_subscribers_see_committed_progress_alongside_each_action(tmp_path):
    async def scenario():
        engine, rt, store, events, control = make_engine(tmp_path, provider=UsageDoneProvider())
        observer = Store(tmp_path / "agent.db")
        seen = []

        async def on_event(ev):
            if ev["type"] == "action":
                sid = ev["session_id"]
                row = observer.get_session(sid)
                seen.append((row["step_count"], row["input_tokens"], row["output_tokens"], observer.get_events(sid)[-1]["id"]))

        control["on_event"] = on_event
        try:
            result = await engine.run_task("finish")
            assert result["status"] == "done"
            action = next(e for e in events if e["type"] == "action")
            assert seen == [(1, 8, 5, action["id"])]
        finally:
            await engine.close()
            rt.close()
            observer.close()
            store.close()

    asyncio.run(scenario())


class NoopThenDoneProvider(Provider):
    name = "noop-then-done"
    streaming = True

    def __init__(self):
        super().__init__()
        self.calls = 0

    async def stream_raw(self, ctx: PlanContext):
        self.calls += 1
        self.last_usage = Usage(input_tokens=8, output_tokens=5, total_tokens=13)
        if self.calls == 1:
            yield json.dumps({"action": {"type": "noop", "text": "first"}})
        else:
            yield json.dumps({"action": {"type": "done", "text": "second"}})


def test_budget_enforced_between_non_streaming_turns(tmp_path):
    provider = NoopThenDoneProvider()
    settings = Settings(provider="mock", step_delay_ms=0, cursor_speed=0, stream_actions=False, budget_tokens=10)
    engine, rt, store, events, control = make_engine(tmp_path, provider=provider, settings=settings)
    result = asyncio.run(engine.run_task("budget"))
    assert result["status"] == "stopped"
    assert result["stop_reason"] == "budget"
    assert provider.calls == 1
    assert any(e["type"] == "usage_limit" for e in events)
    assert not any(e["type"] == "action" for e in events)


class AskProvider(Provider):
    name = "ask"
    streaming = True

    async def stream_raw(self, ctx: PlanContext):
        yield json.dumps({"action": {"type": "ask", "text": "Need input"}})


def test_stop_while_waiting_for_user_input():
    async def scenario():
        engine, rt, store, events, control = make_engine(provider=AskProvider())
        asked = asyncio.Event()

        async def on_event(ev):
            if ev["type"] == "ask":
                asked.set()

        control["on_event"] = on_event
        engine.start_task("ask me")
        await asyncio.wait_for(asked.wait(), timeout=2)
        await asyncio.wait_for(engine.stop("user"), timeout=2)
        assert engine.session.status == "stopped"
        assert engine.state == "idle"
        assert any(e["type"] == "stopped" for e in events)

    asyncio.run(scenario())


def test_confirmation_request_id_validation_and_pending_snapshot():
    async def scenario():
        engine, rt, store, events, control = make_engine()
        checked = asyncio.Event()
        seen = {}

        async def on_event(ev):
            if ev["type"] == "confirm_request":
                rid = ev["data"]["request_id"]
                seen["rid"] = rid
                snapshot = engine.status()["confirmation"]
                assert snapshot is not None and snapshot["request_id"] == rid
                seen["wrong"] = engine.resolve_confirmation(True, "not-the-id")
                seen["right"] = engine.resolve_confirmation(True, rid)
                checked.set()

        control["on_event"] = on_event
        result = await asyncio.wait_for(engine.run_task("Send a message: confirm me"), timeout=4)
        assert checked.is_set()
        assert seen["wrong"] is False
        assert seen["right"] is True
        assert result["status"] == "done"
        assert rt.desktop.messages == ["confirm me"]
        assert engine.status()["confirmation"] is None

    asyncio.run(scenario())


class BlockedChunkProvider(Provider):
    name = "blocked-chunk"
    streaming = True

    def __init__(self):
        super().__init__()
        self.calls = 0

    async def stream_raw(self, ctx: PlanContext):
        self.calls += 1
        if self.calls == 1:
            yield json.dumps(
                {
                    "thought": "batch",
                    "message": "",
                    "actions": [
                        {"type": "type", "text": "rm -rf /"},
                        {"type": "done", "text": "must not run in the same chunk"},
                    ],
                }
            )
            return
        yield json.dumps({"action": {"type": "done", "text": "safe finish"}})


def test_action_chunk_cannot_bypass_safety(tmp_path):
    provider = BlockedChunkProvider()
    engine, rt, store, events, control = make_engine(tmp_path, provider=provider)
    result = asyncio.run(engine.run_task("chunk safety"))
    assert result["status"] == "stopped" and engine.stop_reason == "safety_blocked"
    assert provider.calls == 1
    blocked = [e for e in events if e["type"] == "action" and e["data"].get("blocked")]
    assert len(blocked) == 1
    assert blocked[0]["data"]["action"]["type"] == "type"
    assert not any(e["type"] == "confirm_request" for e in events)
    assert not any(e["type"] in {"done", "model_completion"} for e in events)


class MalformedActionProvider(Provider):
    name = "malformed"
    streaming = True

    async def stream_raw(self, ctx: PlanContext):
        yield json.dumps({"action": {"type": "click"}})


def test_streaming_malformed_action_reports_error(tmp_path):
    engine, rt, store, events, control = make_engine(tmp_path, provider=MalformedActionProvider())
    result = asyncio.run(engine.run_task("bad action"))
    assert result["status"] == "error"
    errors = [e for e in events if e["type"] == "error"]
    assert errors and "invalid JSON action" in errors[0]["data"]["message"]


class SlowProvider(Provider):
    name = "slow"
    streaming = True

    async def stream_raw(self, ctx: PlanContext):
        await asyncio.sleep(10)
        yield json.dumps({"action": {"type": "done", "text": "never"}})


class TakeoverRuntime(VirtualRuntime):
    mode = "real"

    def __init__(self):
        super().__init__()
        self._i = 0

    def cursor_pos(self):
        pos = (0, 0) if self._i == 0 else (100, 0)
        self._i += 1
        return pos


def test_mouse_takeover_pauses_and_stop_cleans_up():
    async def scenario():
        runtime = TakeoverRuntime()
        engine, rt, store, events, control = make_engine(provider=SlowProvider(), runtime=runtime)
        paused = asyncio.Event()

        async def on_event(ev):
            if ev["type"] == "state" and ev["data"].get("state") == "paused":
                paused.set()

        control["on_event"] = on_event
        engine.start_task("wait for tokens")
        await asyncio.wait_for(paused.wait(), timeout=3)
        assert engine.state == "paused"
        await asyncio.wait_for(engine.stop("user"), timeout=2)
        assert engine.session.status == "stopped"
        assert engine.state == "idle"

    asyncio.run(scenario())


@pytest.mark.parametrize("movement", ["stalled", "stalled_buffer", "same_chunk", "safety", "buffered", "agent_only"])
def test_mouse_takeover_between_steps_discards_stale_key(movement):
    class Desktop(VirtualRuntime):
        mode = "real"
        pos = (0, 0)

        def cursor_pos(self):
            return self.pos

        async def execute(self, action, **kwargs):
            if action.type == "move":
                self.pos = (action.x, action.y)
            return await super().execute(action, **kwargs)

    async def scenario():
        runtime = Desktop()
        resumed = asyncio.Event()
        cleaned = asyncio.Event()

        class TwoSteps(Provider):
            async def stream_raw(self, ctx):
                if not ctx.history:
                    # A stale second action in the same chunk is never dispatched.
                    yield '{"actions":[{"type":"move","x":120,"y":120},{"type":"key","keys":"left"}]}'
                    return
                if resumed.is_set() or len(ctx.history) > 1:
                    if movement.startswith("stalled"):
                        assert cleaned.is_set()
                    yield '{"type":"done","text":"Fresh screen"}'
                    return
                if movement.startswith("stalled"):
                    yield '{"type":"key",'
                    await asyncio.sleep(0)
                    runtime.pos = (400, 400)
                    try:
                        await asyncio.Event().wait()
                    finally:
                        # The next request must wait even if Resume arrives during cleanup.
                        await asyncio.wait_for(resumed.wait(), 2)
                        cleaned.set()
                yield '{"type":"key","keys":"left"}'

        settings = Settings(provider="mock", stream_actions=movement not in {"buffered", "stalled_buffer"},
                            step_delay_ms=0, ui_settle=False, takeover_guard=True)
        engine, _, store, events, control = make_engine(settings=settings, runtime=runtime, provider=TwoSteps())

        async def on_event(event):
            data = event["data"]
            if event["type"] == "action" and data["action"]["type"] == "move":
                if movement in {"same_chunk", "buffered"}:
                    runtime.pos = (400, 400)
            if event["type"] == "safety" and data["step"] == 2 and movement == "safety":
                runtime.pos = (400, 400)
            if event["type"] == "state" and data.get("reason") == "mouse_takeover":
                await engine.resume()
            if event["type"] == "state" and data.get("reason") == "user_resumed":
                resumed.set()

        control["on_event"] = on_event
        try:
            result = await asyncio.wait_for(engine.run_task("Follow the pointer"), 4)
            assert result["status"] == "done"
            paused = [e for e in events if e["type"] == "state" and e["data"].get("reason") == "mouse_takeover"]
            assert len(paused) == (0 if movement == "agent_only" else 1)
            observations = [e for e in events if e["type"] == "observation"]
            assert len(observations) == (2 if movement in {"same_chunk", "buffered"} else 3)
            keys = [e for e in events if e["type"] == "action" and e["data"]["action"]["type"] == "key"]
            assert len(keys) == (1 if movement == "agent_only" else 0)
        finally:
            await engine.close()
            store.close()

    asyncio.run(scenario())


@pytest.mark.parametrize("move_after_approval", [False, True])
def test_approval_click_is_not_takeover_but_subsequent_motion_is(move_after_approval):
    class Keys(Provider):
        async def stream_raw(self, ctx):
            if len(ctx.history) < 2:
                yield json.dumps({"type": "key", "keys": ("down", "left")[len(ctx.history)]})
            else:
                yield '{"type":"done"}'

    class Desktop(VirtualRuntime):
        mode = "real"
        sequence = 1

        def cursor_pos(self):
            return (100, 100)

        def physical_mouse_seq(self):
            return self.sequence

        def pointer_press_count(self):
            return self.sequence

        def approval_click_seq(self, before):
            return self.sequence if self.sequence == before + 1 else None

    async def scenario():
        settings = Settings(provider="mock", policy="strict", step_delay_ms=0, ui_settle=False)
        engine, runtime, store, events, control = make_engine(
            settings=settings, runtime=Desktop(), provider=Keys(),
        )

        async def on_event(event):
            if event["type"] == "confirm_request":
                runtime.sequence += 1  # physical click on the approval button
                assert engine.resolve_confirmation(True, event["data"]["request_id"], hud_click=True)
                if runtime.sequence == 3 and move_after_approval:
                    runtime.sequence += 1
            if event["type"] == "state" and event["data"]["state"] == "paused":
                await engine.stop()

        control["on_event"] = on_event
        try:
            result = await asyncio.wait_for(engine.run_task("Use the arrow keys"), 4)
            assert [e["data"]["category"] for e in events if e["type"] == "confirm_request"] == ["strict", "strict"]
            assert [e["data"]["action"]["keys"] for e in events
                    if e["type"] == "action" and e["data"]["action"]["type"] == "key"] == (
                        ["down"] if move_after_approval else ["down", "left"]
                    )
            assert result["status"] == ("stopped" if move_after_approval else "done")
        finally:
            await engine.close()
            store.close()

    asyncio.run(scenario())


@pytest.mark.parametrize("streaming", [True, False])
@pytest.mark.parametrize("interrupt_at", ["safety", "confirm_result"])
def test_stop_before_dispatch_prevents_input(streaming, interrupt_at):
    async def scenario():
        settings = Settings(provider="mock", stream_actions=streaming, step_delay_ms=0, cursor_speed=0)
        # The deadline guards against deadlock, not the CI runner's disk latency.
        engine, rt, _, events, control = make_engine(settings=settings)

        async def interrupt(ev):
            if ev["type"] == interrupt_at:
                await engine.stop("user")

        control["on_event"] = interrupt
        result = await asyncio.wait_for(engine.run_task("Send a message: interrupt"), timeout=4)
        assert result["status"] == "stopped"
        assert result["stop_reason"] == "user"
        assert not rt.desktop.messages
        types = [ev["type"] for ev in events]
        assert types.count("stop_requested") == 1
        stop = types.index("stop_requested")
        assert types[stop - 1] == interrupt_at
        if interrupt_at == "confirm_result":
            assert events[stop - 1]["data"]["approved"] is True
            assert rt.desktop.draft == "interrupt"
        assert not any(ev["type"] in {"action", "confirm_request", "done"} for ev in events[stop:])

    asyncio.run(scenario())


class BatchedProvider(Provider):
    async def stream_raw(self, ctx):
        if ctx.corrections:
            yield json.dumps({"type": "done", "text": ctx.corrections[-1]})
        else:
            yield json.dumps({"actions": [
                {"type": "noop"},
                {"type": "annotate", "shape": "circle", "x": 10, "y": 10},
                {"type": "done", "text": "stale"},
            ]})


@pytest.mark.parametrize("streaming", [True, False])
def test_guidance_invalidates_rest_of_batch(streaming):
    async def scenario():
        settings = Settings(provider="mock", stream_actions=streaming, step_delay_ms=0)
        engine, rt, _, events, control = make_engine(provider=BatchedProvider(), settings=settings)

        async def correct(ev):
            if ev["type"] == "action" and ev["data"]["action"]["type"] == "noop":
                await engine.send_message("skip annotation")

        control["on_event"] = correct
        result = await asyncio.wait_for(engine.run_task("annotate"), timeout=4)
        assert result["status"] == "done"
        assert not rt.desktop.annotations
        assert [e["data"]["text"] for e in events if e["type"] == "done"] == ["skip annotation"]

    asyncio.run(scenario())


def test_step_limit_applies_inside_a_batch(tmp_path):
    settings = Settings(provider="mock", max_steps=1, step_delay_ms=0)
    engine, rt, _, events, _ = make_engine(tmp_path, provider=BatchedProvider(), settings=settings)
    result = asyncio.run(engine.run_task("annotate"))
    assert result["status"] == "error"
    assert result["steps"] == 1
    assert not rt.desktop.annotations
    assert any(e["type"] == "error" and "maximum" in e["data"]["message"] for e in events)


def test_guidance_during_mouse_takeover_waits_for_idle_and_recaptures():
    async def scenario():
        engine, rt, _, events, control = make_engine(provider=BatchedProvider(), runtime=TakeoverRuntime())

        async def correct(ev):
            if ev["type"] == "state" and ev["data"].get("reason") == "mouse_takeover":
                await engine.send_message("skip annotation")

        control["on_event"] = correct
        result = await asyncio.wait_for(engine.run_task("annotate"), timeout=4)
        assert result["status"] == "done"
        assert not rt.desktop.annotations
        assert [e["type"] for e in events if e["type"] in {"observation", "action", "state"}] == [
            "state", "observation", "state", "state", "state", "observation", "action", "state",
        ]
        states = [e["data"] for e in events if e["type"] == "state"]
        assert [(s["state"], s.get("reason"), s["revision"]) for s in states] == [
            ("running", None, 0), ("paused", "mouse_takeover", 0), ("paused", "revision_changed", 1),
            ("running", "user_idle", 1), ("idle", None, 1),
        ]

    asyncio.run(scenario())


@pytest.mark.parametrize("streaming", [True, False])
def test_guidance_wakes_stalled_turn_and_preserves_usage(streaming):
    async def scenario():
        started = asyncio.Event()
        snapshots = []

        class StalledProvider(Provider):
            async def stream_raw(self, ctx):
                snapshots.append(ctx.corrections)
                if not ctx.corrections:
                    self.last_usage = Usage(input_tokens=7)
                    started.set()
                    await asyncio.Event().wait()
                elif not ctx.history:
                    yield '{"type":"noop"}'
                else:
                    yield '{"type":"done"}'

        settings = Settings(provider="mock", stream_actions=streaming, step_delay_ms=0)
        engine, _, _, events, _ = make_engine(provider=StalledProvider(), settings=settings)
        task = asyncio.create_task(engine.run_task("Wait for the report to appear"))
        await asyncio.wait_for(started.wait(), timeout=2)
        assert await engine.send_message("new target")
        result = await asyncio.wait_for(task, timeout=4)
        assert result["status"] == "done"
        assert result["input_tokens"] == 7
        assert snapshots == [[], ["new target"], ["new target"]]
        states = [e["data"] for e in events if e["type"] == "state" and e["data"]["state"] == "running"]
        assert [(s["revision"], "task" in s) for s in states] == [(0, True), (1, False)]
        assert engine._stream_task is None

    asyncio.run(scenario())


def test_point_instead_of_click_publishes_the_revised_scope():
    class Target(Provider):
        async def stream_raw(self, ctx):
            action = "annotate" if ctx.corrections else "click"
            yield json.dumps({"type": action, "x": 150, "y": 125})

    async def scenario():
        settings = Settings(provider="mock", policy="strict", step_delay_ms=0, ui_settle=False)
        engine, _, _, events, control = make_engine(settings=settings, provider=Target())

        async def point(event):
            if event["type"] == "confirm_request":
                engine.resolve_confirmation(False, event["data"]["request_id"], alternative="point")

        control["on_event"] = point
        result = await asyncio.wait_for(engine.run_task("Click Notes"), 4)
        assert result["status"] == "done"
        assert [e["data"]["action"]["type"] for e in events if e["type"] == "action"] == ["annotate"]
        states = [e["data"] for e in events if e["type"] == "state"]
        assert [(s["state"], s["revision"]) for s in states] == [
            ("running", 0), ("waiting_confirmation", 0), ("running", 0), ("running", 1), ("idle", 1),
        ]
        assert states[3]["reason"] == "revision_changed" and "task" not in states[3]

    asyncio.run(scenario())


def test_guidance_retires_pending_confirmation():
    class DraftProvider(MockProvider):
        def _plan(self, ctx):
            if ctx.corrections:
                return {"type": "done", "text": "draft"}
            return super()._plan(ctx)

    async def scenario():
        engine, rt, _, events, control = make_engine(provider=DraftProvider())
        stale_approvals = []

        async def correct(ev):
            if ev["type"] == "confirm_request":
                await engine.send_message("keep this as a draft")
                stale_approvals.append(engine.resolve_confirmation(True, ev["data"]["request_id"]))

        control["on_event"] = correct
        result = await asyncio.wait_for(engine.run_task("Send a message: keep"), timeout=4)
        assert result["status"] == "done"
        assert rt.desktop.draft == "keep" and not rt.desktop.messages
        assert stale_approvals == [False]
        assert engine.status()["confirmation"] is None
        assert any(e["type"] == "confirm_result" and e["data"]["superseded"] for e in events)

    asyncio.run(scenario())


@pytest.mark.parametrize("phrase", [
    "点击右上角的图标",
    "打开记事本",
    "复制然后粘贴一下",
    "在记事本里面输入第一行\n第二行",
])
def test_casual_voice_instructions_reach_model_without_pre_model_rejection(phrase):
    seen: list[str] = []

    class CaptureProvider(Provider):
        async def stream_raw(self, ctx):
            seen.append(ctx.task)
            yield '{"type":"done","text":"seen"}'

    async def scenario():
        settings = Settings(
            provider="mock",
            local_fast_commands=False,
            step_delay_ms=0,
            ui_settle=False,
            gateway_profile="step",
        )
        engine, _, store, events, _ = make_engine(settings=settings, provider=CaptureProvider())
        try:
            result = await asyncio.wait_for(engine.run_task(phrase, source="voice"), timeout=4)
            assert result["status"] == "done"
            assert seen == [phrase]
            assert not [e for e in events if e["type"] == "error"]
        finally:
            await engine.close()
            store.close()

    asyncio.run(scenario())


def test_capture_block_reason_allows_project_name_but_protects_config_and_own_window():
    from openskydive.client.documents import capture_block_reason

    assert capture_block_reason("openskydive - Visual Studio Code", None, "") == ""
    assert capture_block_reason("wr-web/openskydive - Google Chrome", None, "") == ""
    assert capture_block_reason("C:\\Users\\demo\\.openskydive\\config.json", None, "") == "settings"
    assert capture_block_reason("Any Window", True, "") == "client_window"
    assert capture_block_reason("OpenSkydive Settings", None, "") == "client_caption"


def test_uia_partial_snapshot_click_passes_through():
    from unittest.mock import AsyncMock
    from openskydive.backends.virtual import VirtualRuntime
    from openskydive.ui_elements import Control, ControlSnapshot

    class PartialControls:
        def __init__(self):
            self.item = Control(
                runtime_id=(1, 1), role="Button", name="OK", box=(80, 80, 120, 120), enabled=True, pattern="invoke"
            )
            self.snap = ControlSnapshot(window=1, size=(1280, 800), status="partial", items=(self.item,))
            self.observe = AsyncMock(return_value=self.snap)
            self.verify = AsyncMock(return_value=False)
            self.activate = AsyncMock()
            self.foreground = lambda: 1
            self.current = lambda snap, target: False
            self.keyboard_focus = None

    class Realish(VirtualRuntime):
        mode = "real"
        def foreground_window_id(self):
            return 1
        def foreground_window_title(self):
            return "App"
        def capture_foreground(self):
            return ("App", False)
        async def execute(self, action, **kwargs):
            return await super().execute(
                action,
                cursor_speed=kwargs.get("cursor_speed", 0),
                annotate_ttl_ms=kwargs.get("annotate_ttl_ms", 0),
            )

    class TwoStep(Provider):
        name = "partial-uia"
        streaming = True
        def __init__(self):
            super().__init__()
            self.i = 0
        async def stream_raw(self, ctx):
            self.i += 1
            if self.i == 1:
                yield '{"action": {"type": "click", "x": 100, "y": 100, "label": "OK"}}'
            else:
                yield '{"action": {"type": "done", "text": "clicked"}}'

    async def scenario():
        rt = Realish()
        rt.controls = PartialControls()
        settings = Settings(
            provider="mock",
            local_fast_commands=False,
            grounding_anchor=False,
            monitor="off",
            step_delay_ms=0,
            ui_settle=False,
            takeover_guard=False,
            windows_uia_actions=True,
        )
        engine, _, store, events, _ = make_engine(settings=settings, provider=TwoStep(), runtime=rt)
        try:
            res = await asyncio.wait_for(engine.run_task("Click OK"), timeout=4)
            assert res["status"] == "done"
            rt.controls.activate.assert_not_awaited()
            assert any(e["type"] == "action" and e["data"]["action"]["type"] == "click" and e["data"]["ok"] for e in events)
        finally:
            await engine.close()
            store.close()

    asyncio.run(scenario())


def test_blinking_patch_under_pointer_passes_through():
    from PIL import Image, ImageDraw
    from openskydive.backends.virtual import VirtualRuntime

    class BlinkingRuntime(VirtualRuntime):
        mode = "real"
        def __init__(self):
            super().__init__()
            self.captures = 0
        def foreground_window_id(self):
            return 1
        def foreground_window_title(self):
            return "Editor"
        def capture_foreground(self):
            return ("Editor", False)
        async def capture(self):
            self.captures += 1
            img = Image.new("RGB", self.size, (240, 240, 240))
            if self.captures % 2 == 0:
                ImageDraw.Draw(img).rectangle((80, 80, 128, 128), fill=(10, 10, 10))
            return img
        async def capture_target(self):
            return await self.capture()

    class ClickThenDone(Provider):
        name = "blink"
        streaming = True
        def __init__(self):
            super().__init__()
            self.i = 0
        async def stream_raw(self, ctx):
            self.i += 1
            if self.i == 1:
                yield '{"action": {"type": "click", "x": 100, "y": 100, "label": "Input"}}'
            else:
                yield '{"action": {"type": "done", "text": "ok"}}'

    async def scenario():
        rt = BlinkingRuntime()
        settings = Settings(
            provider="mock",
            local_fast_commands=False,
            grounding_anchor=False,
            monitor="off",
            step_delay_ms=0,
            ui_settle=False,
            takeover_guard=False,
        )
        engine, _, store, events, _ = make_engine(settings=settings, provider=ClickThenDone(), runtime=rt)
        try:
            res = await asyncio.wait_for(engine.run_task("Focus input"), timeout=4)
            assert res["status"] == "done"
            assert any(e["type"] == "action" and e["data"]["action"]["type"] == "click" and e["data"]["ok"] for e in events)
        finally:
            await engine.close()
            store.close()

    asyncio.run(scenario())


def test_loop_guard_exempts_scroll_and_backspace_and_catches_4_taskbar_clicks():
    from openskydive.actions import Action
    from openskydive.agent import SessionInfo

    engine, _, store, _, _ = make_engine(settings=Settings(provider="mock", loop_guard=True))
    try:
        s = SessionInfo(id="s1", task="t", started_at=0.0)
        for _ in range(3):
            s.history.append({"action": Action(type="scroll", amount=3).to_dict(), "ok": True})
        assert engine._blocked_repeat_after_unchanged(s, Action(type="scroll", amount=3)) is False

        s.history.clear()
        for _ in range(3):
            s.history.append({"action": Action(type="key", keys="backspace").to_dict(), "ok": True})
        assert engine._blocked_repeat_after_unchanged(s, Action(type="key", keys="backspace")) is False

        s.history.clear()
        for _ in range(2):
            s.history.append({"action": Action(type="click", x=500, y=780).to_dict(), "ok": True})
        assert engine._blocked_repeat_after_unchanged(s, Action(type="click", x=508, y=780)) is False
        s.history.append({"action": Action(type="click", x=504, y=780).to_dict(), "ok": True})
        assert engine._blocked_repeat_after_unchanged(s, Action(type="click", x=512, y=780)) is True
    finally:
        store.close()


def test_physical_mouse_hook_deadzone_allows_10px_and_flags_50px():
    from openskydive.backends.real import _PhysicalMouseHook

    hook = _PhysicalMouseHook()
    assert hook._deadzone == 32
    assert abs(10) < hook._deadzone
    assert abs(50) >= hook._deadzone


def test_type_followed_by_enter_not_blocked_by_scope():
    class TypeEnterDone(Provider):
        name = "type-enter-done"
        streaming = True
        def __init__(self):
            super().__init__()
            self.i = 0
        async def stream_raw(self, ctx):
            self.i += 1
            if self.i == 1:
                yield '{"action": {"type": "open_app", "text": "notes"}}'
            elif self.i == 2:
                yield '{"action": {"type": "type", "text": "hello"}}'
            elif self.i == 3:
                yield '{"action": {"type": "key", "keys": "enter"}}'
            else:
                yield '{"action": {"type": "done", "text": "sent"}}'

    async def scenario():
        settings = Settings(
            provider="mock",
            local_fast_commands=False,
            grounding_anchor=False,
            monitor="off",
            step_delay_ms=0,
            ui_settle=False,
            takeover_guard=False,
        )
        engine, rt, store, events, _ = make_engine(settings=settings, provider=TypeEnterDone())
        try:
            res = await asyncio.wait_for(engine.run_task("Type hello and press enter"), timeout=4)
            assert res["status"] == "done"
            acts = [e["data"] for e in events if e["type"] == "action"]
            assert [a["action"]["type"] for a in acts] == ["open_app", "type", "key", "done"]
            assert all(a["ok"] for a in acts)
        finally:
            await engine.close()
            store.close()

    asyncio.run(scenario())


def test_server_frame_loop_skips_capture_with_zero_subscribers(tmp_path):
    from unittest.mock import AsyncMock
    from openskydive.agent import AgentEngine
    from openskydive.backends.virtual import VirtualRuntime
    from openskydive.server import create_app

    async def scenario():
        rt = VirtualRuntime()
        rt.capture = AsyncMock(wraps=rt.capture)
        store = Store(tmp_path / "srv.db")
        engine = AgentEngine(Settings(provider="mock", fps=30), rt, store)
        engine._runner = asyncio.create_task(asyncio.sleep(1.0))
        app = create_app(Settings(provider="mock", fps=30), runtime=rt, store=store, engine=engine, persist_settings=False)
        app.freeze()
        try:
            await app.startup()
            await asyncio.sleep(0.15)
            assert engine.active is True
            assert rt.capture.await_count == 0
        finally:
            engine._runner.cancel()
            try:
                await engine._runner
            except asyncio.CancelledError:
                pass
            await app.cleanup()
            store.close()

    asyncio.run(scenario())


def test_create_provider_returns_direct_openai():
    from openskydive.providers.factory import create_provider
    from openskydive.providers.openai_compat import OpenAICompatProvider

    p = create_provider(Settings(provider="openai", base_url="http://127.0.0.1:1/v1", model="m", api_key="k"))
    assert isinstance(p, OpenAICompatProvider)


def test_format_retry_resets_after_successful_step():
    from openskydive.providers.base import NormalizedEnvelopeError

    class TwoGlitchesProvider(Provider):
        name = "two-glitches"
        streaming = True

        def __init__(self):
            super().__init__()
            self.calls = 0

        async def stream_raw(self, ctx):
            self.calls += 1
            if self.calls in (1, 3):
                raise NormalizedEnvelopeError("extra_fields")
            if self.calls == 2:
                yield '{"action": {"type": "key", "keys": "enter"}}'
            else:
                yield '{"action": {"type": "done", "text": "ok"}}'

    async def scenario():
        prov = TwoGlitchesProvider()
        engine, _, store, events, _ = make_engine(
            settings=Settings(
                provider="mock", local_fast_commands=False, grounding_anchor=False,
                monitor="off", step_delay_ms=0, ui_settle=False, takeover_guard=False, max_steps=10,
            ),
            provider=prov,
        )
        try:
            res = await asyncio.wait_for(engine.run_task("Press enter then finish"), timeout=4)
            assert res["status"] == "done", events[-5:]
            assert prov.calls == 4
            assert len([e for e in events if e["type"] == "model_format"]) == 2
        finally:
            await engine.close()
            store.close()

    asyncio.run(scenario())


def test_direct_action_error_gets_one_pre_input_retry():
    class MalformedActionProvider(Provider):
        name = "malformed-action"
        streaming = True

        def __init__(self, fail_times: int):
            super().__init__()
            self.fail_times = fail_times
            self.calls = 0

        async def stream_raw(self, ctx):
            self.calls += 1
            if self.calls <= self.fail_times:
                yield '{"action": {"type": "bogus_op"}}'
            else:
                yield '{"action": {"type": "done", "text": "recovered"}}'

    async def scenario():
        for fail_times, expected in ((1, "done"), (2, "error")):
            prov = MalformedActionProvider(fail_times)
            engine, _, store, events, _ = make_engine(
                settings=Settings(
                    provider="mock", local_fast_commands=False, grounding_anchor=False,
                    monitor="off", step_delay_ms=0, ui_settle=False, takeover_guard=False, max_steps=10,
                ),
                provider=prov,
            )
            try:
                res = await asyncio.wait_for(engine.run_task("Finish"), timeout=4)
                assert res["status"] == expected, (fail_times, events[-5:])
                assert prov.calls == 2
            finally:
                await engine.close()
                store.close()

    asyncio.run(scenario())


def test_gateway_retryable_invalid_action_gets_one_retry():
    from types import SimpleNamespace
    from openskydive.agent import SessionInfo
    from openskydive.protocol import INVALID_ACTION

    async def scenario():
        engine, _, store, events, _ = make_engine(
            settings=Settings(provider="mock", monitor="off", takeover_guard=False),
        )
        queue: asyncio.Queue = asyncio.Queue()
        queue.put_nowait({
            "type": "turn.failed",
            "session_id": "gw-1",
            "turn_id": "t-1",
            "error": {"code": INVALID_ACTION, "message": "TLive-Omni output did not parse", "retryable": True},
        })
        fake_gw = SimpleNamespace(
            session_id="gw-1",
            session_capabilities={},
            route="tlive-omni-4bit",
            next_event=queue.get,
            cancel_turn=lambda *a, **kw: asyncio.sleep(0),
        )
        s = SessionInfo(id="s-gw", task="click", started_at=0.0)
        try:
            outcome = await engine._consume_gateway_turn(s, fake_gw, "t-1", set())
            assert outcome == "invalid_envelope"
            assert any(e["type"] == "model_format" and e["data"]["reason"] == "invalid_action" for e in events)
        finally:
            store.close()

    asyncio.run(scenario())


def test_wait_duration_clamped_and_noop_removed_from_desktop_tool():
    from openskydive.providers.base import ProviderError
    from openskydive.providers.desktop_stream import validate_desktop_step
    from openskydive.providers.openai_compat import DESKTOP_TOOL_DEFINITION

    props = DESKTOP_TOOL_DEFINITION["function"]["parameters"]["properties"]["steps"]["items"]["properties"]
    assert "noop" not in props["type"]["enum"]
    assert props["duration_ms"]["maximum"] == 15000
    assert validate_desktop_step({"type": "wait", "duration_ms": 20000}, vision_only=False)["duration_ms"] == 15000
    with pytest.raises(ProviderError):
        validate_desktop_step({"type": "wait", "duration_ms": 35000}, vision_only=False)


def test_transient_http_503_and_429_retry_then_succeed_while_402_fails_immediately():
    from openskydive.providers.base import ProviderError

    class FlakyProvider(Provider):
        name = "flaky"
        streaming = True

        def __init__(self, statuses: list[int]):
            super().__init__()
            self.statuses = list(statuses)
            self.calls = 0

        async def stream_raw(self, ctx):
            self.calls += 1
            if self.calls <= len(self.statuses):
                status = self.statuses[self.calls - 1]
                raise ProviderError(
                    f"API error {status}",
                    status=status,
                    retryable=status in (429, 503),
                    retry_after=0.05 if status in (429, 503) else None,
                )
            yield '{"action": {"type": "done", "text": "ok"}}'

    async def scenario():
        for statuses, expected_status, expected_calls in (
            ([429, 503], "done", 3),
            ([402], "error", 1),
        ):
            prov = FlakyProvider(statuses)
            engine, _, store, events, _ = make_engine(
                settings=Settings(
                    provider="mock", local_fast_commands=False, grounding_anchor=False,
                    monitor="off", step_delay_ms=0, ui_settle=False, takeover_guard=False,
                ),
                provider=prov,
            )
            try:
                res = await asyncio.wait_for(engine.run_task("Finish"), timeout=4)
                assert res["status"] == expected_status, (statuses, events[-5:])
                assert prov.calls == expected_calls
            finally:
                await engine.close()
                store.close()

    asyncio.run(scenario())


def test_screen_changed_populates_effect_norm1000_history_and_repeat_warning(monkeypatch):
    from PIL import Image
    from openskydive.providers.base import history_feedback

    class ClickLoopProvider(Provider):
        name = "click-loop"
        streaming = True

        def __init__(self):
            super().__init__()
            self.contexts = []

        async def stream_raw(self, ctx):
            self.contexts.append(ctx)
            yield '{"action": {"type": "click", "x": 640, "y": 360, "label": "Center"}}'

    async def scenario():
        prov = ClickLoopProvider()
        engine, rt, store, events, _ = make_engine(
            settings=Settings(
                provider="mock", local_fast_commands=False, grounding_anchor=False,
                monitor="off", step_delay_ms=0, ui_settle=False, takeover_guard=False, loop_guard=True,
            ),
            provider=prov,
        )
        monkeypatch.setattr(type(rt), "size", property(lambda self: (1920, 1080)))
        static = Image.new("RGB", (1920, 1080), (40, 40, 40))

        async def capture():
            return static

        rt.capture = capture
        try:
            res = await asyncio.wait_for(engine.run_task("Click center"), timeout=4)
            assert res["status"] == "error"
            assert any(e["data"].get("code") == "loop_guard" for e in events)
            assert prov.contexts[1].history[-1]["screen_changed"] is False
            assert prov.contexts[1].history[-1]["effect"] == "unchanged"
            assert not prov.contexts[1].history[-1].get("repeat_warning")
            assert prov.contexts[2].history[-1]["repeat_warning"] is True
            desc, detail = history_feedback(prov.contexts[1].history[-1], normalized=True, screen_size=(1920, 1080))
            assert "(500, 500)" in desc and "1920" not in desc and "1080" not in desc
            assert "no visible screen change" in detail
            _, repeat_detail = history_feedback(prov.contexts[2].history[-1], normalized=True, screen_size=(1920, 1080))
            assert "repeated action" in repeat_detail
        finally:
            await engine.close()
            store.close()

    asyncio.run(scenario())


def test_stale_observation_backs_off_in_real_mode():
    from unittest.mock import AsyncMock

    async def scenario():
        engine, rt, store, _, _ = make_engine(
            settings=Settings(
                provider="mock", local_fast_commands=False, grounding_anchor=False,
                monitor="off", step_delay_ms=0, ui_settle=False, takeover_guard=False,
            ),
        )
        rt.mode = "real"
        delays = []

        async def fake_sleep(ms, interrupted=None):
            delays.append(ms)
            return False

        rt.sleep_interruptible = fake_sleep
        engine._run_turn = AsyncMock(return_value="stale_observation")
        try:
            res = await asyncio.wait_for(engine.run_task("Wait for the report to appear"), timeout=4)
            assert res["status"] == "error"
            assert delays == [150, 300, 450]
        finally:
            await engine.close()
            store.close()

    asyncio.run(scenario())


def test_hud_dodge_replans_when_orb_clears_and_refuses_if_still_obscured():
    from openskydive.actions import Action, ParsedPlan
    from openskydive.agent import SessionInfo
    from openskydive.client.turns import Turn
    from openskydive.providers.base import PlanContext
    from PIL import Image

    async def scenario():
        for clears, expected_dodge, expected_code in ((True, True, None), (False, False, "client_obscured")):
            engine, rt, store, events, _ = make_engine(
                settings=Settings(provider="mock", local_fast_commands=False, grounding_anchor=False, monitor="off"),
            )
            rt.mode = "real"
            rt._shared_hud_bounds = lambda: (900, 500, 980, 580)
            checks = {"n": 0}

            def obscured(action, frame=None):
                checks["n"] += 1
                return True if not clears else checks["n"] == 1

            async def fake_sleep(ms, interrupted=None):
                return False

            rt.input_obscured = obscured
            rt.sleep_interruptible = fake_sleep
            s = SessionInfo(id="s-dodge", task="Click", started_at=0.0)
            ctx = PlanContext("Click", 1, Image.new("RGB", rt.size), rt.size)
            turn = Turn(ctx, 0, 1.0, "Fixture", obs_seq=1)
            engine._turn = turn
            try:
                outcome = await engine._handle_plan(
                    s, ctx, ParsedPlan(action=Action(type="click", x=920, y=520)),
                )
                assert any(e["type"] == "hud_dodge" for e in events)
                if expected_dodge:
                    assert outcome == "replan" and s.step == 0
                    assert any(e["type"] == "reobserve" and e["data"]["reason"] == "hud_dodged" for e in events)
                else:
                    assert outcome == "error"
                    assert any(e["type"] == "error" and e["data"].get("code") == expected_code for e in events)
            finally:
                store.close()

    asyncio.run(scenario())
