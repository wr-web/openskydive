"""Built HUD, daemon sockets and isolated applications. No physical audio or global input."""

import asyncio
import json
import os
import sys

import pytest

from benchmarks.hud_replay import hud, measure, start_speech

pytestmark = pytest.mark.skipif(os.getenv("OPENSKYDIVE_TEST_HUD") != "1", reason="Requires a built HUD and Playwright")


@pytest.mark.parametrize("mode", ["whisper", "stream"])
@pytest.mark.parametrize("reconnect", [False, True])
def test_open_socket_without_its_snapshot_cannot_start_input(monkeypatch, reconnect, mode):
    from openskydive.server import WsClient

    async def scenario():
        delivered = asyncio.Event()
        pending = []
        enqueue = WsClient.enqueue
        block = not reconnect

        def delayed(client, message):
            if block and message and message["type"] == "snapshot":
                pending.append((client, message))
                delivered.set()
                return
            enqueue(client, message)

        monkeypatch.setattr(WsClient, "enqueue", delayed)
        async with hud(mode=mode, wait_ready=reconnect) as test:
            page = test.page
            if reconnect:
                block = True
                await page.evaluate("rig.disconnect()")
            await asyncio.wait_for(delivered.wait(), 6)
            await page.wait_for_function("rig.toggle && rig.sockets.at(-1).readyState === WebSocket.OPEN")
            await page.evaluate("() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))")
            await page.evaluate("rig.toggle()")
            locked = await page.evaluate("""() => ({
                text: document.querySelector(".pill-input").disabled,
                voice: document.querySelector(".mic-btn").disabled,
                microphones: rig.mediaRequests,
                audio: !!rig.audio,
                sent: rig.sent,
            })""")
            assert locked == dict(text=True, voice=True, microphones=0, audio=False, sent=[])
            assert not test.engine.active and not test.speech.bytes
            block = False
            assert len(pending) == 1
            enqueue(*pending.pop())
            await page.wait_for_function("document.querySelector('.mic-btn')?.disabled === false")
            assert await page.evaluate("rig.mediaRequests === 0 && !rig.audio && !rig.sent.length")
            await start_speech(test)
            assert await page.evaluate("rig.mediaRequests") == 1
            assert await page.evaluate("!!rig.audio") == (mode == "stream")
    asyncio.run(scenario())


async def _manual_close(test):
    """Wait for the peer to receive flush with no final or acknowledgement sent yet."""
    await start_speech(test)
    await asyncio.wait_for(test.speech.media.wait(), 3)
    await test.page.evaluate("""() => {
        rig.finals = 0;
        rig.audio.addEventListener("message", e => {
            if (JSON.parse(e.data).type === "final") rig.finals++;
        });
        rig.toggle();
    }""")
    await asyncio.wait_for(test.speech.flush_requested.wait(), 3)
    await test.page.wait_for_function("rig.stopped === 1 && document.querySelector('.mic-btn.busy:not(.recording)')")
    assert await test.page.evaluate("rig.audio.readyState === WebSocket.OPEN && !rig.sent.length")
    return test.speech.peer


@pytest.mark.parametrize("transport", ["direct", "gateway"])
@pytest.mark.parametrize("outcome", ["send", "draft", "late", "slow_ack"])
def test_manual_stream_close_waits_for_ack_and_only_recovers_late_text_as_a_draft(transport, outcome):
    async def scenario():
        async with hud(transport, auto=outcome != "draft") as test:
            page = test.page
            peer = await _manual_close(test)
            if outcome == "late":
                await asyncio.sleep(2.65)
            words = "Open the report"
            await test.speech.finish(words)
            await page.wait_for_function("rig.finals === 1")
            if outcome == "slow_ack":
                await asyncio.sleep(2.65)
            assert await page.evaluate("rig.sent.length === 0 && rig.actions.length === 0")
            assert not await test.draft.input_value()
            await peer.send_json({"type": "flushed"})
            await page.wait_for_function("rig.audio.readyState === WebSocket.CLOSED && !document.querySelector('.mic-btn.busy')")
            if outcome == "send":
                await page.wait_for_function("rig.actions.length === 1")
                assert await page.evaluate("rig.sent") == ["task"]
                assert test.model.tasks == [words]
                assert test.engine.session.source == "voice"
            else:
                assert await test.draft.input_value() == words
                assert not await page.evaluate("rig.sent.length || rig.actions.length")
                assert not test.model.tasks
                if outcome == "draft":
                    assert await page.get_by_role("alert").count() == 0
                else:
                    assert "draft" in (await page.get_by_role("alert").inner_text()).lower()
    asyncio.run(scenario())


@pytest.mark.parametrize("outcome", [
    "timeout", "closed", "split", "duplicate", "empty", "no_origin", "malformed", "error",
    "stop", "voice_stop", "cancel", "edit", "keep", "changed", "changed_after_final", "silence",
])
def test_manual_stream_close_cannot_dispatch_unfinished_or_superseded_speech(outcome):
    async def scenario():
        async with hud(auto=True) as test:
            page = test.page
            if outcome == "keep":
                await test.draft.fill("Keep this draft")
            peer = await _manual_close(test)

            async def switch_task():
                await test.engine.run_task("Inspect the visible window")
                await page.wait_for_function("rig.events.includes('task') && rig.actions.length")

            if outcome == "changed":
                await switch_task()
            words = "Open the report"
            if outcome != "silence":
                if outcome != "no_origin":
                    await peer.send_json({"type": "vad", "speaking": True})
                    await peer.send_json({"type": "vad", "speaking": False})
                if outcome != "empty":
                    value = {"malformed": {"bad": words}, "voice_stop": "stop"}.get(outcome, words)
                    await peer.send_json({"type": "final", "text": value})
                    await page.wait_for_function("rig.finals === 1")

            if outcome == "closed":
                await peer.close()
            elif outcome == "error":
                await peer.send_json({"type": "error", "code": "recognizer"})
            elif outcome == "stop":
                await page.evaluate("rig.stop()")
            elif outcome == "cancel":
                await page.evaluate("rig.toggle()")
            elif outcome == "edit":
                await test.draft.fill("New instruction")
            elif outcome not in {"timeout", "voice_stop"}:
                if outcome == "split":
                    await test.speech.finish("Open another report")
                elif outcome == "duplicate":
                    await peer.send_json({"type": "final", "text": words})
                elif outcome == "changed_after_final":
                    await switch_task()
                await peer.send_json({"type": "flushed"})

            timeout = 9000 if outcome == "timeout" else 3000
            await page.wait_for_function(
                "rig.audio.readyState === WebSocket.CLOSED && !document.querySelector('.mic-btn.busy')",
                timeout=timeout,
            )
            expected = {"keep": "Keep this draft", "edit": "New instruction"}.get(outcome, "")
            assert await test.draft.input_value() == expected
            assert await page.evaluate("rig.sent") == []
            if outcome in {"changed", "changed_after_final"}:
                assert test.model.tasks == ["Inspect the visible window"]
                assert await page.evaluate("rig.actions.length") == 1
            else:
                assert not test.model.tasks and not await page.evaluate("rig.actions.length")
            if outcome in {"stop", "voice_stop", "cancel", "edit", "silence", "changed_after_final"}:
                assert await page.get_by_role("alert").count() == 0
            elif outcome == "keep":
                assert "Draft kept" in await page.get_by_role("alert").inner_text()
            else:
                assert "incomplete" in (await page.get_by_role("alert").inner_text()).lower()
    asyncio.run(scenario())


@pytest.mark.parametrize("drift", [False, True])
def test_manual_stream_close_waiting_user_binding(drift):
    async def scenario():
        async with hud(auto=True) as test:
            page = test.page
            await page.evaluate("""() => {
                const control = rig.sockets.filter(s => s !== rig.audio).at(-1);
                rig.outbound = [];
                const origSend = control.send.bind(control);
                control.send = data => {
                    try { rig.outbound.push(JSON.parse(data)); } catch {}
                    return origSend(data);
                };
                control.dispatchEvent(new MessageEvent("message", {
                    data: JSON.stringify({type: "event", event: {
                        type: "state",
                        data: {state: "waiting_user", active: true, session_id: "q1", revision: 2},
                    }}),
                }));
            }""")
            peer = await _manual_close(test)
            await test.speech.finish("Use the second row")
            await page.wait_for_function("rig.finals === 1")
            if drift:
                await page.evaluate("""() => {
                    const control = rig.sockets.filter(s => s !== rig.audio).at(-1);
                    control.dispatchEvent(new MessageEvent("message", {
                        data: JSON.stringify({type: "event", event: {
                            type: "state",
                            data: {state: "waiting_user", active: true, session_id: "q1", revision: 3},
                        }}),
                    }));
                }""")
            await peer.send_json({"type": "flushed"})
            await page.wait_for_function(
                "rig.audio.readyState === WebSocket.CLOSED && !document.querySelector('.mic-btn.busy')"
            )
            messages = await page.evaluate("rig.outbound.filter(m => m.type === 'message')")
            if drift:
                assert messages == []
            else:
                assert len(messages) == 1
                assert messages[0]["text"] == "Use the second row"
                assert messages[0]["source"] == "voice"
                assert messages[0]["reply_to"] == "q1"
                assert messages[0]["reply_revision"] == 2
            assert await test.draft.input_value() == ""
            assert await page.get_by_role("alert").count() == 0
    asyncio.run(scenario())


