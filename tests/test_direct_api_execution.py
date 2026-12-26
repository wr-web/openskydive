"""Exercise provider, parser and dispatcher together using only a local stub and synthetic pixels."""

import asyncio
import json

import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer
from PIL import Image

from openskydive.agent import AgentEngine
from openskydive.backends.base import ActionResult, Runtime
from openskydive.config import Settings
from openskydive.store import Store


class RecordingRuntime(Runtime):
    def __init__(self, size, *, fail=False):
        self._size = size
        self.fail = fail
        self.inputs = []

    @property
    def size(self):
        return self._size

    async def capture(self):
        return Image.new("RGB", self.size, "white" if self.inputs else "black")

    async def execute(self, action, **kwargs):
        self.inputs.append(action)
        return ActionResult(False, "Target unavailable") if self.fail else ActionResult(True, "Delivered")


async def _run(runtime, steps, *, stream=True, batch=False, expected_status="done", on_request=None):
    requests = []

    async def chat(request):
        body = await request.json()
        requests.append(body["messages"])
        if on_request:
            on_request(len(requests))
        proposal = steps if batch else steps[len(requests) - 1:len(requests)]
        proposal = proposal or [{"type": "done", "text": "Checked new frame"}]
        call = {
            "index": 0, "id": f"call_{len(requests)}", "type": "function",
            "function": {"name": "desktop", "arguments": json.dumps({"steps": proposal})},
        }
        event = {"choices": [{"index": 0, "delta": {"tool_calls": [call]}}]}
        return web.Response(content_type="text/event-stream", text=f"data: {json.dumps(event)}\n\ndata: [DONE]\n\n")

    app = web.Application()
    app.router.add_post("/v1/chat/completions", chat)
    async with TestServer(app) as server:
        settings = Settings(
            provider="openai", base_url=str(server.make_url("/v1")), model="stub", api_key="stub",
            local_fast_commands=False, monitor="off", step_delay_ms=0, stream_actions=stream,
        )
        store = Store(":memory:")
        engine = AgentEngine(settings, runtime, store)
        try:
            # Cancelling the runner looks like a user stop. Keep the fixture
            # watchdog independent of 4K image processing on shared runners.
            task = asyncio.create_task(engine.run_task("Interact with the canvas"))
            done, _ = await asyncio.wait({task}, timeout=45)
            assert done, "Direct API fixture timed out before the controller finished"
            result = task.result()
            assert result["status"] == expected_status, result["events"]
            runtime.events = result["events"]
            return requests
        finally:
            await engine.close()
            store.close()


