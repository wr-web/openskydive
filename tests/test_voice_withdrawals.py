"""Exercise the A controller independently of the HUD's speech filtering."""

import asyncio
import json
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from controller_fixture import CLICK, DONE, Script, desktop
from openskydive.client.scope import TaskScope, standalone_withdrawal


CASES = json.loads(Path(__file__).with_name("voice_withdrawals.json").read_text(encoding="utf-8"))


def test_standalone_withdrawals_do_not_match_named_controls_or_quoted_text():
    assert [words for words in CASES["withdraw"] if not standalone_withdrawal(words)] == []
    assert [words for words in CASES["controls"] if standalone_withdrawal(words)] == []


def test_onset_phrases_are_tracked_in_shared_withdrawals():
    from benchmarks.hud_onset import PHRASES

    def normalize(text: str) -> str:
        return text.casefold().rstrip(".。!！").strip()

    covered = {normalize(words) for words in CASES["withdraw"]}
    controls = {normalize(words) for words in CASES["controls"]}
    assert [words for words in PHRASES.values() if normalize(words) not in covered] == []
    assert [words for words in PHRASES.values() if normalize(words) in controls] == []
    assert [words for words in PHRASES.values() if not standalone_withdrawal(words)] == []


@pytest.mark.parametrize("transport", ["direct", "gateway"])
@pytest.mark.parametrize("local", [False, True])
def test_withdrawal_never_reaches_shortcuts_observation_or_a_provider(transport, local):
    async def scenario():
        script = Script([{**CLICK, "label": "Cancel"}], [DONE])
        async with desktop(transport, script, policy="permissive") as (engine, rt):
            engine.settings.local_fast_commands = local
            rt.capture = AsyncMock(wraps=rt.capture)
            shortcut = engine._try_l0_local_commands
            engine._try_l0_local_commands = AsyncMock(wraps=shortcut)
            for words in CASES["withdraw"]:
                for source, reason in (("voice", "voice_stop"), ("text", "user")):
                    result = await asyncio.wait_for(engine.run_task(words, source=source), 3)
                    assert (result["status"], result["stop_reason"]) == ("stopped", reason), (words, source)
                    assert not any(
                        e["type"] in {"observation", "done", "confirm_request"} for e in result["events"]
                    ), (words, source)
            assert not script.requests
            rt.capture.assert_not_awaited()
            rt.execute.assert_not_awaited()
            engine._try_l0_local_commands.assert_not_awaited()

            # Starting another real instruction must still be possible.
            result = await asyncio.wait_for(engine.run_task("Click Cancel"), 3)
            assert result["status"] == "done"
            rt.execute.assert_awaited_once()

    asyncio.run(scenario())


@pytest.mark.parametrize("transport", ["direct", "gateway"])
@pytest.mark.parametrize("task", [
    "请别点发送", "不要点保存", "别再按回车", "請別點發送", "不要點保存", "別再按回車",
    "點擊保存，不對﹐別點發送", "点击保存，不对﹐别点发送",
    "Please don't press Enter", "Do not tap Save", "Don’t click Send", "don't click Send", "别点发送",
])
def test_prohibition_rejects_input_even_if_the_model_clicks(transport, task):
    assert not standalone_withdrawal(task)

    async def scenario():
        for source in ("text", "voice"):
            script = Script([CLICK], [DONE])
            async with desktop(transport, script, policy="permissive") as (engine, rt):
                await asyncio.wait_for(engine.run_task(task, source=source), 3)
                assert engine.session.scope.read_only
                assert all(call.args[0].type == "annotate" for call in rt.execute.await_args_list)

    asyncio.run(scenario())


@pytest.mark.parametrize("transport", ["direct", "gateway"])
@pytest.mark.parametrize("task", [
    "點擊保存", "按下回車", "点击保存",
    "點擊保存，不對﹐點擊取消", "点击保存，不对，打开记事本",
])
def test_traditional_action_commands_are_not_treated_as_prohibitions(transport, task):
    assert not standalone_withdrawal(task)

    async def scenario():
        for source in ("text", "voice"):
            script = Script([CLICK], [DONE])
            async with desktop(transport, script, policy="permissive") as (engine, rt):
                result = await asyncio.wait_for(engine.run_task(task, source=source), 3)
                assert result["status"] == "done"
                assert not engine.session.scope.read_only
                rt.execute.assert_awaited_once()

    asyncio.run(scenario())


