"""Regression tests using a real loopback gateway and a virtual desktop."""

import asyncio
import json
import time
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock

import pytest
from aiohttp.test_utils import TestServer

from openskydive.agent import AgentEngine
from openskydive.backends.virtual import VirtualRuntime
from openskydive.client import GatewayClient
from openskydive.config import Settings
from openskydive.gateway import AdapterRegistry, StepProviderAdapter, create_gateway_app
from openskydive.providers.base import Provider, Usage
from openskydive.store import Store
from tests.controller_fixture import CLICK, DONE, Script, desktop


@asynccontextmanager
async def step_engine(provider, **options):
    registry = AdapterRegistry()
    registry.register(StepProviderAdapter(route="test", provider_factory=lambda: provider))
    async with TestServer(create_gateway_app(registry=registry)) as server:
        url = str(server.make_url("/gateway/v1/ws")).replace("http://", "ws://")
        client = GatewayClient(url)
        settings = Settings(step_delay_ms=0, cursor_speed=0, **options)
        runtime = VirtualRuntime()
        runtime.execute = AsyncMock(wraps=runtime.execute)
        store = Store(":memory:")
        engine = AgentEngine(settings, runtime, store, gateway_client=client)
        try:
            yield engine, client
        finally:
            await engine.close()
            await client.close()
            runtime.close()
            store.close()


class Batch(Provider):
    def __init__(self, label="Notes"):
        super().__init__()
        self.label = label
        self.prompts = []

    async def stream_raw(self, ctx):
        self.prompts.append(ctx.corrections)
        self.last_usage = Usage(input_tokens=7)
        if ctx.corrections:
            reply = {"type": "done", "text": ctx.corrections[-1]}
        else:
            reply = {"actions": [
                {"type": "noop"},
                {"type": "click", "x": 50, "y": 70, "label": self.label},
                {"type": "done", "text": "obsolete"},
            ]}
        for char in json.dumps(reply, ensure_ascii=False):
            yield char


@pytest.mark.parametrize("kind", ["chunk", "end", "error"])
def test_direct_read_is_not_cancelled_at_a_mouse_poll(monkeypatch, kind):
    """A slow queue read still belongs to the current Direct turn."""
    original = asyncio.Queue.get
    reads = []

    async def delayed(self):
        event = await original(self)
        if isinstance(event, tuple) and event[0] == kind and not reads:
            reads.append("received")
            await asyncio.sleep(0.125)
            reads.append("returned")
        return event

    monkeypatch.setattr(asyncio.Queue, "get", delayed)

    class Response(Provider):
        async def stream_raw(self, ctx):
            if kind == "error":
                raise RuntimeError("fixture error")
            if kind == "end" and ctx.step == 1:
                yield json.dumps({"type": "noop"})
            else:
                yield json.dumps(CLICK if ctx.step == 1 else DONE)

    async def scenario():
        async with desktop("direct", Response(), policy="permissive", stream_actions=True) as (engine, runtime):
            runtime.mode = "real"
            result = await asyncio.wait_for(engine.run_task("Adjust the toolbar"), 3)
            assert reads == ["received", "returned"]
            assert engine._stream_task is None
            if kind == "error":
                assert result["status"] == "error"
                runtime.execute.assert_not_awaited()
            else:
                assert result["status"] == "done"
                clicks = [c for c in runtime.execute.await_args_list if c.args[0].type == "click"]
                assert len(clicks) == int(kind == "chunk")

    asyncio.run(scenario())


@pytest.mark.parametrize("kind", ["action", "turn.completed"])
def test_gateway_event_arriving_on_mouse_poll_deadline_is_never_dropped(monkeypatch, kind):
    original = GatewayClient.next_event
    delayed = []

    async def delayed_read(self, *args, **kwargs):
        event = await original(self, *args, **kwargs)
        if event and event.get("type") == kind and not delayed:
            delayed.append(event["turn_id"])
            # Simulate a busy event loop. Deliver the completed socket read and
            # the overdue mouse poll on the same loop iteration.
            asyncio.get_running_loop().call_soon(time.sleep, 0.075)
            await asyncio.sleep(0)
            await asyncio.sleep(0)
        return event

    monkeypatch.setattr(GatewayClient, "next_event", delayed_read)

    async def scenario():
        model = Script([CLICK], [DONE])
        async with desktop("gateway", model, policy="permissive") as (engine, runtime):
            runtime.mode = "real"
            result = await asyncio.wait_for(engine.run_task("Adjust the toolbar"), timeout=5)
            assert delayed and result["status"] == "done", result["events"]
            assert [c.args[0].type for c in runtime.execute.await_args_list] == ["click"]
            assert len(model.requests) == 2

    asyncio.run(scenario())


