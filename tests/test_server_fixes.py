import asyncio
import json

import pytest
from aiohttp.test_utils import TestClient, TestServer

from openskydive.backends.virtual import VirtualRuntime
from openskydive.config import Settings
from openskydive.server import Hub, WsClient, create_app
from openskydive.store import Store


def make_app(tmp_path, **kwargs):
    settings = kwargs.pop("settings", Settings(provider="mock", step_delay_ms=0, cursor_speed=0, fps=10))
    runtime = kwargs.pop("runtime", VirtualRuntime())
    store = kwargs.pop("store", Store(tmp_path / "server.db"))
    app = create_app(settings, runtime=runtime, store=store, persist_settings=False, **kwargs)
    return app, settings, runtime


@pytest.mark.parametrize("transport", ["ws", "http"])
@pytest.mark.parametrize("fresh_edit", ["Name field", "Type hello in Notepad", "我来接管"])
def test_voice_reply_is_bound_to_one_question_and_keeps_its_source(tmp_path, monkeypatch, transport, fresh_edit):
    from openskydive.agent import AgentEngine

    async def plan(self, session):
        if not await self._ask_user(session, "Which window?"):
            return "stopped"
        if not await self._ask_user(session, "Which field?"):
            return "stopped"
        return "done"

    async def main():
        monkeypatch.setattr(AgentEngine, "_run_turns", plan)
        app, _, runtime = make_app(tmp_path)
        async with TestClient(TestServer(app)) as client:
            async with client.ws_connect("/ws?frames=0") as socket:
                snap = await socket.receive_json(timeout=3)
                revision = snap["data"]["settings"]["connection_revision"]

                async def receive(kind):
                    while True:
                        message = await socket.receive_json(timeout=3)
                        event = message.get("event", message)
                        if event["type"] == kind:
                            return event

                async def send_answer(message, *, expired=False):
                    if transport == "http":
                        response = await client.post("/api/session/message", json=message)
                        assert response.status == (409 if expired else 200)
                        if not expired:
                            assert (await response.json())["ok"] is True
                    else:
                        await socket.send_json(message)
                        if expired:
                            err = (await receive("error"))["message"]
                            assert "question changed" in err or "Connection changed" in err

                await socket.send_json({"type": "task", "text": "Choose one"})
                ask = await receive("ask")
                reply = {"type": "message", "source": "voice", "revision": revision, "text": "Notes",
                         "reply_to": ask["session_id"], "reply_revision": 0}
                for stale in ({"reply_to": None}, {"reply_revision": False}, {"reply_revision": "0"},
                              {"reply_revision": 1}, {"revision": False}, {"revision": str(revision)}):
                    await send_answer({**reply, "text": "stop", **stale}, expired=True)
                await send_answer(reply)
                assert (await receive("user_message"))["data"] == {"text": "Notes", "source": "voice"}
                assert (await receive("ask"))["session_id"] == ask["session_id"]
                await send_answer({**reply, "text": "stop"}, expired=True)
                # A current voice reply, including an edit, continues the same task.
                await send_answer({**reply, "reply_revision": 1, "text": fresh_edit})
                if fresh_edit == "我来接管":
                    end = await receive("session_end")
                    assert end["data"]["status"] == "stopped"
                    assert end["data"]["stop_reason"] == "voice_stop"
                    return
                answer = await receive("user_message")
                assert answer["data"] == {"text": fresh_edit, "source": "voice"}
                end = await receive("session_end")
                assert end["session_id"] == answer["session_id"] == ask["session_id"]
                assert end["data"]["status"] == "done"
    asyncio.run(main())