def test_quoted_traditional_repair_is_not_withdrawal_or_read_only():
    task = "在记事本中输入“不對﹐”"
    assert not standalone_withdrawal(task)
    scope = TaskScope().restrict(task)
    assert not scope.read_only


@pytest.mark.parametrize("transport", ["direct", "gateway"])
@pytest.mark.parametrize("task", [
    "别再输入密码", "別再輸入密碼", "請勿輸入密碼", "Don’t type any text",
    "點擊保存，不對﹐請勿輸入密碼", 'Select "Notes", but don’t type anything.',
])
def test_typing_prohibition_blocks_a_model_type_action(transport, task):
    async def scenario():
        for source in ("voice", "text"):
            model = Script([{"type": "type", "text": "sample"}], [DONE])
            async with desktop(transport, model, policy="permissive") as (engine, rt):
                await asyncio.wait_for(engine.run_task(task, source=source), 4)
                assert engine.session.scope.read_only
                assert model.requests and model.requests[0].metadata["read_only"]
                assert [call.args[0].type for call in rt.execute.await_args_list] == ["annotate"]

    asyncio.run(scenario())


@pytest.mark.parametrize("transport", ["direct", "gateway"])
@pytest.mark.parametrize("task,literal", [
    ("在记事本中输入“不對﹐标出保存按钮”", "不對﹐标出保存按钮"),
    ('Type "wait, don’t press Enter"', "wait, don’t press Enter"),
])
def test_quoted_instructions_reach_the_planner_and_remain_literal(transport, task, literal):
    async def scenario():
        for source in ("voice", "text"):
            model = Script([{"type": "type", "text": literal}], [DONE])
            async with desktop(transport, model, policy="permissive") as (engine, rt):
                await asyncio.wait_for(engine.run_task(task, source=source), 4)
                assert model.requests[0].task == task
                assert not engine.session.scope.read_only
                rt.execute.assert_awaited_once()
                action = rt.execute.await_args.args[0]
                assert (action.type, action.text) == ("type", literal)

    asyncio.run(scenario())


@pytest.mark.parametrize("task", [
    "Click 'wait, don't press Enter'", "输入「請勿輸入密碼」", "打开『别再输入密码』",
    "Type ‘wait, don’t type’", "Select \"no, don't click.txt\"",
    r'Type "hello, \"wait, don’t type inside quotes\""',
])
def test_literal_labels_and_contractions_do_not_change_scope(task):
    assert not TaskScope().restrict(task).read_only
    assert TaskScope(read_only=True).restrict(task).read_only


def test_real_correction_preserves_the_quoted_target_and_ignores_embedded_cues():
    correction = 'highlight "wait, point to Notes and Files"'
    task = 'Click "📂", actually ' + correction
    scope = TaskScope().restrict(task)
    assert scope.read_only and scope.single_location
    assert scope.planning_text(task) == correction
    assert TaskScope().restrict("定位“保存按钮”").single_location
    assert TaskScope().restrict("Don't type 'notes' and don't move").read_only
    assert TaskScope().restrict('Type "incomplete, don’t type').read_only
    assert TaskScope().restrict("Type 'wait, don't press Enter").read_only
    assert TaskScope().restrict("Type ‘wait, don’t press Enter").read_only