@pytest.mark.parametrize("size", [(1920, 1080), (3840, 2160)])
@pytest.mark.parametrize("kind", ["click", "drag"])
def test_tool_coordinates_reach_runtime_once_in_native_pixels(size, kind):
    runtime = RecordingRuntime(size)
    step = {"type": kind, "label": "Canvas", "x": 500, "y": 500}
    if kind == "drag":
        step.update(to_x=750, to_y=250)
    asyncio.run(_run(runtime, [step]))
    (action,) = runtime.inputs
    w, h = size
    assert action.type == kind
    assert (action.x, action.y) == pytest.approx((w // 2, h // 2), abs=2)
    if kind == "drag":
        target = (round((w - 1) * 0.75), round((h - 1) * 0.25))
        assert (action.to_x, action.to_y) == pytest.approx(target, abs=2)


@pytest.mark.parametrize("stream", [True, False])
@pytest.mark.parametrize("fail", [True, False])
def test_dispatch_checks_new_screen_and_receipt_before_done(stream, fail):
    runtime = RecordingRuntime((960, 540), fail=fail)
    steps = [{"type": "click", "x": 500, "y": 500, "label": "Canvas"}]
    requests = asyncio.run(_run(runtime, steps, stream=stream, expected_status="error" if fail else "done"))
    assert [a.type for a in runtime.inputs] == ["click"]
    if fail:
        assert len(requests) == 1
        assert any(e["data"].get("code") == "click_uncertain" for e in runtime.events)
        assert not any(e["type"] == "done" for e in runtime.events)
        return
    assert len(requests) == 2, "The model must see the updated screen before declaring success"
    first, second = requests
    images = [
        [part["image_url"]["url"] for part in messages[-1]["content"] if part["type"] == "image_url"]
        for messages in (first, second)
    ]
    assert images[0] and images[1] and images[0][-1] != images[1][-1]


@pytest.mark.parametrize("stream", [True, False])
def test_shortcut_and_type_require_a_new_frame(stream):
    text = {"type": "type", "text": "2048"}
    focus = {"type": "key", "keys": "ctrl+l"}
    launch = {"type": "open_app", "text": "browser"}
    runtime = RecordingRuntime((960, 540))
    requests = asyncio.run(_run(runtime, [launch, focus, text], stream=stream))
    assert len(requests) == 4
    assert [a.type for a in runtime.inputs] == ["open_app", "key", "type"]

    for steps in ([focus, text], [launch, focus, text], [focus, {"type": "done", "text": "Premature"}]):
        runtime = RecordingRuntime((960, 540))
        requests = asyncio.run(_run(runtime, steps, stream=stream, batch=True, expected_status="error"))
        assert not runtime.inputs and len(requests) == 1


def test_focus_change_discards_pending_typing():
    class ChangingWindow(RecordingRuntime):
        window = 1

        def foreground_window_id(self):
            return self.window

    runtime = ChangingWindow((960, 540))

    def change_during_inference(turn):
        if turn == 2:
            runtime.window = 2

    requests = asyncio.run(_run(runtime, [
        {"type": "key", "keys": "ctrl+l"}, {"type": "type", "text": "2048"},
    ], on_request=change_during_inference, expected_status="done"))
    # Under D175, non-protected foreground changes in Route A no longer abort pending typing.
    assert [a.type for a in runtime.inputs] == ["key", "type"]
    assert len(requests) == 3


# Exercise real parsers and the controller together. The server never sees the verifier.
_PROTOCOLS = ("openai", "deepseek", "anthropic", "gemini")
_CLICK = json.dumps({"action": {"type": "click", "x": 47, "y": 78, "label": "Canvas"}})
# Upstream Gemini always uses norm1000 coordinates and converts to pixels in the adapter.
_CLICK_GEMINI = json.dumps({"action": {"type": "click", "x": 49, "y": 144, "label": "Canvas"}})
_DONE = json.dumps({"action": {"type": "done"}})
_HIDDEN = json.dumps({"action": {"type": "click", "x": 228, "y": 310, "label": "Discard"}})
_INVALID_PIXEL = {
    "duplicate-action": '{"action":{"type":"done"},"action":{"type":"click","x":47,"y":78}}',
    "incomplete-tail": _CLICK + '\n{"action":',
}


def _frames(protocol, text, fault=""):
    blocked = fault == "blocked"
    truncated = fault == "truncated"
    if protocol == "gemini":
        part = {"text": text}
        if fault == "thought":
            part["thought"] = True
        if fault == "mixed":
            part["functionCall"] = {"name": "desktop"}
        choice = {"index": 0, "content": {"role": "model", "parts": [part]}}
        reason = "SAFETY" if blocked else ("MAX_TOKENS" if truncated else "STOP")
        return [
            {"candidates": [{"content": {"parts": [{"text": _HIDDEN, "thought": True}]}}]},
            {"candidates": [choice, choice] if fault == "multiple" else [choice]},
            {"candidates": [{"index": 1 if fault == "index" else 0, "finishReason": reason}]},
        ]
    if protocol == "anthropic":
        reason = "max_tokens" if (blocked or truncated) else "end_turn"
        return [
            {"type": "message_start", "message": {"role": "assistant", "content": [], "usage": {"input_tokens": 9}}},
            {"type": "content_block_start", "index": 0, "content_block": {"type": "thinking"}},
            {"type": "content_block_delta", "index": 0, "delta": {"type": "thinking_delta", "thinking": _HIDDEN}},
            {"type": "content_block_stop", "index": 0},
            {"type": "content_block_start", "index": 1,
             "content_block": {"type": "tool_use" if fault == "mixed" else "text", "text": ""}},
            {"type": "content_block_delta", "index": 0 if fault == "index" else 1,
             "delta": {"type": "text_delta", "text": text}},
            {"type": "content_block_stop", "index": 1},
            {"type": "message_delta", "delta": {"stop_reason": reason}},
            {"type": "message_stop"},
        ]
    message = {"role": "assistant", "content": text, "reasoning_content": _HIDDEN}
    if fault == "mixed":
        message["refusal"] = "unavailable"
    choice = {"index": 0, "delta": message}
    reason = "content_filter" if blocked else ("length" if truncated else "stop")
    return [
        {"choices": [choice, choice] if fault == "multiple" else [choice]},
        {"choices": [{"index": 1 if fault == "index" else 0, "delta": {},
                      "finish_reason": reason}]},
    ]


def _wire(events):
    return "".join(f"data: {json.dumps(event)}\n\n" for event in events).encode()


def _controller(protocol, url, runtime, store, stream, **kwargs):
    settings = Settings(
        provider=protocol, model="stub", base_url=url, api_key="test", vision_only=True,
        openai_tool_calling=False, openai_json_format="pixel", local_fast_commands=False, monitor="off",
        step_delay_ms=0, max_steps=3, stream_actions=stream, takeover_guard=True,
    )
    return AgentEngine(settings, runtime, store, **kwargs)


@pytest.mark.parametrize("stream", [False, True], ids=["buffered", "stream"])
@pytest.mark.parametrize("protocol,fault", [
    (protocol, fault) for protocol in _PROTOCOLS
    for fault in ("", "blocked", "truncated", "missing", "late-error", "malformed", "mixed", "index")
] + [
    (protocol, fault) for protocol in ("openai", "deepseek", "anthropic") for fault in _INVALID_PIXEL
] + [("gemini", "thought"), ("gemini", "multiple"), ("openai", "multiple"), ("deepseek", "multiple")])
def test_direct_response_must_succeed_before_the_first_action(protocol, stream, fault):
    async def scenario():
        requests = []

        async def answer(request):
            requests.append(await request.json())
            first = len(requests) == 1
            click_text = _CLICK_GEMINI if protocol == "gemini" else _CLICK
            click_text = _INVALID_PIXEL.get(fault, click_text)
            events = _frames(protocol, click_text if first else _DONE, fault if first else "")
            wire = _wire(events)
            if first and fault in ("missing", "late-error", "malformed"):
                wire = _wire(events[:-1])
                if fault == "late-error":
                    wire += _wire([{"type": "error", "error": {"message": "private detail"}}])
                if fault == "malformed":
                    wire += b"data: invalid\n\n" + _wire(events[-1:])
            return web.Response(content_type="text/event-stream", body=wire)

        app = web.Application()
        app.router.add_post("/{part:.*}", answer)
        async with TestServer(app) as server:
            runtime, store = RecordingRuntime((960, 540)), Store(":memory:")
            controller = _controller(protocol, str(server.make_url("/")), runtime, store, stream)
            try:
                result = await asyncio.wait_for(controller.run_task("Interact with the canvas"), 8)
                assert "private detail" not in json.dumps(result["events"])
                if fault:
                    assert result["status"] == "error" and len(requests) == 1 and not runtime.inputs
                    assert not any(e["type"] in {"action", "model_proposal", "done"} for e in result["events"])
                else:
                    assert result["status"] == "done" and len(requests) == 2
                    assert [(a.type, a.x, a.y) for a in runtime.inputs] == [("click", 47, 78)]
            finally:
                await controller.close()
                store.close()

    asyncio.run(scenario())


@pytest.mark.parametrize("protocol", _PROTOCOLS)
@pytest.mark.parametrize("stream", [True, False])
@pytest.mark.parametrize("takeover", [False, True])
def test_stop_while_awaiting_terminal_event_discards_the_visible_prefix(protocol, stream, takeover):
    class Cursor(RecordingRuntime):
        mode = "real"  # Synthetic movement only. No OS runtime or global input.
        pos = (0, 0)

        def cursor_pos(self):
            return self.pos

    async def scenario():
        pending = asyncio.Event()
        release = asyncio.Event()
        taken = asyncio.Event()
        requests = []

        async def collect(event):
            if event["type"] == "state" and event["data"].get("reason") == "mouse_takeover":
                taken.set()

        async def answer(request):
            requests.append(await request.json())
            if len(requests) != 1:
                return web.Response(content_type="text/event-stream", body=_wire(_frames(protocol, _DONE)))
            click_text = _CLICK_GEMINI if protocol == "gemini" else _CLICK
            events = _frames(protocol, click_text)
            response = web.StreamResponse(headers={"Content-Type": "text/event-stream"})
            await response.prepare(request)
            await response.write(_wire(events[:-1]))
            pending.set()
            await release.wait()
            try:
                await response.write(_wire(events[-1:]))
            except ConnectionResetError:
                pass
            return response

        app = web.Application()
        app.router.add_post("/{part:.*}", answer)
        async with TestServer(app) as server:
            runtime, store = Cursor((960, 540)), Store(":memory:")
            controller = _controller(protocol, str(server.make_url("/")), runtime, store, stream, broadcaster=collect)
            runner = asyncio.create_task(controller.run_task("Interact with the canvas"))
            try:
                await asyncio.wait_for(pending.wait(), 5)
                if takeover:
                    runtime.pos = (120, 150)
                    await asyncio.wait_for(taken.wait(), 3)
                assert await asyncio.wait_for(controller.stop(), 3)
                release.set()
                result = await asyncio.wait_for(runner, 3)
                assert result["status"] == "stopped" and len(requests) == 1
                assert not runtime.inputs and not any(e["type"] == "action" for e in result["events"])
                assert (await asyncio.wait_for(controller.run_task("Inspect the canvas"), 5))["status"] == "done"
                assert not runtime.inputs and len(requests) == 2
            finally:
                release.set()
                await controller.close()
                await asyncio.gather(runner, return_exceptions=True)
                store.close()

    asyncio.run(scenario())


@pytest.mark.parametrize("protocol", _PROTOCOLS)
@pytest.mark.parametrize("fault", ["", "blocked", "invalid-utf8"])
def test_step_provider_applies_the_same_boundary_to_final_transcripts(protocol, fault):
    from controller_fixture import desktop
    from openskydive.providers.factory import create_provider

    async def scenario():
        requests = []

        async def answer(request):
            requests.append(await request.json())
            click_text = _CLICK_GEMINI if protocol == "gemini" else _CLICK
            events = _frames(protocol, click_text if len(requests) == 1 else _DONE, fault)
            body = _wire(events)
            if fault == "invalid-utf8":
                body = body.replace(b"Canvas", b"Can\xffvas")
            return web.Response(content_type="text/event-stream", body=body)

        app = web.Application()
        app.router.add_post("/{part:.*}", answer)
        async with TestServer(app) as server:
            provider = create_provider(Settings(
                provider=protocol, model="stub", base_url=str(server.make_url("/")), api_key="test",
                openai_tool_calling=False, openai_json_format="pixel",
            ))
            async with desktop("gateway", provider, vision_only=True) as (controller, runtime):
                result = await asyncio.wait_for(controller.run_task("Interact with the canvas", source="voice"), 8)
                if fault:
                    assert result["status"] == "error" and len(requests) == 1
                    runtime.execute.assert_not_awaited()
                else:
                    assert result["status"] == "done" and len(requests) == 2
                    runtime.execute.assert_awaited_once()

    asyncio.run(scenario())