def test_manual_stream_close_cancel_and_reopen_ignores_stale_callback():
    async def scenario():
        async with hud(auto=True) as test:
            page = test.page
            await _manual_close(test)
            await page.evaluate("rig.oldAudio = rig.audio; rig.toggle()")
            await page.wait_for_function(
                "rig.oldAudio.readyState === WebSocket.CLOSED && !document.querySelector('.mic-btn.busy')"
            )
            await page.evaluate("rig.toggle()")
            await page.wait_for_function(
                "rig.audio && rig.audio !== rig.oldAudio && document.querySelector('.mic-btn.recording')"
            )
            await page.evaluate("""() => {
                rig.oldAudio.dispatchEvent(new MessageEvent("message", {
                    data: JSON.stringify({type: "final", text: "Stale command"}),
                }));
                rig.oldAudio.dispatchEvent(new MessageEvent("message", {
                    data: JSON.stringify({type: "flushed"}),
                }));
            }""")
            await page.evaluate("() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))")
            assert await page.evaluate("rig.audio.readyState === WebSocket.OPEN && rig.sent.length === 0")
            assert await test.draft.input_value() == ""
            assert not test.model.tasks
            assert await page.get_by_role("alert").count() == 0
    asyncio.run(scenario())


@pytest.mark.parametrize("ended", [False, True])
def test_delayed_partial_stop_cannot_affect_newer_task(ended):
    async def scenario():
        async with hud(auto=True) as test:
            page = test.page
            await start_speech(test)
            await asyncio.wait_for(test.speech.media.wait(), 3)
            peer = test.speech.peer
            await page.evaluate("""() => {
                rig.partials = 0;
                rig.audio.addEventListener("message", e => {
                    if (JSON.parse(e.data).type === "partial") rig.partials++;
                });
            }""")
            test.engine.settings.policy = "strict"
            task_a = asyncio.create_task(test.engine.run_task('Type "first"'))
            await test.decline.wait_for()
            await peer.send_json({"type": "vad", "speaking": True})
            if ended:
                await peer.send_json({"type": "vad", "speaking": False})
            res_a = await asyncio.wait_for(task_a, 4)
            assert res_a["status"] == "stopped" and res_a["stop_reason"] == "speech_onset"
            await page.wait_for_function("rig.events.filter(e => e === 'stop_requested').length === 1")
            test.engine.settings.policy = "auto"
            test.model.hold = True
            test.model.inference.clear()
            task_b = asyncio.create_task(test.engine.run_task('Type "second"'))
            try:
                await asyncio.wait_for(test.model.inference.wait(), 4)
                await page.wait_for_function("rig.events.filter(e => e === 'task').length === 2")
                await peer.send_json({"type": "partial", "text": "stop"})
                await page.wait_for_function("rig.partials === 1")
                await page.evaluate("() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))")
                assert test.engine.active and not task_b.done()
                assert await page.evaluate("rig.events.filter(e => e === 'stop_requested').length === 1")
                assert await page.evaluate("rig.audio.readyState === WebSocket.OPEN")
            finally:
                if not task_b.done():
                    await test.engine.stop()
                    await task_b
    asyncio.run(scenario())


def test_orphan_partial_stop_after_consumed_endpoint_cannot_stop_newer_task():
    async def scenario():
        async with hud(auto=True) as test:
            page = test.page
            await start_speech(test)
            await asyncio.wait_for(test.speech.media.wait(), 3)
            peer = test.speech.peer
            await page.evaluate("""() => {
                rig.partials = 0;
                rig.finals = 0;
                rig.audio.addEventListener("message", e => {
                    const kind = JSON.parse(e.data).type;
                    if (kind === "partial") rig.partials++;
                    if (kind === "final") rig.finals++;
                });
            }""")
            test.model.hold = True
            test.model.inference.clear()
            task_a = asyncio.create_task(test.engine.run_task('Type "first"'))
            await asyncio.wait_for(test.model.inference.wait(), 4)
            await page.wait_for_function("rig.events.filter(e => e === 'task').length === 1")
            await test.speech.finish("first note")
            await page.wait_for_function("rig.finals === 1")
            res_a = await asyncio.wait_for(task_a, 4)
            assert res_a["status"] == "stopped" and res_a["stop_reason"] == "speech_onset"
            await page.wait_for_function("rig.events.filter(e => e === 'stop_requested').length === 1")
            await test.draft.wait_for(state="visible")
            await page.wait_for_function("document.querySelector('.pill-input').value === 'first note'")
            await test.draft.fill("")
            test.model.inference.clear()
            task_b = asyncio.create_task(test.engine.run_task('Type "second"'))
            try:
                await asyncio.wait_for(test.model.inference.wait(), 4)
                await page.wait_for_function("rig.events.filter(e => e === 'task').length === 2")
                await peer.send_json({"type": "partial", "text": "stop"})
                await page.wait_for_function("rig.partials === 1")
                await page.evaluate("() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))")
                assert test.engine.active and not task_b.done()
                assert await page.evaluate("rig.events.filter(e => e === 'stop_requested').length === 1")
                assert await page.evaluate("rig.audio.readyState === WebSocket.OPEN")
            finally:
                if not task_b.done():
                    await test.engine.stop()
                    await task_b
    asyncio.run(scenario())


@pytest.mark.parametrize("delivery", [True, False])
def test_valid_partial_stop_on_same_task_keeps_stream_open(delivery):
    async def scenario():
        async with hud(auto=True) as test:
            page = test.page
            await start_speech(test)
            await asyncio.wait_for(test.speech.media.wait(), 3)
            peer = test.speech.peer
            await page.evaluate("""() => {
                rig.partials = 0;
                rig.audio.addEventListener("message", e => {
                    if (JSON.parse(e.data).type === "partial") rig.partials++;
                });
            }""")
            test.model.hold = True
            test.model.inference.clear()
            task = asyncio.create_task(test.engine.run_task('Type "first"'))
            try:
                await asyncio.wait_for(test.model.inference.wait(), 4)
                await page.wait_for_function("rig.events.filter(e => e === 'task').length === 1")
                # Start an utterance on the same task with a real matching origin;
                # use partial "stop" on the active task after speech_onset cannot double-stop.
                # To avoid VAD interrupting first, drive the active-task state via a matching origin.
                await page.evaluate("""() => {
                    const control = rig.sockets.filter(s => s !== rig.audio).at(-1);
                    const origSend = control.send.bind(control);
                    rig.outbound = [];
                    control.send = data => {
                        try {
                            const msg = JSON.parse(data);
                            rig.outbound.push(msg);
                            if (msg.type === "speech_interrupt") return;
                        } catch {}
                        return origSend(data);
                    };
                }""")
                await peer.send_json({"type": "vad", "speaking": True})
                await page.wait_for_function("rig.outbound.some(m => m.type === 'speech_interrupt')")
                interrupt = await page.evaluate("rig.outbound.find(m => m.type === 'speech_interrupt')")
                assert interrupt["session_id"] == test.engine.session.id
                assert interrupt["reply_revision"] == test.engine.session.revision == 0
                if not delivery:
                    # Keep the recognizer open while the control socket cannot queue a stop.
                    await page.evaluate("""() => {
                        rig.control = rig.sockets.filter(s => s !== rig.audio).at(-1);
                        Object.defineProperty(rig.control, "readyState", {value: WebSocket.CLOSING, configurable: true});
                    }""")
                await peer.send_json({"type": "partial", "text": "stop"})
                await page.wait_for_function("rig.partials === 1")
                if delivery:
                    res = await asyncio.wait_for(task, 4)
                    assert res["status"] == "stopped" and res["stop_reason"] == "voice_stop"
                else:
                    await page.get_by_text("Voice stop was not delivered. Press Stop", exact=False).wait_for(timeout=3000)
                    assert not task.done() and not await page.get_by_text("Stopped by voice", exact=False).count()
                    await page.evaluate("delete rig.control.readyState")
                assert await page.evaluate("rig.audio.readyState === WebSocket.OPEN")
                assert await page.locator(".mic-btn.recording").count() == 1
            finally:
                if not task.done():
                    await test.engine.stop()
                    await task
    asyncio.run(scenario())