@pytest.mark.parametrize("gateway", [False, True])
@pytest.mark.parametrize("voice", ["stream", "whisper"])
def test_step_speech_interrupt_retires_only_the_matching_review(tmp_path, gateway, voice):
    from openskydive.agent import AgentEngine

    async def main():
        settings = Settings(provider="mock", gateway_profile="step", voice_input=voice,
                            stt_base_url="http://127.0.0.1:1", gateway_url="http://127.0.0.1:1" if gateway else "")
        app, _, _ = make_app(tmp_path, settings=settings)

        async def pending_confirm(self, session):
            from openskydive.actions import Action, ParsedPlan
            from openskydive.safety import Verdict

            action = Action(type="type", text="rm -v -r -f /tmp/build")
            verdict = Verdict("confirm", "destructive", "Confirm risky action")
            await self._ask_confirmation(session, 1, action, verdict, ParsedPlan(action=action), [])
            return "stopped"

        original_run = AgentEngine._run_turns
        AgentEngine._run_turns = pending_confirm
        try:
            async with TestClient(TestServer(app)) as client:
                async with client.ws_connect("/ws?frames=0") as socket:
                    snap = await socket.receive_json(timeout=3)
                    revision = snap["data"]["settings"]["connection_revision"]

                    async def receive(kind):
                        while True:
                            message = await socket.receive_json(timeout=3)
                            if message["type"] == kind:
                                return message
                            if message["type"] == "event" and message["event"]["type"] == kind:
                                return message["event"]

                    async def review():
                        await socket.send_json({"type": "task", "source": "voice", "revision": revision,
                                                "text": "remove temp build"})
                        request = await receive("confirm_request")
                        return request["session_id"], request["data"]["request_id"]

                    sid, rid = await review()
                    onset = {"type": "speech_interrupt", "revision": revision, "session_id": sid}
                    scoped = {"type": "stop", "reason": "voice_stop", "keep_listening": True,
                              "revision": revision, "session_id": sid, "reply_revision": 0}
                    for stale in ({"session_id": "other"}, {"session_id": None}, {"revision": revision + 1},
                                  {"revision": False}, {"revision": str(revision)},
                                  {"reply_revision": False}, {"reply_revision": "0"}, {"reply_revision": 1}):
                        await socket.send_json({**scoped, **stale})
                        assert (await receive("error"))["code"] == "voice_stop_stale"
                    await socket.send_json({"type": "stop", "reason": "voice_stop", "revision": False})
                    assert (await receive("error"))["code"] == "voice_stop_stale"
                    unbound = await client.post("/api/session/message", json={"source": "voice", "text": "yes"})
                    assert unbound.status == 409
                    bad_rev = await client.post("/api/session/start", json={
                        "source": "voice", "revision": False, "text": "click ok",
                    })
                    assert bad_rev.status == 409
                    await socket.send_json(onset)  # No microphone listener yet.
                    await socket.send_json({"type": "voice_state", "state": "listening", "revision": revision})
                    await socket.send_json({**onset, "session_id": "other"})
                    await socket.send_json({**onset, "revision": revision + 1})
                    await socket.send_json({**onset, "revision": False})
                    await socket.send_json({**onset, "revision": str(revision)})
                    await socket.send_json({"type": "speech_interrupt", "revision": revision})
                    await socket.send_json({"type": "message", "text": "yes", "reply_to": sid})
                    assert "question changed" in (await receive("error"))["message"]
                    await socket.send_json({"type": "ping"})
                    await receive("pong")
                    status = (await (await client.get("/api/status")).json())["status"]
                    assert status["active"] and status["confirmation"]["request_id"] == rid

                    await socket.send_json(onset)
                    assert (await receive("session_end"))["data"]["status"] == "stopped"
                    expired = await client.post("/api/session/confirm", json={
                        "approved": True, "request_id": rid,
                    })
                    assert (await expired.json())["ok"] is False
                    await socket.send_json({"type": "task", "source": "voice", "previous_session": None,
                                            "revision": revision, "text": "a stale final"})
                    assert "Task changed" in (await receive("error"))["message"]
                    stale_start = await client.post("/api/session/start", json={
                        "source": "voice", "previous_session": None, "revision": revision, "text": "a stale final",
                    })
                    assert stale_start.status == 409
                    new_id, new_rid = await review()
                    assert new_id != sid
                    await socket.send_json(scoped)
                    assert (await receive("error"))["code"] == "voice_stop_stale"
                    await socket.send_json(onset)
                    await socket.send_json({"type": "voice_state", "state": "idle", "revision": revision})
                    await socket.send_json({**onset, "session_id": new_id})
                    await socket.send_json({"type": "ping"})
                    await receive("pong")
                    rejected = await client.post("/api/session/confirm", json={"approved": False, "request_id": new_rid})
                    assert (await rejected.json())["ok"] is True
                    assert (await receive("session_end"))["data"]["status"] == "stopped"
        finally:
            AgentEngine._run_turns = original_run

    asyncio.run(main())