@pytest.mark.parametrize("timeout", [True, False])
def test_mouse_polls_do_not_restart_a_pending_gateway_read(monkeypatch, timeout):
    original = GatewayClient.next_event
    reads = []

    async def delayed_read(self, *args, **kwargs):
        event = await original(self, *args, **kwargs)
        if event and event.get("type") == "action" and not reads:
            reads.append("waiting")
            try:
                await asyncio.sleep(1 if timeout else 0.14)
                reads.append("returned")
            finally:
                reads.append("closed")
        return event

    monkeypatch.setattr(GatewayClient, "next_event", delayed_read)

    async def scenario():
        model = Script([CLICK], [DONE])
        async with desktop("gateway", model, policy="permissive") as (engine, runtime):
            runtime.mode = "real"
            consume = engine._consume_gateway_turn

            async def bounded(*args, **kwargs):
                return await consume(*args, **kwargs, idle_timeout_s=0.3 if timeout else 2.0)

            monkeypatch.setattr(engine, "_consume_gateway_turn", bounded)
            result = await asyncio.wait_for(engine.run_task("Adjust the toolbar"), timeout=5)
            assert engine._stream_task is None
            if timeout:
                assert reads == ["waiting", "closed"] and result["status"] == "error"
                assert any(e["data"].get("code") == "timeout" for e in result["events"])
                runtime.execute.assert_not_awaited()
            else:
                assert reads == ["waiting", "returned", "closed"] and result["status"] == "done"
                runtime.execute.assert_awaited_once()

    asyncio.run(scenario())


@pytest.mark.parametrize("interrupt_at", ["action", "confirm_request", "auto_overlay"])
def test_gateway_guidance_retires_queued_actions(interrupt_at):
    async def scenario():
        provider = Batch("Send message" if interrupt_at == "confirm_request" else "Notes")
        async with step_engine(provider) as (engine, client):
            client.send_user_message = AsyncMock(wraps=client.send_user_message)
            client.request_turn = AsyncMock(wraps=client.request_turn)
            correction = '保留草稿 "} \\'
            approvals = []

            async def correct(ev):
                if ev["type"] != interrupt_at:
                    return
                if interrupt_at == "action" and ev["data"]["action"]["type"] != "noop":
                    return
                await engine.send_message(correction)
                if interrupt_at == "confirm_request":
                    approvals.append(engine.resolve_confirmation(True, ev["data"]["request_id"]))

            engine.broadcaster = correct
            result = await asyncio.wait_for(engine.run_task("open notes"), timeout=5)
            assert result["status"] == "done"
            assert provider.prompts == [[], [correction]]
            assert result["input_tokens"] == 14  # Include usage already sent for the superseded batch.
            client.send_user_message.assert_awaited_once_with(correction)
            assert not client.request_turn.await_args.kwargs["user_messages"]
            engine.runtime.execute.assert_not_awaited()
            assert [ev["data"]["text"] for ev in result["events"] if ev["type"] == "done"] == [correction]
            assert sum(ev["type"] == "interrupted" for ev in result["events"]) == 1
            if interrupt_at == "confirm_request":
                assert approvals == [False]
                assert engine.status()["confirmation"] is None
                assert any(ev["type"] == "confirm_result" and ev["data"]["superseded"] for ev in result["events"])

    asyncio.run(scenario())


def test_gateway_guidance_wakes_stalled_step_and_falls_back_to_request():
    async def scenario():
        started = asyncio.Event()

        class Stalled(Provider):
            async def stream_raw(self, ctx):
                if not ctx.corrections:
                    started.set()
                    await asyncio.Event().wait()
                yield json.dumps({"type": "done", "text": ctx.corrections[-1]})

        async with step_engine(Stalled()) as (engine, client):
            client.send_user_message = AsyncMock(side_effect=ConnectionError("failed send"))
            engine.start_task("Wait for the report to appear")
            await asyncio.wait_for(started.wait(), timeout=5)
            await engine.send_message("switch")
            await asyncio.wait_for(engine._runner, timeout=5)
            assert engine.session.status == "done"
            assert engine.session.history[-1]["detail"] == "switch"
            client.send_user_message.assert_awaited_once_with("switch")

    asyncio.run(scenario())