@pytest.mark.parametrize("kind", ["partial", "final"])
@pytest.mark.parametrize("existing", [False, True])
def test_orphan_stop_during_manual_close_cannot_stop_active_task(kind, existing):
    async def scenario():
        async with hud(auto=True) as test:
            page = test.page
            task = None
            try:
                if existing:
                    await start_speech(test)
                    await asyncio.wait_for(test.speech.media.wait(), 3)
                    test.model.hold = True
                    test.model.inference.clear()
                    task = asyncio.create_task(test.engine.run_task('Type "active"'))
                    await asyncio.wait_for(test.model.inference.wait(), 4)
                    await page.wait_for_function("rig.events.filter(e => e === 'task').length === 1")
                    await page.evaluate("""() => {
                        rig.finals = 0;
                        rig.partials = 0;
                        rig.audio.addEventListener("message", e => {
                            const k = JSON.parse(e.data).type;
                            if (k === "final") rig.finals++;
                            if (k === "partial") rig.partials++;
                        });
                        rig.toggle();
                    }""")
                    await asyncio.wait_for(test.speech.flush_requested.wait(), 3)
                    await page.wait_for_function("rig.stopped === 1 && document.querySelector('.mic-btn.busy:not(.recording)')")
                    peer = test.speech.peer
                else:
                    peer = await _manual_close(test)
                    await page.evaluate("""() => {
                        rig.partials = 0;
                        rig.audio.addEventListener("message", e => {
                            if (JSON.parse(e.data).type === "partial") rig.partials++;
                        });
                    }""")
                    test.model.hold = True
                    test.model.inference.clear()
                    task = asyncio.create_task(test.engine.run_task('Type "active"'))
                    await asyncio.wait_for(test.model.inference.wait(), 4)
                    await page.wait_for_function("rig.events.filter(e => e === 'task').length === 1")
                await peer.send_json({"type": kind, "text": "stop"})
                if kind == "partial":
                    await page.wait_for_function("rig.partials === 1")
                    await peer.send_json({"type": "flushed"})
                else:
                    await page.wait_for_function("rig.finals === 1")
                await page.wait_for_function(
                    "rig.audio.readyState === WebSocket.CLOSED && !document.querySelector('.mic-btn.busy')"
                )
                assert test.engine.active and not task.done()
                assert not await page.evaluate("rig.events.includes('stop_requested')")
            finally:
                if task and not task.done():
                    await test.engine.stop()
                    await task
    asyncio.run(scenario())