@pytest.mark.parametrize("gateway", [False, True])
@pytest.mark.parametrize("control", ["speech_interrupt", "stop"])
def test_step_speech_controls_follow_the_answer_in_the_same_session(tmp_path, monkeypatch, gateway, control):
    from openskydive.agent import AgentEngine

    async def ask_then_wait(self, session):
        if not await self._ask_user(session, "Which window?"):
            return "stopped"
        if control == "speech_interrupt":
            return "done" if await self._ask_user(session, "Which field?") else "stopped"
        await self._wait_for_mouse_idle(session, (5, 5))
        return "stopped" if self._cancel.is_set() else "done"

    async def scenario():
        monkeypatch.setattr(AgentEngine, "_run_turns", ask_then_wait)
        settings = Settings(provider="mock", gateway_profile="step", voice_input="stream",
                            stt_base_url="http://127.0.0.1:1", gateway_url="http://127.0.0.1:1" if gateway else "")
        app, _, _ = make_app(tmp_path, settings=settings)
        async with TestClient(TestServer(app)) as client:
            async with client.ws_connect("/ws?frames=0") as socket:
                snap = await socket.receive_json(timeout=3)
                revision = snap["data"]["settings"]["connection_revision"]

                async def receive(kind):
                    while True:
                        message = await socket.receive_json(timeout=3)
                        event = message.get("event", message)
                        if event["type"] == kind:
                            return event

                await socket.send_json({"type": "voice_state", "state": "listening", "revision": revision})
                await socket.send_json({"type": "task", "text": "Choose one"})
                first = await receive("ask")
                sid = first["session_id"]
                await socket.send_json({"type": "message", "text": "Notes", "reply_to": sid})
                resumed = (await receive("state"))["data"]
                assert (resumed["state"], resumed["revision"]) == ("running", 1)
                current = (await receive("state"))["data"]
                target = "waiting_user" if control == "speech_interrupt" else "paused"
                assert (current["state"], current["session_id"], current["revision"]) == (target, sid, 1)
                if target == "waiting_user":
                    assert (await receive("ask"))["data"]["text"] == "Which field?"

                request = {"type": control, "revision": revision, "session_id": sid}
                if control == "stop":
                    request["reason"] = "voice_stop"
                for stale in ({}, {"reply_revision": 0}, {"reply_revision": 2},
                              {"reply_revision": "1"}, {"reply_revision": True}):
                    await socket.send_json({**request, **stale})
                    if control == "stop":
                        error = await receive("error")
                        assert error["code"] == "voice_stop_stale" and error["message"]
                await socket.send_json({"type": "ping"})
                await receive("pong")
                status = (await (await client.get("/api/status")).json())["status"]
                assert status["active"] and status["state"] == target and status["revision"] == 1

                await socket.send_json({**request, "reply_revision": 1})
                stopped = await receive("stopped")
                assert stopped["session_id"] == sid
                assert stopped["data"]["reason"] == ("speech_onset" if control == "speech_interrupt" else "voice_stop")
                idle = (await receive("state"))["data"]
                assert (idle["state"], idle["revision"]) == ("idle", 1)

    asyncio.run(scenario())


def test_hud_can_skip_cached_preview_and_subscribe_later(tmp_path):
    async def main():
        app, _, _ = make_app(tmp_path)
        async with TestClient(TestServer(app)) as client:
            # Prime the first preview before any websocket subscribes.
            preview = await client.get("/api/frame.jpg")
            assert preview.status == 200 and await preview.read()
            async with client.ws_connect("/ws?frames=0") as hud:
                assert (await hud.receive_json(timeout=5))["type"] == "snapshot"
                await hud.send_json({"type": "ping"})
                assert (await hud.receive_json(timeout=5))["type"] == "pong"
                await hud.send_json({"type": "frames", "enabled": True})
                frame = await hud.receive_json(timeout=5)
                assert frame["type"] == "frame" and frame["data"]["jpeg"]
            # Existing preview clients still get a frame on connect.
            async with client.ws_connect("/ws") as viewer:
                assert (await viewer.receive_json(timeout=5))["type"] == "snapshot"
                assert (await viewer.receive_json(timeout=5))["type"] == "frame"

    asyncio.run(main())


def test_settings_preview_suppresses_cached_and_in_flight_frames(tmp_path):
    async def main():
        from PIL import Image

        private = r"Z:\profile\.openskydive\config.json - Sublime Text"
        title = "Safe"
        captures = 0
        rt = VirtualRuntime()
        rt.mode = "real"
        rt.foreground_window_title = lambda: title

        async def capture():
            nonlocal captures, title
            captures += 1
            if captures == 2:
                title = private
            return Image.new("RGB", rt.size)

        rt.capture = capture
        app, _, _ = make_app(tmp_path, runtime=rt)
        async with TestClient(TestServer(app)) as client:
            assert (await client.get("/api/frame.jpg")).status == 200
            title = private
            assert (await client.get("/api/frame.jpg")).status == 403
            assert captures == 1
            title = "Safe"
            assert (await client.get("/api/frame.jpg")).status == 403
            async with client.ws_connect("/ws") as viewer:
                assert (await viewer.receive_json(timeout=3))["type"] == "snapshot"
                await asyncio.sleep(0.15)
                await viewer.send_json({"type": "ping"})
                assert (await viewer.receive_json(timeout=3))["type"] == "pong"
                assert captures == 2
                title = "Safe"
                assert (await viewer.receive_json(timeout=3))["type"] == "frame"
    asyncio.run(main())