def test_gateway_takeover_after_progress_interrupts_a_stalled_turn():
    async def scenario():
        class Stalled(Provider):
            async def stream_raw(self, ctx):
                yield json.dumps({"message": "Waiting", "action": {"type": "noop"}})
                await asyncio.Event().wait()

        async with step_engine(Stalled(), takeover_guard=True) as (engine, client):
            # Keep all observations and actions virtual, expose only cursor tracking.
            engine.runtime.mode = "real"
            engine.runtime.cursor_pos = lambda: (10, 10)
            client.cancel_turn = AsyncMock(wraps=client.cancel_turn)
            paused = asyncio.Event()

            async def on_event(event):
                if event["type"] == "message":
                    engine.runtime.cursor_pos = lambda: (400, 400)
                if event["type"] == "state" and event["data"].get("reason") == "mouse_takeover":
                    paused.set()

            engine.broadcaster = on_event
            engine.start_task("Observe the window")
            await asyncio.wait_for(paused.wait(), 4)
            assert any(c.kwargs.get("reason") == "mouse_takeover" for c in client.cancel_turn.await_args_list)
            await engine.stop()
            assert engine.session.status == "stopped"
            engine.runtime.execute.assert_not_awaited()

    asyncio.run(scenario())


def test_gateway_step_limit_applies_inside_batch():
    async def scenario():
        async with step_engine(Batch(), max_steps=1) as (engine, _):
            result = await asyncio.wait_for(engine.run_task("open notes"), timeout=5)
            assert result["status"] == "error"
            assert result["steps"] == 1
            assert any(e["type"] == "error" and "maximum" in e["data"]["message"] for e in result["events"])
            engine.runtime.execute.assert_not_awaited()

    asyncio.run(scenario())


def test_gateway_superseded_usage_can_stop_the_next_action():
    async def scenario():
        async with step_engine(Batch(), budget_tokens=7) as (engine, _):
            async def correct(ev):
                if ev["type"] == "action" and ev["data"]["action"]["type"] == "noop":
                    await engine.send_message("finish instead")

            engine.broadcaster = correct
            result = await asyncio.wait_for(engine.run_task("open notes"), timeout=5)
            assert result["stop_reason"] == "budget"
            assert result["input_tokens"] == 7
            assert result["steps"] == 1
            assert not any(e["type"] == "done" for e in result["events"])
            engine.runtime.execute.assert_not_awaited()

    asyncio.run(scenario())


def test_gateway_stop_in_overlay_cancels_once_before_dispatch():
    async def scenario():
        async with step_engine(Batch()) as (engine, client):
            client.cancel_turn = AsyncMock(wraps=client.cancel_turn)

            async def stop(ev):
                if ev["type"] == "auto_overlay":
                    await engine.stop("user")

            engine.broadcaster = stop
            result = await asyncio.wait_for(engine.run_task("open notes"), timeout=5)
            assert result["status"] == "stopped"
            engine.runtime.execute.assert_not_awaited()
            client.cancel_turn.assert_awaited_once()

    asyncio.run(scenario())


def test_gateway_mouse_takeover_discards_old_observation():
    async def scenario():
        async with step_engine(Batch()) as (engine, client):
            # Use the virtual runtime throughout, with a simulated cursor jump.
            engine.runtime.mode = "real"
            positions = iter([(0, 0), (100, 0)])
            engine.runtime.cursor_pos = lambda: next(positions, (100, 0))

            async def correct(ev):
                if ev["type"] == "state" and ev["data"].get("reason") == "mouse_takeover":
                    await engine.send_message("skip click")

            engine.broadcaster = correct
            result = await asyncio.wait_for(engine.run_task("open notes"), timeout=5)
            assert result["status"] == "done"
            engine.runtime.execute.assert_not_awaited()
            assert client.frame_seq == 2
            states = [ev["data"] for ev in result["events"] if ev["type"] == "state"]
            assert [(s["state"], s.get("reason"), s["revision"]) for s in states[1:-1]] == [
                ("paused", "mouse_takeover", 0), ("paused", "revision_changed", 1), ("running", "user_idle", 1),
            ]
            assert engine.session.history[-1]["detail"] == "skip click"

    asyncio.run(scenario())