def test_hud_recording_toggle_confirms_daemon_state_before_showing_success(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENSKYDIVE_HOME", str(tmp_path))

    async def scenario():
        async with hud() as test:
            test.engine.settings.policy = "strict"
            await test.page.evaluate("rig.toggleRecording()")
            await test.page.get_by_text("Recording starts with the next task").wait_for()
            assert not test.engine.recording_active and test.engine.settings.record_trajectory
            assert not (tmp_path / "recordings").exists()
            task = asyncio.create_task(test.engine.run_task('Type "rain"', source="voice"))
            await test.decline.wait_for()
            await test.page.locator(".orb-record-dot").wait_for()
            assert test.engine.recording_active
            await test.page.evaluate("rig.toggleRecording()")
            await test.page.locator(".orb-record-dot").wait_for(state="detached")
            assert not test.engine.recording_active and not test.engine.settings.record_trajectory
            await test.decline.click()
            result = await asyncio.wait_for(task, 3)
            assert result["status"] == "stopped"
            await test.page.get_by_text("You denied this step. The task has stopped.", exact=True).first.wait_for()
            assert not list((tmp_path / "recordings").glob("*/trajectory.jsonl"))
            assert not test.desktop.notes_text

    asyncio.run(scenario())


@pytest.mark.parametrize("transport", ["direct", "gateway"])
def test_hud_refusal_ends_at_the_rejected_step(transport):
    async def scenario():
        async with hud(transport) as test:
            test.engine.settings.policy = "strict"
            task = asyncio.create_task(test.engine.run_task('Type "draft"'))
            await test.decline.click()
            result = await asyncio.wait_for(task, 4)
            assert result["status"] == "stopped" and len(test.model.tasks) == 1
            assert not test.desktop.notes_text
            await test.page.get_by_text("You denied this step. The task has stopped.", exact=True).first.wait_for()
            assert not await test.decline.count()

    asyncio.run(scenario())


@pytest.mark.parametrize("transport", ["direct", "gateway"])
def test_failed_clip_with_actionable_body_cannot_submit_or_fill_a_draft(transport):
    async def scenario():
        async with hud(mode="whisper", transport=transport, auto=True) as test:
            await start_speech(test)
            test.speech.transcript = "在记事本输入不应执行"
            test.speech.http_status = 307
            async with test.page.expect_response(lambda r: "/api/audio/transcribe" in r.url) as reply:
                await test.page.evaluate("rig.feed(0.4, 7); rig.feed(0, 23)")
            response = await reply.value
            assert response.status == 502 and not (await response.json())["text"]
            await test.page.get_by_text("Speech recognition failed", exact=False).first.wait_for()
            assert not await test.draft.input_value() and not await test.review.is_visible()
            assert not await test.page.evaluate("rig.sent.includes('task') || rig.actions.length")
            assert not test.model.tasks and not test.engine.active and not test.desktop.notes_text

    asyncio.run(scenario())


@pytest.mark.parametrize("words", [
    "取消勾选提醒", "Click Cancel", "Select stop.txt without opening it.",
    "不对，点击保存", "输入“我来操作”", "Select 不对.txt without opening it.",
    "pause video", "暂停视频",
])
def test_control_names_are_preserved_in_the_unsent_hud_draft(words):
    async def scenario():
        async with hud(auto=False) as test:
            await start_speech(test)
            await asyncio.wait_for(test.speech.media.wait(), 3)
            await test.speech.finish(words)
            await test.page.wait_for_function("t => document.querySelector('.pill-input').value === t", arg=words)
            assert await test.page.evaluate("rig.stopped === 0 && !rig.sent.length")
            assert not test.model.tasks and not test.engine.active

    asyncio.run(scenario())


@pytest.mark.parametrize("transport", ["direct", "gateway"])
@pytest.mark.parametrize("mode", ["stream", "whisper"])
@pytest.mark.parametrize("stream_words,file_words", [
    ("I'll take over.", "我来接管。"),
    (" 不对﹐", "我来操作。"),
    ("不對", "我來操作。"),
])
def test_final_withdrawal_stops_the_current_question_before_sending_an_answer(transport, mode, stream_words, file_words):
    async def scenario():
        async with hud(transport, mode=mode) as test:
            await start_speech(test)
            test.model.gesture = {"type": "ask", "text": "Which window?"}
            original = asyncio.create_task(test.engine.run_task("Choose one window"))
            await test.page.wait_for_function("rig.events.includes('ask')")
            if mode == "stream":
                await asyncio.wait_for(test.speech.media.wait(), 3)
                await test.speech.finish(stream_words)
            else:
                test.speech.transcript = file_words
                await test.page.evaluate("rig.feed(0.4, 8); rig.feed(0, 24)")
            result = await asyncio.wait_for(original, 5)
            assert result["status"] == "stopped" and result["stop_reason"] == "voice_stop"
            await test.page.wait_for_function("rig.events.includes('stop_requested')")
            assert await test.page.evaluate("rig.stopped === 0")
            assert await test.page.locator(".mic-btn.recording").count() == 1
            if mode == "stream":
                assert await test.page.evaluate("rig.audio.readyState === WebSocket.OPEN")
            assert test.speech.bytes and len(test.model.tasks) == 1
            assert not await test.draft.input_value()
            assert await test.page.evaluate("[rig.sent, rig.actions]") == [[], []]

    asyncio.run(scenario())


@pytest.mark.parametrize("transport", ["direct", "gateway"])
@pytest.mark.parametrize("control", ["stop", "stale_stop", "resumed_onset"])
def test_voice_stop_after_answer_and_mouse_takeover(monkeypatch, transport, control):
    from openskydive.agent import AgentEngine

    async def ask_then_pause(engine, session):
        if not await engine._ask_user(session, "Which window?"):
            return "stopped"
        await engine._wait_for_mouse_idle(session, (5, 5))
        await engine._cancel.wait()
        return "stopped"

    async def scenario():
        monkeypatch.setattr(AgentEngine, "_run_turns", ask_then_pause)
        async with hud(transport) as test:
            page = test.page
            await start_speech(test)
            await asyncio.wait_for(test.speech.media.wait(), 3)
            # Hold the outgoing stop so we can check the HUD before the daemon responds.
            await page.evaluate("""() => {
                const socket = rig.sockets.filter(s => s !== rig.audio).at(-1);
                socket.addEventListener("message", e => {
                    const event = JSON.parse(e.data).event;
                    if (event?.type === "state" && event.data.state === "paused") rig.paused = event.data;
                    if (event?.type === "state" && event.data.reason === "user_resumed") rig.resumed = event.data;
                });
                const send = socket.send.bind(socket);
                socket.send = data => {
                    const msg = JSON.parse(data);
                    if (msg.type === "speech_interrupt") rig.interrupt = msg;
                    if (msg.type === "stop" && msg.reason === "voice_stop") {
                        rig.stop = msg;
                        rig.deliver = stale => send(stale ? JSON.stringify({...msg, reply_revision: 0}) : data);
                    } else send(data);
                };
            }""")
            original = asyncio.create_task(test.engine.run_task("Choose one window"))
            try:
                await page.wait_for_function("rig.events.includes('ask')")
                await test.draft.fill("Notes")
                await test.draft.press("Enter")
                await page.wait_for_function("rig.paused", timeout=4000)
                assert await page.evaluate("rig.paused.reason") == "mouse_takeover"
                if control == "resumed_onset":
                    assert await test.engine.resume()
                    await page.wait_for_function("rig.resumed", timeout=4000)
                    await test.speech.peer.send_json({"type": "vad", "speaking": True})
                    result = await asyncio.wait_for(original, 4)
                    assert result["status"] == "stopped" and result["stop_reason"] == "speech_onset"
                    assert await page.evaluate("[rig.paused.revision, rig.resumed.revision, rig.interrupt.reply_revision]") == [1, 1, 1]
                    assert await page.evaluate("rig.interrupt.session_id === rig.paused.session_id")
                    assert await page.evaluate("[rig.sent, rig.actions]") == [["message", "speech_interrupt"], []]
                    return
                await test.speech.finish("stop")
                await page.wait_for_function("rig.stop?.type === 'stop'", timeout=4000)
                assert await page.evaluate("[rig.paused.revision, rig.stop.reply_revision]") == [1, 1]
                assert await page.evaluate("rig.stop.session_id === rig.paused.session_id && rig.stop.keep_listening")
                await page.evaluate("() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))")
                assert not await page.get_by_text("Stopped by voice", exact=False).count()
                await page.evaluate("stale => rig.deliver(stale)", control == "stale_stop")
                if control == "stale_stop":
                    await page.get_by_text("The task changed. Press Stop to stop it manually.", exact=False).first.wait_for(timeout=3000)
                    assert not await page.get_by_text("Stopped by voice", exact=False).count()
                    assert test.engine.state == "paused" and not original.done()
                else:
                    result = await asyncio.wait_for(original, 4)
                    assert result["status"] == "stopped" and result["stop_reason"] == "voice_stop"
                    await page.get_by_text("Stopped by voice", exact=False).first.wait_for(timeout=3000)
                assert await page.evaluate("[rig.sent, rig.actions, rig.stopped]") == [["message"], [], 0]
            finally:
                if not original.done():
                    await test.engine.stop()
                    await original

    asyncio.run(scenario())


@pytest.mark.parametrize("words", ["cancel", "不对﹐", "我來操作。"])
def test_old_transcript_partial_and_final_cannot_stop_the_next_question(monkeypatch, words):
    from openskydive.agent import AgentEngine

    async def ask_twice(engine, session):
        if not await engine._ask_user(session, "Which window?"):
            return "stopped"
        return "done" if await engine._ask_user(session, "Which field?") else "stopped"

    async def scenario():
        monkeypatch.setattr(AgentEngine, "_run_turns", ask_twice)
        async with hud("gateway") as test:
            await start_speech(test)
            await asyncio.wait_for(test.speech.media.wait(), 3)
            original = asyncio.create_task(test.engine.run_task("Choose an item"))
            await test.page.wait_for_function("rig.events.includes('ask')")
            await test.page.evaluate("""() => {
                rig.incoming = [];
                rig.audio.addEventListener("message", e => rig.incoming.push(JSON.parse(e.data).type));
            }""")
            peer = test.speech.peer
            await peer.send_json({"type": "vad", "speaking": True})
            await test.page.wait_for_function("rig.incoming.includes('vad')")
            assert await test.engine.send_message("Notes")
            await test.page.wait_for_function("rig.events.filter(k => k === 'ask').length === 2")
            await peer.send_json({"type": "partial", "text": words})
            await peer.send_json({"type": "vad", "speaking": False})
            await peer.send_json({"type": "final", "text": words})
            await test.page.wait_for_function("rig.incoming.includes('final')")
            assert await test.page.evaluate("rig.stopped === 0 && !rig.sent.length")
            assert test.engine.state == "waiting_user" and test.engine.session.revision == 1
            await test.speech.finish("ID")
            assert (await asyncio.wait_for(original, 4))["status"] == "done"
            assert await test.page.evaluate("rig.sent") == ["message"]

    asyncio.run(scenario())


@pytest.mark.parametrize("mode", ["stream", "whisper"])
def test_hud_onset_cancels_review_and_keeps_the_next_final_as_a_draft(mode):
    async def scenario():
        async with hud(mode=mode, policy="strict") as test:
            await start_speech(test)
            original = asyncio.create_task(test.engine.run_task('Type "rain"', source="voice"))
            await test.decline.wait_for()
            test.speech.transcript = "Please use a different field"
            await test.page.evaluate("rig.feed(0.4, 2)")
            assert not original.done() and not await test.page.evaluate("rig.sent.length")
            await test.page.evaluate("rig.feed(0.4, 1)")
            result = await asyncio.wait_for(original, 3)
            assert result["status"] == "stopped" and result["stop_reason"] == "speech_onset"
            await test.decline.wait_for(state="hidden")
            if mode == "stream":
                await test.speech.finish(test.speech.transcript)
                await test.speech.peer.send_json({"type": "final", "text": "duplicate stale command"})
            else:
                await test.page.evaluate("rig.feed(0.4, 4); rig.feed(0, 23)")
            await test.page.wait_for_function("t => document.querySelector('.pill-input').value === t",
                                              arg=test.speech.transcript)
            assert test.speech.bytes and len(test.model.tasks) == 1 and not test.desktop.notes_text
            assert await test.page.evaluate("rig.sent") == ["speech_interrupt"]
            assert await test.page.evaluate("rig.interrupts.length") == 1
            assert not test.engine.active

    asyncio.run(scenario())


@pytest.mark.parametrize("mode", ["stream", "whisper"])
@pytest.mark.parametrize("transport", ["direct", "gateway"])
def test_hud_interruption_retires_late_model_output_and_rearms(mode, transport):
    # CPU contention on CI may delay a callback. Enforce outcomes and ordering
    # here. Report timing percentiles on a separate pinned local run.
    group = asyncio.run(measure(mode, transport, "inference", 2))
    assert group["summary"]["interrupts"] == group["summary"]["late_proposals"] == 2
    assert len(group["trials"]) == 2
    for row in group["trials"]:
        assert row["callback_to_ack_ms"] >= row["send_to_ack_ms"] >= 0


@pytest.mark.parametrize("mode", ["stream", "whisper"])
@pytest.mark.parametrize("transport", ["direct", "gateway"])
@pytest.mark.parametrize("phase", ["typing", "hold"])
def test_hud_interrupts_dispatched_input_in_a_real_page(mode, transport, phase):
    group = asyncio.run(measure(mode, transport, phase, 2))
    assert group["summary"]["interrupts"] == 2 and not group["summary"]["late_proposals"]
    for row in group["trials"]:
        assert row["callback_to_ack_ms"] >= row["send_to_ack_ms"] >= 0
        assert not row["extra_input"] and not row["missed_stop"]
        assert row["page_events"] == (["input:A"] if phase == "typing" else
                                      ["down:Control", "down:a", "up:a", "up:Control"])


def test_hud_denied_microphone_preserves_keyboard_input():
    async def scenario():
        async with hud() as test:
            await test.draft.fill('Type "Test keyboard"')
            await test.page.evaluate("rig.deny = true; rig.toggle()")
            await test.page.get_by_text("Couldn't start the microphone", exact=False).first.wait_for()
            assert await test.draft.input_value() == 'Type "Test keyboard"'
            assert not test.speech.bytes and not test.model.tasks
            await test.draft.press("Enter")
            await test.page.wait_for_function("rig.events.includes('session_end')")
            assert test.desktop.notes_text == "Test keyboard" and not test.desktop.messages
            assert await test.page.evaluate("rig.sent") == ["task"]

    asyncio.run(scenario())


@pytest.mark.parametrize("reason", ["connection", "recognizer"])
def test_hud_closes_capture_on_transcription_failure_or_route_change(reason):
    async def scenario():
        async with hud() as test:
            await start_speech(test)
            await asyncio.wait_for(test.speech.media.wait(), 3)
            await test.speech.peer.send_json({"type": "partial", "text": "unfinished input"})
            if reason == "connection":
                assert await test.page.evaluate("""async () => (await fetch('/api/settings', {
                    method: 'PUT', headers: {'Content-Type': 'application/json'},
                    body: JSON.stringify({voice_input: 'off'})
                })).ok""")
            else:
                await test.speech.peer.send_json({"type": "error", "code": "ambiguous_form", "error": "unclear"})
                await test.page.get_by_text("The form instruction contradicted itself", exact=False).first.wait_for()
            await test.page.wait_for_function("rig.stopped > 0 && !document.querySelector('.mic-btn.recording')")
            assert await test.page.evaluate("rig.mediaRequests") == 1
            assert not await test.page.evaluate("rig.sent.length")
            assert not test.engine.active and not test.model.tasks and not test.desktop.notes_text
            if reason == "connection":
                await test.page.reload()
                await test.page.locator(".mic-btn[title='Input is set to keyboard only']").wait_for()
                assert not await test.page.evaluate("rig.mediaRequests")

    asyncio.run(scenario())


@pytest.mark.parametrize("case", ["stop", "language", "silence", "none", "split", "empty", "noise", "redirect", "busy"])
def test_whole_file_hud_preflight_checks_uploaded_signal_and_sends_no_task(tmp_path, monkeypatch, case):
    import hashlib
    import io
    import wave
    from array import array

    from aiohttp import web
    from aiohttp.test_utils import TestServer

    from benchmarks.windows_apps import CASES, __main__ as cli

    async def scenario():
        task = CASES[1]
        phrase = array("h", [-32768, -124, 0, 1700, 32767] * 3241).tobytes()
        silence = bytes(33000)
        # A nonzero transient is a valid WAV but cannot start a full utterance.
        pcm = {"silence": phrase + silence, "none": phrase[:100] + silence,
               "split": phrase + silence + phrase}.get(case, phrase)
        with wave.open(str(tmp_path / (task.id + ".wav")), "wb") as file:
            file.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
            file.writeframes(pcm)
        received = []

        async def transcribe(request):
            assert request.headers["Authorization"] == "Bearer draft-test-only"
            data = await request.post()
            assert set(data) == ({"model", "file", "language"} if case == "language" else {"model", "file"})
            assert data["model"] == "whisper-1" and data.get("language") == ("zh" if case == "language" else None)
            with data["file"].file as upload, wave.open(io.BytesIO(upload.read()), "rb") as audio:
                received.append(audio.readframes(audio.getnframes()))
            if case == "redirect":
                return web.Response(status=307, headers={"Location": "/different"})
            if case == "busy":
                return web.json_response({"error": "private service detail"}, status=429)
            return web.json_response({"text": {"noise": "好", "empty": ""}.get(case, task.prompt)})

        app = web.Application()
        app.router.add_post("/gateway/v1/audio/transcriptions", transcribe)
        monkeypatch.setenv("OPENSKYDIVE_ASR_TOKEN", "draft-test-only")
        async with TestServer(app) as server:
            args, cases, clips = cli.options([
                "--check-speech", "--hud", "--asr-mode", "whisper", "--case", task.id,
                *(["--asr-language", "zh"] if case == "language" else []),
                "--speech-dir", str(tmp_path), "--asr", str(server.make_url("/gateway/v1")),
            ])
            report, passed = await cli.evaluate(args, cases, clips)
        row, = report["trials"]
        expected = {"none": "upload_count", "split": "upload_count", "empty": "final_count",
                    "noise": "draft", "redirect": "recognizer", "busy": "recognizer"}.get(case)
        assert row["failure"] == expected, row
        assert passed is (expected is None)
        assert report["asr_mode"] == "whisper" and report["mode"] == "check-hud-speech"
        assert report.get("asr_language") == ("zh" if case == "language" else None)
        assert report["summary"]["accepted_drafts"] == int(passed)
        assert len(received) == row["uploads"] == {"none": 0, "split": 2}.get(case, 1)
        if len(received) == 1:
            assert row["signal_matches"] and received[0].startswith(phrase)
            assert not any(received[0][len(phrase):])
            assert row["uploaded_sha256"] == hashlib.sha256(received[0]).hexdigest()
            assert row["uploaded_samples"] == len(received[0]) // 2
            assert row["request_ms"] >= 0
        if case == "silence":
            assert not row["pcm_matches"] and len(received[0]) < len(pcm)
        output = json.dumps(report, ensure_ascii=False)
        assert not any(s in output for s in ("draft-test-only", "private service detail", "127.0.0.1", task.prompt))

    asyncio.run(scenario())


@pytest.mark.parametrize("transport", ["direct", "gateway"])
@pytest.mark.parametrize("end", ["explicit", "silence", "transient"])
def test_whisper_retains_paused_clauses_in_one_unsent_draft(transport, end):
    async def scenario():
        async with hud(mode="whisper", transport=transport, auto=True, policy="strict") as test:
            await start_speech(test)
            text = 'Do not submit the form. Type "North Star."'
            test.speech.transcript = text
            await test.page.evaluate("rig.feed(.4, 9); rig.feed(0, 20)")
            assert not test.speech.media.is_set()
            await test.page.evaluate("n => rig.feed(.4, n)", 1 if end == "transient" else 7)
            await test.page.evaluate("rig.toggle()" if end == "explicit" else "rig.feed(0, 23)")
            await test.page.wait_for_function("t => document.querySelector('.pill-input').value === t", arg=text,
                                              timeout=5000)
            assert test.speech.bytes > 32000
            assert await test.page.evaluate("""performance.getEntriesByType('resource').filter(
                r => new URL(r.name).pathname === '/api/audio/transcribe').length""") == 1
            assert await test.page.evaluate("rig.sent") == []
            assert not test.engine.active and not test.desktop.notes_text and not test.model.tasks
            await test.draft.press("Enter")
            await test.decline.wait_for()
            await test.decline.click()
            await test.page.wait_for_function("rig.events.includes('session_end')")
            assert await test.page.evaluate("rig.sent") == ["task", "confirm"]
            assert len(test.model.tasks) == 1 and not test.desktop.notes_text

    asyncio.run(scenario())


def test_a_new_task_during_a_wav_pause_can_still_be_interrupted_on_resumed_speech():
    async def scenario():
        async with hud(mode="whisper", auto=True, policy="strict") as test:
            await start_speech(test)
            await test.page.evaluate("rig.feed(.4, 7); rig.feed(0, 17)")
            original = asyncio.create_task(test.engine.run_task('Type "rain"', source="voice"))
            await test.decline.wait_for()
            test.speech.transcript = "Use a different field"
            await test.page.evaluate("rig.feed(.4, 2)")
            assert not original.done() and not await test.page.evaluate("rig.sent.length")
            await test.page.evaluate("rig.feed(.4, 1)")
            assert (await asyncio.wait_for(original, 4))["stop_reason"] == "speech_onset"
            await test.page.evaluate("rig.feed(.4, 4); rig.feed(0, 23)")
            await test.page.wait_for_function("t => document.querySelector('.pill-input').value === t",
                                              arg=test.speech.transcript, timeout=5000)
            assert await test.page.evaluate("rig.sent") == ["speech_interrupt"]
            assert not test.desktop.notes_text and len(test.model.tasks) == 1

    asyncio.run(scenario())


@pytest.mark.parametrize("transport", ["direct", "gateway"])
@pytest.mark.parametrize("first", ["success", "failure"])
def test_wav_continuation_during_transcription_is_held_even_on_a_fresh_connection(monkeypatch, transport, first):
    from aiohttp import web
    from benchmarks.hud_replay import Speech

    async def scenario():
        pending, release, second = asyncio.Event(), asyncio.Event(), asyncio.Event()
        continuation = "Press Enter"
        uploads = []

        async def wav(self, request):
            uploads.append(len(await request.read()))
            if len(uploads) == 1:
                pending.set()
                await asyncio.wait_for(release.wait(), 5)
                return web.json_response({"text": "Do not submit the form."}, status=200 if first == "success" else 503)
            second.set()
            return web.json_response({"text": continuation})

        monkeypatch.setattr(Speech, "wav", wav)
        async with hud(mode="whisper", transport=transport, auto=True, policy="strict") as test:
            await start_speech(test)
            await test.page.evaluate("rig.feed(.4, 8); rig.feed(0, 26)")
            await asyncio.wait_for(pending.wait(), 3)
            await test.page.evaluate("rig.feed(.4, 8); rig.feed(0, 26)")
            assert len(uploads) == 1
            release.set()
            await asyncio.wait_for(second.wait(), 3)
            await test.page.wait_for_function("!document.querySelector('.mic-btn.busy')")
            assert await test.page.evaluate("rig.sent") == []
            assert await test.draft.input_value() == continuation
            assert len(uploads) == 2 and not test.model.tasks and not test.desktop.notes_text
            assert not test.engine.active

    asyncio.run(scenario())


@pytest.mark.parametrize("fault", ["", "duplicate", "absent", "noise", "ambiguous", "other"])
def test_pcm_to_unsent_draft_through_built_hud_and_real_asr_proxy(monkeypatch, fault):
    from array import array

    from aiohttp import web
    from aiohttp.test_utils import TestServer

    from benchmarks.windows_apps import CASES, __main__ as cli

    async def scenario():
        case = CASES[1]
        # Deliberately span callback boundaries, both signs and both extrema.
        pcm = array("h", [-32768, -1312, 0, 3267, 32767] * 3261).tobytes()
        received = bytearray()
        final = "好" if fault == "noise" else "In the current Notepad document, type private transcript"

        async def stream(request):
            assert request.headers.get("Authorization") == "Bearer test-session-only"
            socket = web.WebSocketResponse()
            await socket.prepare(request)
            await socket.send_json({"type": "ready", "sample_rate": 16000})
            async for msg in socket:
                if msg.type == web.WSMsgType.BINARY:
                    if not received:
                        await socket.send_json({"type": "vad", "speaking": True})
                    received.extend(msg.data)
                elif msg.type == web.WSMsgType.TEXT and json.loads(msg.data)["type"] == "flush":
                    await socket.send_json({"type": "vad", "speaking": False})
                    if fault in {"ambiguous", "other"}:
                        code = "ambiguous_entry" if fault == "ambiguous" else "private error"
                        await socket.send_json({"type": "error", "code": code})
                        continue
                    if fault != "absent":
                        await socket.send_json({"type": "final", "text": final})
                    if fault == "duplicate":
                        await socket.send_json({"type": "final", "text": "private duplicate"})
                    await socket.send_json({"type": "flushed"})
            return socket

        app = web.Application()
        app.router.add_get("/gateway/v1/audio/stream", stream)
        monkeypatch.setenv("OPENSKYDIVE_ASR_TOKEN", "test-session-only")
        async with TestServer(app) as recognizer:
            args, cases, _ = cli.options(["--case", case.id])
            args.hud = args.check_speech = True
            args.asr = str(recognizer.make_url("/"))
            report, passed = await cli.evaluate(args, cases, {case.id: pcm})
        assert report["mode"] == "check-hud-speech" and not passed
        row, = report["trials"]
        assert report["summary"]["pcm_matches"] == 1
        assert report["summary"]["accepted_drafts"] == int(not fault)
        assert report["summary"]["final_offset_ms"]["n"] == int(not fault)
        assert received[:len(pcm)] == pcm and not any(received[len(pcm):])
        assert row["pcm_matches"] and row["replay_ms"] >= 950
        expected = {"duplicate": "final_count", "absent": "final_count", "ambiguous": "ambiguous_entry",
                    "noise": "draft", "other": "recognizer"}.get(fault)
        assert row["failure"] == expected, row
        if not fault:
            assert row["draft_matches"] and row["agreement"] == "different" and row["flushed"]
            assert row["literal_exact"] is False
        output = json.dumps(report, ensure_ascii=False)
        assert not any(s in output for s in ("test-session-only", "private", "localhost", "127.0.0.1", case.prompt))

    asyncio.run(scenario())


def _utf16_len(text: str) -> int:
    return len(text.encode("utf-16-le")) // 2


@pytest.mark.parametrize("transport", ["direct", "gateway"])
def test_hud_abstention_holds_continuations_and_selects_only_the_original_name(transport):
    from openskydive.client.scope import STEP_ABSTENTION

    async def scenario():
        async with hud(transport, policy="strict") as test:
            test.model.gesture = {"type": "ask", "text": STEP_ABSTENTION}
            await start_speech(test)
            await asyncio.wait_for(test.speech.media.wait(), 4)
            request = 'Select "初稿📄.txt" without opening it.'
            target = "初稿📄.txt"
            await test.speech.finish(request)
            await test.page.wait_for_function("rig.events.includes('session_end')")
            assert test.engine.stop_reason == "step_abstained"
            await test.page.get_by_text("Couldn't decide the next step, so it stopped.", exact=False).first.wait_for(timeout=4000)
            edit_button = test.page.get_by_role("button", name=f"Edit what I said · {request}")
            await edit_button.wait_for(timeout=2000)
            ext_button = test.page.get_by_role("button", name="Edit extension · .txt")
            await ext_button.wait_for(timeout=2000)
            assert await test.page.evaluate("rig.sent") == ["task"]
            assert await test.page.evaluate("rig.actions") == []
            assert len(test.model.tasks) == 1 and not test.desktop.notes_text
            # Clicking Edit what I said restores the exact original transcript
            # and selects only the target name in UTF-16 DOM offsets.
            await edit_button.click()
            selection = await test.page.evaluate(
                "() => { const el = document.querySelector('.pill-input'); "
                "return { value: el.value, start: el.selectionStart, end: el.selectionEnd, "
                "selected: el.value.slice(el.selectionStart, el.selectionEnd) }; }"
            )
            utf16_start = _utf16_len(request[:request.index(target)])
            assert selection["value"] == request
            assert selection["selected"] == target
            assert selection["start"] == utf16_start
            assert selection["end"] == utf16_start + _utf16_len(target)
            assert _utf16_len(target) == len(target) + 1  # Emoji is a UTF-16 surrogate pair.
            # A late continuation while listening must stay out of the restored draft and never auto-send.
            await test.speech.finish("delete that file")
            await test.page.get_by_text("Draft kept.", exact=False).first.wait_for(timeout=3000)
            assert await test.page.evaluate("document.querySelector('.pill-input').value") == request
            assert await test.page.evaluate("rig.sent") == ["task"]
            assert await test.page.evaluate("rig.actions") == []
            assert len(test.model.tasks) == 1 and not test.desktop.notes_text

    asyncio.run(scenario())


@pytest.mark.parametrize("transport", ["direct", "gateway"])
@pytest.mark.parametrize("cancel_close", [False, True])
def test_hud_abstention_after_manual_close_keeps_review_across_mic_restarts(transport, cancel_close):
    from openskydive.client.scope import STEP_ABSTENTION

    async def scenario():
        async with hud(transport, policy="strict") as test:
            page = test.page
            test.model.gesture = {"type": "ask", "text": STEP_ABSTENTION}
            request = 'Select "Report.txt" without opening it.'
            peer = await _manual_close(test)
            await test.speech.finish(request)
            await page.wait_for_function("rig.finals === 1")
            await peer.send_json({"type": "flushed"})
            await page.wait_for_function("rig.events.includes('session_end')")
            assert test.engine.stop_reason == "step_abstained"
            edit = page.get_by_role("button", name=f"Edit what I said · {request}")
            await edit.wait_for(timeout=3000)
            await start_speech(test)
            if cancel_close:
                test.speech.flush_requested.clear()
                await page.evaluate("rig.toggle()")
                await asyncio.wait_for(test.speech.flush_requested.wait(), 3)
                await page.evaluate("rig.toggle()")
                await page.wait_for_function("rig.audio.readyState === WebSocket.CLOSED")
                await start_speech(test)
            assert await edit.is_visible() and not await test.draft.input_value()
            await test.speech.finish("Open the notes")
            await page.wait_for_function("rig.sent.length > 1 || document.querySelector('.pill-input').value")
            assert await page.evaluate("[rig.sent, rig.actions]") == [["task"], []]
            assert await test.draft.input_value() == "Open the notes"
            assert test.model.tasks == [request]
            # Deliberately clearing the held transcript releases the next instruction.
            await test.draft.fill("")
            await test.speech.finish("Find the report")
            await page.wait_for_function("rig.events.filter(k => k === 'session_end').length === 2")
            assert await page.evaluate("rig.sent") == ["task", "task"]
            assert test.model.tasks == [request, "Find the report"]

    asyncio.run(scenario())


@pytest.mark.parametrize("transport", ["direct", "gateway"])
@pytest.mark.parametrize("case", ["extension", "pre_click", "post_input"])
def test_hud_abstention_extension_and_guards(transport, case):
    from openskydive.client.scope import STEP_ABSTENTION

    async def scenario():
        async with hud(transport, policy="balanced" if case == "post_input" else "strict") as test:
            if case == "post_input":
                async def stream_raw(ctx):
                    test.model.tasks.append(ctx.task)
                    action = (
                        {"type": "click", "x": 93, "y": 103, "label": "Notes"}
                        if not ctx.history else {"type": "ask", "text": STEP_ABSTENTION}
                    )
                    yield json.dumps({"actions": [action]})

                test.model.stream_raw = stream_raw
            else:
                test.model.gesture = {"type": "ask", "text": STEP_ABSTENTION}
            await start_speech(test)
            await asyncio.wait_for(test.speech.media.wait(), 4)
            request = 'Select "初稿📄.txt" without opening it.'
            target = "初稿📄.txt"
            await test.speech.finish(request)
            await test.page.wait_for_function("rig.events.includes('session_end')")
            edit_button = test.page.get_by_role("button", name=f"Edit what I said · {request}")
            ext_button = test.page.get_by_role("button", name="Edit extension · .txt")
            if case == "post_input":
                assert test.engine.stop_reason == "unverified_result"
                await test.page.get_by_text("The action was tried, but the result couldn't be verified.", exact=False).first.wait_for(timeout=4000)
                assert await edit_button.count() == 0
                assert await ext_button.count() == 0
                assert len(await test.page.evaluate("rig.actions")) == 1
                return
            assert test.engine.stop_reason == "step_abstained"
            await edit_button.wait_for(timeout=2000)
            await ext_button.wait_for(timeout=2000)
            if case == "extension":
                await ext_button.click()
                selection = await test.page.evaluate(
                    "() => { const el = document.querySelector('.pill-input'); "
                    "return { value: el.value, start: el.selectionStart, end: el.selectionEnd, "
                    "selected: el.value.slice(el.selectionStart, el.selectionEnd), "
                    "before: el.value[el.selectionStart - 1] }; }"
                )
                name_end = _utf16_len(request[:request.index(target)]) + _utf16_len(target)
                assert selection["value"] == request
                assert selection["selected"] == "txt"
                assert selection["before"] == "."
                assert selection["start"] == name_end - 3
                assert selection["end"] == name_end
            else:
                # A typed draft hides the edit affordances and is never overwritten.
                await test.draft.fill("my own draft")
                assert await edit_button.count() == 0
                assert await ext_button.count() == 0
                assert await test.draft.input_value() == "my own draft"
                await test.draft.fill("")
                await edit_button.wait_for(timeout=2000)
                # Even before clicking Edit, a late continuation is held as a draft and never auto-sent.
                await test.speech.finish("delete that file")
                await test.page.get_by_text("Transcript kept as a draft.", exact=False).first.wait_for(timeout=3000)
                assert await test.draft.input_value() == "delete that file"
                assert await edit_button.count() == 0
                assert await ext_button.count() == 0
            assert await test.page.evaluate("rig.sent") == ["task"]
            assert await test.page.evaluate("rig.actions") == []
            assert len(test.model.tasks) == 1 and not test.desktop.notes_text

    asyncio.run(scenario())


@pytest.mark.parametrize("transport", ["direct", "gateway"])
@pytest.mark.parametrize("stage", ["review", "inference"])
@pytest.mark.parametrize("endpoint", ["vad", "final"])
def test_stream_endpoint_rearms_local_interruption_before_local_silence(transport, stage, endpoint):
    """A recognizer can conclude a phrase before the local energy gate resets."""
    async def scenario():
        async with hud(transport, policy="strict") as test:
            test.model.hold = stage == "inference"
            await start_speech(test)
            await asyncio.wait_for(test.speech.media.wait(), 3)
            await test.page.evaluate("rig.feed(0.4, 8); rig.feed(0, 10)")  # 427 ms < the local 550 ms
            instruction = 'Type "North Star"' if stage == "review" else "type: earlier proposal"
            if endpoint == "vad":
                await test.speech.finish(instruction)
            else:
                await test.speech.peer.send_json({"type": "final", "text": instruction})
            if stage == "review":
                await test.decline.wait_for(timeout=3500)
            else:
                await asyncio.wait_for(test.model.inference.wait(), 4)
            await test.page.evaluate("rig.feed(0.4, 2)")
            assert test.engine.active and await test.page.evaluate("rig.sent") == ["task"]
            await test.page.evaluate("rig.feed(0.4, 1)")
            try:
                await test.page.wait_for_function("rig.events.includes('session_end')", timeout=2000)
                assert test.engine.stop_reason == "speech_onset"
                await test.speech.finish("new instruction to review")
                await test.page.wait_for_function("document.querySelector('.pill-input').value === 'new instruction to review'",
                                                  timeout=3000)
                assert not test.desktop.notes_text and not await test.page.evaluate("rig.actions.length")
                assert await test.page.evaluate("rig.sent") == ["task", "speech_interrupt"]
                assert test.model.late == int(stage == "inference")
            finally:
                if test.engine.active:
                    await test.page.evaluate("rig.disconnect()")

    asyncio.run(scenario())

@pytest.mark.parametrize("route", ["direct", "gateway"])
def test_real_pipeline_onset_distinguishes_missed_speech_and_negative_controls(route):
    import math
    import struct

    from benchmarks.hud_onset import measure

    # The lowest gain is intentionally below the energy threshold.
    pcm = b"".join(struct.pack("<h", round(6200 * math.sin(i * .2))) for i in range(4800))
    group = asyncio.run(measure(route, {"tone": pcm}))
    speech = group["trials"][:3]
    assert [row["detected"] for row in speech] == [True, True, False]
    assert all(row["detection_block"] == 3 for row in speech[:2])
    assert all(row["callback_to_ack_ms"] >= row["send_to_ack_ms"] >= 0 for row in speech[:2])
    assert all(row["pcm_matches"] and not row["extra_input"] for row in group["trials"])
    summary = group["summary"]
    assert summary["missed"] == 1 and not summary["false_interruptions"]
    assert summary["controls"] == 4 and summary["late_proposals"] == 7

@pytest.mark.parametrize("mode", ["whisper", "stream"])
@pytest.mark.parametrize("route", ["direct", "gateway"])
def test_quiet_interruption_can_stop_but_never_open_an_utterance_or_approve(mode, route):
    async def scenario():
        async with hud(route, mode, policy="strict") as test:
            async def feed(script):
                # Keep synthetic bursts below one second of buffered PCM.
                if mode == "stream":
                    await test.page.wait_for_function("!rig.audio.bufferedAmount", timeout=3000)
                    assert await test.page.evaluate("rig.audio.readyState === WebSocket.OPEN")
                await test.page.evaluate(script)

            test.speech.transcript = "check the next draft"
            await start_speech(test)
            await feed("rig.feed(.002, 1, 160); rig.feed(.003, 1, 240); rig.feed(.0018, 1, 200); rig.feed(0, 12)")
            await feed("rig.feed(0, 12)")
            assert not test.engine.active and not await test.page.evaluate("rig.sent.length")
            pending = asyncio.create_task(
                test.engine.run_task('Type "Blue Bird"', source="voice")
            )
            try:
                await test.decline.wait_for(timeout=4000)
                await feed("rig.feed(.007, 12)")
                await feed("rig.feed(0, 14); rig.feed(.006, 1); rig.feed(.012, 1); rig.feed(.007, 1)")
                assert not pending.done() and not await test.page.evaluate("rig.sent.length")
                await feed("rig.feed(0, 14); rig.feed(.002, 1, 160); rig.feed(.003, 1, 240)")
                assert not pending.done() and not await test.page.evaluate("rig.sent.length")
                await feed("rig.feed(.0018, 1, 200); rig.feed(0, 12)")
                await feed("rig.feed(0, 12)")
                result = await asyncio.wait_for(asyncio.shield(pending), timeout=4)
                assert result["status"] == "stopped" and result["stop_reason"] == "speech_onset"
                assert await test.page.evaluate("rig.sent") == ["speech_interrupt"]
                if mode == "whisper":
                    assert not test.speech.bytes and not test.speech.media.is_set()
                    await test.page.evaluate("rig.feed(.4, 8); rig.feed(0, 24)")
                else:
                    await test.speech.finish(test.speech.transcript)
                await test.page.wait_for_function("text => document.querySelector('.pill-input').value === text",
                                                  arg=test.speech.transcript, timeout=4000)
                assert await test.page.evaluate("rig.sent") == ["speech_interrupt"]
                assert len(test.model.tasks) == 1 and not test.desktop.notes_text
            finally:
                if not pending.done():
                    await test.engine.stop()
                    await pending

    asyncio.run(scenario())


def test_real_desktop_yield_focus_unmount_clears_voice_draft(monkeypatch):
    from openskydive.agent import AgentEngine

    orig_status = AgentEngine.status
    monkeypatch.setattr(AgentEngine, "status", lambda self: {**orig_status(self), "runtime": "real"})

    async def scenario():
        async with hud(mode="stream", policy="strict") as test:
            await start_speech(test)
            # Patch only the shell yieldFocus hook; engine.runtime stays VirtualRuntime.
            await test.page.evaluate("""() => {
                rig.yielded = 0;
                window.skydiveShell.yieldFocus = () => new Promise(resolve => {
                    setTimeout(() => {
                        rig.inputMountedDuringYield = Boolean(document.querySelector('.pill-input'));
                        rig.yielded += 1;
                        resolve(true);
                    }, 60);
                });
            }""")
            original = asyncio.create_task(test.engine.run_task('Type "rain"', source="voice"))
            await test.decline.wait_for()
            await test.page.evaluate("rig.feed(0.4, 3)")
            assert (await asyncio.wait_for(original, 3))["stop_reason"] == "speech_onset"
            await test.speech.finish("Open browser")
            await test.page.wait_for_function("document.querySelector('.pill-input')?.value === 'Open browser'")

            # Press Enter to submit the voice draft while yieldFocus collapses and unmounts <input>.
            await test.draft.press("Enter")
            await test.page.wait_for_function("rig.yielded === 1 && rig.sent.includes('task')")
            assert await test.page.evaluate("rig.inputMountedDuringYield") is False
            await test.page.wait_for_function("rig.events.filter(e => e === 'session_end').length >= 2")

            # A fresh idle spoken command must auto-send instead of getting trapped as a draft.
            await test.page.evaluate("rig.feed(0, 14); rig.feed(0.4, 3)")
            await test.speech.finish("Second command")
            await test.page.wait_for_function("rig.sent.filter(m => m === 'task').length === 2", timeout=4000)
            await test.page.wait_for_function("rig.events.filter(e => e === 'session_end').length >= 3")
            assert len(test.model.tasks) == 3

    asyncio.run(scenario())


def test_voice_cancel_clear_button_and_collapse_reset_voice_draft():
    async def scenario():
        async with hud(mode="stream", policy="strict") as test:
            await start_speech(test)

            async def produce_draft(text):
                await test.page.evaluate("rig.feed(0, 14)")
                task = asyncio.create_task(test.engine.run_task('Type "rain"', source="voice"))
                await test.decline.wait_for()
                await test.page.evaluate("rig.feed(0.4, 3)")
                assert (await asyncio.wait_for(task, 3))["stop_reason"] == "speech_onset"
                await test.decline.wait_for(state="hidden")
                await test.speech.finish(text)
                await test.page.wait_for_function("t => document.querySelector('.pill-input')?.value === t", arg=text)

            # (a) Saying "取消" while idle clears an unsubmitted voice draft so the next command auto-sends.
            await produce_draft("Old draft")
            await test.page.evaluate("rig.feed(0, 14); rig.feed(0.4, 3)")
            await test.speech.finish("取消")
            await test.page.wait_for_function("document.querySelector('.pill-input')?.value === ''")
            await test.page.evaluate("rig.feed(0, 14); rig.feed(0.4, 3)")
            await test.speech.finish("Fresh command")
            await test.page.wait_for_function("rig.sent.filter(m => m === 'task').length === 1", timeout=4000)
            await test.page.wait_for_function("rig.events.filter(e => e === 'session_end').length >= 2")

            # (b) Clicking .clear-input-btn clears a voice draft.
            await produce_draft("Clear me")
            clear_btn = test.page.locator(".clear-input-btn")
            await clear_btn.wait_for()
            await clear_btn.click()
            assert await test.draft.input_value() == ""
            await clear_btn.wait_for(state="detached")
            await test.page.evaluate("rig.feed(0, 14); rig.feed(0.4, 3)")
            await test.speech.finish("After clear")
            await test.page.wait_for_function("rig.sent.filter(m => m === 'task').length === 2", timeout=4000)
            await test.page.wait_for_function("rig.events.filter(e => e === 'session_end').length >= 4")

            # (c) Escape clears an unedited voice draft so the next idle command auto-sends even with mic live.
            await produce_draft("Unedited draft")
            await test.page.keyboard.press("Escape")
            await test.page.locator(".orb-popover").wait_for(state="detached")
            await test.page.evaluate("rig.feed(0, 14); rig.feed(0.4, 3)")
            await test.speech.finish("After unedited escape")
            await test.page.wait_for_function("rig.sent.filter(m => m === 'task').length === 3", timeout=4000)
            await test.page.wait_for_function("rig.events.filter(e => e === 'session_end').length >= 6")

            # Editing a voice draft marks it edited, so Escape preserves it.
            await produce_draft("Edited")
            await test.draft.fill("Edited draft")
            await test.page.keyboard.press("Escape")
            await test.page.locator(".orb-popover").wait_for(state="detached")
            await test.page.evaluate("rig.toggle()")
            await test.page.wait_for_function("!document.querySelector('.orb-btn.listening')")
            await test.page.locator(".orb-btn").click()
            await test.draft.wait_for()
            assert await test.draft.input_value() == "Edited draft"

    asyncio.run(scenario())


def test_balanced_policy_hands_free_voice_bypasses_sticky_drafts_and_protects_manual_edits():
    async def scenario():
        async with hud(mode="stream", auto=True) as test:
            test.model.hold = True
            await start_speech(test)
            original = asyncio.create_task(test.engine.run_task("Hold task"))
            await asyncio.wait_for(test.model.inference.wait(), 4)
            await test.page.wait_for_function("rig.events.includes('observation')")

            # Interrupting a running task under balanced policy auto-sends once stopped and idle.
            await test.page.evaluate("rig.feed(0.4, 3)")
            assert (await asyncio.wait_for(original, 3))["stop_reason"] == "speech_onset"
            await test.page.wait_for_function("rig.events.includes('session_end')")
            test.model.hold = False
            await test.speech.finish("Open browser")
            await test.page.wait_for_function("rig.sent.filter(m => m === 'task').length === 1", timeout=4000)
            await test.page.wait_for_function("rig.events.filter(e => e === 'session_end').length >= 2")
            assert await test.draft.input_value() == ""

            # A manually typed draft must never be auto-sent over or overwritten by speech.
            await test.draft.fill("Keep manual draft")
            await test.page.evaluate("rig.feed(0, 14); rig.feed(0.4, 3)")
            await test.speech.finish("Stray voice")
            await test.page.get_by_text("Draft kept.", exact=False).first.wait_for()
            assert await test.draft.input_value() == "Keep manual draft"
            assert await test.page.evaluate("rig.sent.filter(m => m === 'task').length") == 1
            assert len(test.model.tasks) == 2

        async with hud(mode="whisper", auto=True) as test:
            await start_speech(test)
            test.speech.transcript = 'Type "Paused ok"'
            # Pause ~682 ms (550 ms < 682 ms < 900 ms) and resume in the same WAV: balanced auto-sends.
            await test.page.evaluate("rig.feed(.4, 9); rig.feed(0, 16); rig.feed(.4, 6); rig.feed(0, 23)")
            await test.page.wait_for_function("rig.sent.filter(m => m === 'task').length === 1", timeout=5000)
            await test.page.wait_for_function("rig.events.includes('session_end')")
            assert test.desktop.notes_text == "Paused ok"

    asyncio.run(scenario())


def test_strict_whisper_resumed_pause_across_session_change_never_auto_sends():
    async def scenario():
        async with hud(mode="whisper", auto=True, policy="strict") as test:
            await start_speech(test)
            await test.page.keyboard.press("Escape")
            await test.page.locator(".orb-popover").wait_for(state="detached")
            test.speech.transcript = 'Type "Should not run"'
            # Clause 1 starts while idle in the initial session (session_id=None).
            await test.page.evaluate("rig.feed(.4, 7); rig.feed(0, 16)")
            # A quick task runs and completes to a new idle session during the pause.
            await test.engine.run_task("Open browser")
            await test.page.wait_for_function("rig.events.includes('session_end')")
            assert not test.speech.media.is_set()
            # Resume clause 2 in the same WAV and finish: origin stays stale and must be discarded.
            async with test.page.expect_response(lambda r: "/api/audio/transcribe" in r.url) as reply:
                await test.page.evaluate("rig.feed(.4, 6); rig.feed(0, 23)")
            assert (await reply.value).status == 200
            await test.page.get_by_text("The task changed, so the last transcript was ignored.").wait_for()
            assert not await test.page.evaluate("rig.sent.includes('task')")
            assert len(test.model.tasks) == 1
            assert not test.desktop.notes_text

    asyncio.run(scenario())