def test_rest_rejects_bad_json_shapes_and_invalid_ints(tmp_path):
    app, settings, runtime = make_app(tmp_path)

    async def main():
        async with TestClient(TestServer(app)) as client:
            routes = [
                ("POST", "/api/session/start"),
                ("POST", "/api/session/message"),
                ("POST", "/api/session/confirm"),
                ("POST", "/api/annotate"),
                ("POST", "/api/memories"),
                ("PUT", "/api/settings"),
            ]
            for method, path in routes:
                r = await client.request(method, path, data="{not-json", headers={"Content-Type": "application/json"})
                assert r.status == 400, (method, path)
                r = await client.request(method, path, json=["not", "an", "object"])
                assert r.status == 400, (method, path)

            r = await client.get("/api/sessions?limit=abc")
            assert r.status == 400
            r = await client.get("/api/sessions/does-not-exist")
            assert r.status == 404
            r = await client.delete("/api/memories/not-an-int")
            assert r.status == 400

    asyncio.run(main())


def test_confirm_string_false_does_not_approve(tmp_path):
    async def main():
        app, settings, runtime = make_app(tmp_path)
        async with TestClient(TestServer(app)) as client:
            r = await client.post("/api/session/start", json={"text": "Send a message: should not send"})
            assert r.status == 200

            async def wait_status(predicate, timeout=4.0):
                loop = asyncio.get_running_loop()
                deadline = loop.time() + timeout
                while loop.time() < deadline:
                    r = await client.get("/api/status")
                    status = (await r.json())["status"]
                    if predicate(status):
                        return status
                    await asyncio.sleep(0.02)
                raise AssertionError("timed out waiting for session status")

            status = await wait_status(lambda s: s.get("confirmation") is not None)
            rid = status["confirmation"]["request_id"]
            r = await client.post("/api/session/confirm", json={"approved": "false", "request_id": rid})
            assert (await r.json())["ok"] is True
            await wait_status(lambda s: not s.get("active") and s.get("state") == "idle")
            assert runtime.desktop.messages == []
            assert runtime.desktop.draft == "should not send"

    asyncio.run(main())


def test_settings_persistence_isolation_and_api_key_mask(monkeypatch, tmp_path):
    monkeypatch.setenv("OPENSKYDIVE_HOME", str(tmp_path / "home"))
    config_file = tmp_path / "home" / "config.json"

    async def first_app():
        settings = Settings(provider="mock", api_key="secret-key", step_delay_ms=0, cursor_speed=0)
        runtime = VirtualRuntime()
        store = Store(tmp_path / "s1.db")
        app = create_app(settings, runtime=runtime, store=store, persist_settings=False)
        async with TestClient(TestServer(app)) as client:
            r = await client.put("/api/settings", json={"policy": "strict", "api_key": "••••"})
            data = await r.json()
            assert data["policy"] == "strict"
            assert data["api_key"] == ""
            assert data["has_api_key"] is True
            assert settings.api_key == "secret-key"

            bad = await client.put("/api/settings", json={"windows_uia_actions": ["false"]})
            assert bad.status == 400 and not settings.windows_uia_actions
            saved = await client.put("/api/settings", json={"openai_json_format": "normalized"})
            assert (await saved.json())["openai_json_format"] == "normalized"

            r = await client.put("/api/settings", json={"clear_api_key": "false"})
            data = await r.json()
            assert data["has_api_key"] is True
            assert not config_file.exists()

            r = await client.put("/api/settings", json={"clear_api_key": True})
            data = await r.json()
            assert data["has_api_key"] is False

    async def second_app():
        settings = Settings(provider="mock", step_delay_ms=0, cursor_speed=0)
        runtime = VirtualRuntime()
        store = Store(tmp_path / "s2.db")
        app = create_app(settings, runtime=runtime, store=store, persist_settings=True)
        async with TestClient(TestServer(app)) as client:
            r = await client.put("/api/settings", json={"fps": 7})
            assert r.status == 200
        saved = json.loads(config_file.read_text(encoding="utf-8"))
        assert saved["fps"] == 7

    asyncio.run(first_app())
    assert not config_file.exists()
    asyncio.run(second_app())
    assert config_file.exists()