@pytest.mark.parametrize("transport", ["direct", "gateway"])
@pytest.mark.parametrize("message", ["wait", "Stop clicking", "我自己来"])
def test_keyboard_withdrawal_during_a_request_never_restarts_inference(transport, message):
    async def scenario():
        started, release = asyncio.Event(), asyncio.Event()

        class LateClick(Script):
            async def stream_raw(self, ctx):
                self.requests.append(ctx)
                started.set()
                try:
                    await release.wait()
                except asyncio.CancelledError:
                    pass
                yield json.dumps({"actions": [CLICK]})

        script = LateClick()
        async with desktop(transport, script, policy="permissive") as (engine, rt):
            task = asyncio.create_task(engine.run_task("Click Notes"))
            await asyncio.wait_for(started.wait(), 3)
            try:
                assert await asyncio.wait_for(engine.send_message(message), 4)
            finally:
                release.set()
            result = await asyncio.wait_for(task, 3)
            assert result["status"] == "stopped" and result["stop_reason"] == "user"
            assert len(script.requests) == 1
            rt.execute.assert_not_awaited()

    asyncio.run(scenario())


@pytest.mark.parametrize("transport", ["direct", "gateway"])
@pytest.mark.parametrize("local", [False, True])
@pytest.mark.parametrize("answer", [
    "wait", "No, wait.", "我来接管", "cancel", "ID",
    "不对", "不对﹐", "我来操作", "我来操作。", "不對", "我來操作", "先別動", "不要點", "停下來", "暫停一下",
])
def test_withdrawing_an_answer_cannot_become_a_fresh_action(transport, local, answer):
    async def scenario():
        script = Script([{"type": "ask", "text": "Which column?"}], [CLICK], [DONE])
        async with desktop(transport, script, policy="permissive") as (engine, rt):
            engine.settings.local_fast_commands = local
            accepted = []

            async def reply(event):
                if event["type"] == "ask":
                    accepted.append(await engine.send_message(answer, source="voice"))

            engine.broadcaster = reply
            result = await asyncio.wait_for(engine.run_task("Find a column"), 4)
            assert accepted == [True]
            if answer == "ID":
                assert len(script.requests) > 1
                assert any(e["type"] == "user_message" and e["data"]["source"] == "voice"
                           for e in result["events"])
            else:
                assert (
                    result["status"], result["stop_reason"], len(script.requests), rt.execute.await_count,
                ) == ("stopped", "voice_stop", 1, 0), answer

    asyncio.run(scenario())


@pytest.mark.parametrize("transport", ["direct", "gateway"])
@pytest.mark.parametrize("case", ["voice", "typed", "revised", "after_ask", "after_input"])
def test_step_abstained_marks_spoken_draft_only_for_unrevised_first_voice_turn(transport, case):
    from openskydive.client.scope import STEP_ABSTENTION

    abstain = {"type": "ask", "text": STEP_ABSTENTION}
    replies = {
        "revised": ([abstain], [abstain]),
        "after_ask": ([{"type": "ask", "text": "Which item?"}], [abstain]),
        "after_input": ([CLICK], [abstain]),
    }.get(case, ([abstain],))

    async def scenario():
        script = Script(*replies)
        async with desktop(transport, script, policy="permissive") as (engine, rt):
            source = "text" if case == "typed" else "voice"
            sent = False

            async def hook(event):
                nonlocal sent
                if event["type"] == "observation" and not sent and case == "revised":
                    sent = True
                    assert await engine.send_message("the second file", source="text") is True
                elif case == "after_ask" and event["type"] == "ask" and not sent:
                    sent = True
                    assert await engine.send_message("first.txt", source="voice") is True

            engine.broadcaster = hook
            result = await asyncio.wait_for(engine.run_task("Select report.txt", source=source), 4)
            errors = [e["data"] for e in result["events"] if e["type"] == "error"]
            assert len(errors) == 1
            error = errors[0]
            if case == "after_input":
                assert result["stop_reason"] == "unverified_result"
                assert error["code"] == "unverified_result"
                assert "spoken_draft" not in error
                assert rt.execute.await_count == 1
            else:
                assert result["stop_reason"] == "step_abstained"
                assert error["code"] == "step_abstained"
                assert error["message"] == "No clear next action. Check the target and give a new instruction."
                assert error.get("spoken_draft") is (True if case == "voice" else None)
                assert rt.execute.await_count == 0

    asyncio.run(scenario())