def test_gateway_shortcut_correction_stays_with_the_active_goal():
    async def scenario():
        provider = Batch()
        async with step_engine(provider, local_fast_commands=True) as (engine, _):
            async def correct(ev):
                if ev["type"] == "action" and ev["data"]["action"]["type"] == "noop":
                    await engine.send_message("新建标签页")

            engine.broadcaster = correct
            result = await asyncio.wait_for(engine.run_task("Search for the manual in the browser"), timeout=5)
            assert result["status"] == "done"
            assert len(provider.prompts) == 2 and provider.prompts[-1][-1] == "新建标签页"
            assert not any(call.args[0].type in {"key", "click"} for call in engine.runtime.execute.await_args_list)
            assert not any(ev["type"] == "tier" and ev["data"].get("tier") == "L0" for ev in result["events"])

    asyncio.run(scenario())


def test_gateway_mid_session_l0_guidance_bypasses_vlm():
    async def scenario():
        provider = Batch()
        async with step_engine(provider, local_fast_commands=True) as (engine, client):
            client.send_user_message = AsyncMock(wraps=client.send_user_message)
            client.cancel_turn = AsyncMock(wraps=client.cancel_turn)

            async def correct(ev):
                if ev["type"] == "action" and ev["data"]["action"]["type"] == "noop":
                    await engine.send_message("上下上下。")

            engine.broadcaster = correct
            result = await asyncio.wait_for(engine.run_task("页面是2048游戏，按照我的指挥按方向键。"), timeout=5)
            assert result["status"] == "done"
            # Only the first turn calls the provider. L0 handles the mid-session arrow sequence.
            assert len(provider.prompts) == 1
            client.send_user_message.assert_not_awaited()
            client.cancel_turn.assert_awaited()
            executed_keys = [call.args[0].keys for call in engine.runtime.execute.await_args_list if call.args[0].type == "key"]
            assert executed_keys == ["up", "down", "up", "down"]
            assert any(ev["type"] == "tier" and ev["data"].get("tier") == "L0" for ev in result["events"])

    asyncio.run(scenario())


@pytest.mark.parametrize("phase", ["confirm_request", "auto_overlay", "action"])
def test_loss_during_a_gateway_proposal_retires_the_entire_batch(phase):
    async def scenario():
        click = {**CLICK, "label": "Send message"} if phase == "confirm_request" else CLICK
        model = Script([click, CLICK], [DONE])
        async with desktop("gateway", model, policy="balanced") as (engine, rt):
            requests, lost = [], asyncio.Event()

            async def drop(event):
                if event["type"] != phase or lost.is_set():
                    return
                if phase == "confirm_request":
                    requests.append(event["data"]["request_id"])
                client = engine._gateway
                await client._ws.close()
                await asyncio.wait_for(client._reader_task, 2)
                lost.set()

            engine.broadcaster = drop
            task = asyncio.create_task(engine.run_task("Inspect the toolbar"))
            await asyncio.wait_for(lost.wait(), 3)
            result = await asyncio.wait_for(task, 2)
            assert result["status"] == "stopped" and result["stop_reason"] == "gateway_lost"
            assert len(model.requests) == 1 and rt.execute.await_count == int(phase == "action")
            assert any(e["type"] == "error" and e["data"].get("code") == "gateway_lost" for e in result["events"])
            assert not any(e["type"] == "done" for e in result["events"])
            assert not engine._pending_confirm_payload and not engine.active
            if requests:
                assert not engine.resolve_confirmation(True, requests[0], hud_click=True)

    asyncio.run(scenario())


def test_loss_before_any_proposal_can_resume_the_pending_turn_once():
    async def scenario():
        ready, resume = asyncio.Event(), asyncio.Event()

        class Delayed(Script):
            async def stream_raw(self, ctx):
                if not self.requests:
                    ready.set()
                    await resume.wait()
                async for part in super().stream_raw(ctx):
                    yield part

        plan = Delayed([CLICK], [DONE])
        async with desktop("gateway", plan, policy="permissive") as (engine, rt):
            task = asyncio.create_task(engine.run_task("Inspect the toolbar"))
            await asyncio.wait_for(ready.wait(), 3)
            gateway = engine._gateway
            sid = gateway.session_id
            reconnected = asyncio.Event()
            reconnect = gateway.reconnect_and_resume

            async def observe():
                result = await reconnect()
                if result["type"] == "welcome.resume" and gateway.session_id == sid:
                    reconnected.set()
                return result

            gateway.reconnect_and_resume = observe
            await gateway._ws.close()
            await asyncio.wait_for(reconnected.wait(), 3)
            resume.set()
            result = await asyncio.wait_for(task, 4)
            assert result["status"] == "done" and len(plan.requests) == 2
            rt.execute.assert_awaited_once()

    asyncio.run(scenario())