def test_cross_origin_requests_and_websockets_rejected(tmp_path):
    app, settings, runtime = make_app(tmp_path)

    async def main():
        async with TestClient(TestServer(app)) as client:
            r = await client.post(
                "/api/memories",
                json={"text": "blocked"},
                headers={"Origin": "http://evil.example"},
            )
            assert r.status == 403
            r = await client.get("/api/health", headers={"Sec-Fetch-Site": "cross-site"})
            assert r.status == 403
            r = await client.get("/api/health", headers={"Origin": "null"})
            assert r.status == 403

            origin = f"http://{client.host}:{client.port}"
            r = await client.post(
                "/api/memories",
                json={"text": "allowed"},
                headers={"Origin": origin},
            )
            assert r.status == 200
            r = await client.get("/api/memories")
            assert [m["text"] for m in (await r.json())["memories"]] == ["allowed"]

            with pytest.raises(Exception):
                await client.ws_connect("/ws", headers={"Origin": "http://evil.example"})

    asyncio.run(main())


def test_ws_client_enqueue_shutdown_when_full_and_drops_frames(tmp_path):
    class FakeWs:
        closed = False

    client = WsClient(FakeWs())
    for i in range(client.queue.maxsize):
        client.enqueue({"type": "event", "n": i})
    assert client.queue.qsize() == client.queue.maxsize
    client.enqueue({"type": "frame", "data": {}})
    assert client.queue.qsize() == client.queue.maxsize
    client.enqueue(None)
    items = []
    while not client.queue.empty():
        items.append(client.queue.get_nowait())
    assert items[-1] is None
    assert not any(isinstance(item, dict) and item.get("type") == "frame" for item in items)
    assert items[0] == {"type": "event", "n": 1}


def test_slow_writer_keeps_only_latest_pending_frame_after_earlier_controls():
    async def main():
        started = asyncio.Event()
        release = asyncio.Event()
        sent = []

        class SlowWs:
            closed = False

            async def send_json(self, message):
                sent.append(message)
                started.set()
                await release.wait()

        client = WsClient(SlowWs())
        first = {"type": "frame", "data": {"seq": 0}}
        client.enqueue(first)
        writer = asyncio.create_task(client.writer())
        await asyncio.wait_for(started.wait(), timeout=2)
        # seq 0 is already in flight. Controls must not be overtaken when
        # newer frames replace a frame that was ahead of them in the queue.
        for seq in range(1, 120):
            client.enqueue({"type": "frame", "data": {"seq": seq}})
            if seq in (1, 80):
                client.enqueue({"type": "event", "n": seq})
        assert client.queue.qsize() == 3
        client.enqueue(None)
        release.set()
        await asyncio.wait_for(writer, timeout=2)
        assert sent == [
            first, {"type": "event", "n": 1}, {"type": "event", "n": 80},
            {"type": "frame", "data": {"seq": 119}},
        ]

    asyncio.run(main())


def test_frame_opt_out_discards_pending_frame_only_for_that_client():
    class FakeWs:
        closed = False

    async def main():
        hub = Hub()
        live, paused = WsClient(FakeWs()), WsClient(FakeWs())
        hub.add(live)
        hub.add(paused)
        event = {"type": "event", "n": 1}
        latest = {"type": "frame", "data": {"seq": 2}}
        await hub.publish({"type": "frame", "data": {"seq": 1}})
        await hub.publish(event)
        paused.frames = False
        assert hub.frame_subscribers == 1
        await hub.publish(latest)
        assert paused.queue.get_nowait() == event
        assert paused.queue.empty()
        assert live.queue.get_nowait() == event
        assert live.queue.get_nowait() == latest
        paused.frames = True
        await hub.publish({"type": "frame", "data": {"seq": 3}})
        assert paused.queue.get_nowait()["data"]["seq"] == 3

    asyncio.run(main())


def test_full_queue_evicts_pending_frame_before_controls_and_preserves_shutdown():
    class FakeWs:
        closed = False

    client = WsClient(FakeWs())
    controls = [{"type": "event", "n": i} for i in range(client.queue.maxsize - 1)]
    client.enqueue(controls[0])
    client.enqueue({"type": "frame", "data": {"seq": 1}})
    for event in controls[1:]:
        client.enqueue(event)
    assert client.queue.full()
    client.enqueue(None)
    client.enqueue({"type": "event", "n": 100})
    client.enqueue({"type": "frame", "data": {"seq": 2}})
    assert [client.queue.get_nowait() for _ in range(client.queue.qsize())] == controls + [None]
