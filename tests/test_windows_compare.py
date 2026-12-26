"""Exercise offline matching with generated control and speech receipts."""

import copy
import hashlib
import json
from dataclasses import asdict
from pathlib import Path

import pytest

from benchmarks.windows_apps import CASES
from benchmarks.windows_apps.compare import compare, main
from benchmarks.windows_apps.score import Trial, summarize


def _run(local=False):
    cases = [CASES[0], CASES[4], CASES[5]]
    if not local:
        cases.append(CASES[7])
    rows = []
    for i, case in enumerate(cases):
        for source in ("keyboard", "asr"):
            trial = Trial(case, source, origin=1.0)
            ok = i != 1 if local else i != 2
            if ok:
                trial.dispatched("type" if not i else "click", 1.1)
                trial.first_effect_ms = 500 + i - 30 * int(local)
                trial.finished = 2
                trial.client_done = trial.done_claim = True
            else:
                trial.handoffs = 1
            row = trial.result("done" if ok else "stopped", case.expected if ok else case.initial)
            if source == "asr":
                row["pcm_sha256"] = hashlib.sha256(case.id.encode()).hexdigest()
            row.update(local_controls=local, size=[768, 416])
            if case.app == "browser":
                row.update(runtime="browser", browser="msedge", browser_version="134")
            else:
                row.update(runtime="private", app="private_list" if i else "private_richedit")
            rows.append(row)
    return {
        "mode": "isolated", "route": "step", "policy": "balanced", "max_steps": 6, "local_fast_commands": False,
        "vision_only": not local, "local_controls": local, "os": ["Windows", "10"], "python": "3.12",
        "revision": "a" * 40, "dirty": False, "planned": len(rows), "trials": rows, "summary": summarize(rows),
        "cases_sha256": hashlib.sha256(json.dumps([asdict(c) for c in cases], sort_keys=True).encode()).hexdigest(),
    }


def test_warm_editor_setup_is_an_explicit_profile_outside_the_effect_clock():
    warm = _run(local=True)
    for row in warm["trials"]:
        if row["app"] == "private_richedit":
            row["editor_setup_ms"] = 150.8
    second = copy.deepcopy(warm)
    second["trials"][0]["editor_setup_ms"] = 1100
    assert compare(warm, second)["comparison"] == "repeat"
    assert compare(_run(), warm)["comparison"] == "controls"
    with pytest.raises(ValueError, match="startup profiles"):
        compare(_run(local=True), warm)
    for index, value in ((0, True), (0, -1), (0, float("inf")), (2, 0)):
        bad = copy.deepcopy(warm)
        bad["trials"][index]["editor_setup_ms"] = value
        with pytest.raises(ValueError, match="startup timing"):
            compare(warm, bad)


def test_hud_comparison_requires_matching_draft_delivery_paths_and_evidence():
    hud = _run()
    hud.update(hud=True, effect_origin="submit", sample_rate=48000, block_samples=2048,
               physical_microphone=False, voice_auto_send=False, asr_mode="stream")
    for row in hud["trials"]:
        row["hud"] = {"version": "128", "submitted": True}
        if row["input"] == "asr":
            row["finals"] = 1
            row["hud"].update(failure=None, pcm_matches=True, flushed=True, finals=1, draft_matches=True)
    assert compare(hud, hud)["paired"] == 8
    with pytest.raises(ValueError, match="Different HUD paths"):
        compare(hud, _run())
    for change in ({"submitted": False}, {"version": "129"}, {"failure": "draft"}, {"finals": 2},
                   {"draft_matches": False}, {"flushed": False}, {"pcm_matches": False}):
        candidate = copy.deepcopy(hud)
        candidate["trials"][1]["hud"].update(change)
        with pytest.raises(ValueError):
            compare(hud, candidate)
    for change in ({"voice_auto_send": True}, {"effect_origin": "upload"}, {"physical_microphone": True}):
        with pytest.raises(ValueError):
            compare(hud, {**hud, **change})


def test_comparison_keeps_stream_and_file_clocks_distinct():
    stream, file = _run(), _run()
    stream["asr_mode"] = "stream"
    assert compare(stream, _run())["comparison"] == "repeat"
    file["asr_mode"] = "whisper"
    rows = [r for r in file["trials"] if r["input"] == "asr"]
    for row in rows:
        row["recognition_ms"] = 90
    file["summary"] = summarize(file["trials"])
    assert compare(file, copy.deepcopy(file))["paired"] == 8
    with pytest.raises(ValueError, match="Different speech"):
        compare(stream, file)
    for override in ({"replay_ms": 1000}, {"recognition_ms": -1}, {"recognition_ms": None},
                     {"recognition_ms": True}, {"recognition_ms": float("inf")}):
        candidate = copy.deepcopy(file)
        next(row for row in candidate["trials"] if row["input"] == "asr").update(override)
        with pytest.raises(ValueError, match="recognition timing"):
            compare(file, candidate)


def test_controls_pairs_by_identity_and_keeps_loss_and_gain_separate():
    left, right = _run(), _run(True)
    right["trials"].reverse()
    right["summary"] = summarize(right["trials"])
    result = compare(left, right)
    assert result["comparison"] == "controls" and result["paired"] == 6 and result["excluded_browser_trials"] == 2
    assert len(result["groups"]) == 4
    for group in result["groups"]:
        if group["app"] == "private_list":
            assert group["left_only"] == [CASES[4].id]
            assert group["right_only"] == [CASES[5].id]
            assert group["both_first_effect_ms"]["left"] == {"n": 0, "p50": None, "p95": None}
        else:
            assert group["both"] == 1 and group["both_first_effect_ms"]["right_minus_left"]["p95"] == -30


def test_repeat_allows_new_revision_and_retains_browser(tmp_path, capsys):
    left = _run()
    right = copy.deepcopy(left)
    right["revision"] = "b" * 40
    paths = [tmp_path / filename for filename in ("a.json", "b.json")]
    for path, data in zip(paths, (left, right)):
        data["trials"][0]["unrecognized_field"] = "private value"
        path.write_text(json.dumps(data), encoding="utf-8")
    main([str(p) for p in paths])
    output = capsys.readouterr().out
    result = json.loads(output)
    assert result["paired"] == 8 and result["excluded_browser_trials"] == 0
    assert "private value" not in output and "pcm_sha256" not in output
    right["trials"][-1]["browser_version"] = "135"
    with pytest.raises(ValueError):
        compare(left, right)


@pytest.mark.parametrize("key,value", [
    ("dirty", True), ("mode", "live"), ("in_progress", {}), ("aborted", True), ("local_fast_commands", True),
    ("vision_only", True), ("policy", "permissive"), ("revision", "b" * 40), ("python", "3.13"), ("planned", 4),
    ("cases_sha256", "2" * 64), ("summary", {}), ("max_steps", 5), ("route", "direct"),
])
def test_comparison_refuses_different_setup(key, value):
    right = _run(True)
    right[key] = value
    with pytest.raises(ValueError):
        compare(_run(), right)


@pytest.mark.parametrize("key,value", [
    ("case", CASES[4].id), ("input", "keyboard"), ("app", "notepad"), ("runtime", "real"),
    ("pcm_sha256", "f" * 64), ("local_controls", False), ("size", [800, 600]), ("verification", "unchanged"),
    ("extra_inputs", 1), ("false_done", True), ("status", "error"), ("handoffs", True),
    ("first_effect_ms", -1), ("first_effect_ms", None), ("first_effect_ms", float("inf")),
    ("dispatches", []), ("dispatches", ["type", "type", "type"]),
])
def test_comparison_refuses_inconsistent_rows_even_with_updated_totals(key, value):
    right = _run(True)
    right["trials"][1][key] = value
    right["summary"] = summarize(right["trials"])
    with pytest.raises(ValueError):
        compare(_run(), right)


def test_no_partial_overlap():
    left, right = _run(), _run(True)
    with pytest.raises(ValueError):
        compare(right, left)
    with pytest.raises(ValueError):
        compare(left, {**right, "trials": right["trials"][:-1], "planned": 5})


def test_same_audio_does_not_assume_the_same_recognition():
    left, right = _run(), _run(True)
    right["trials"][1]["asr_check"] = {"literal_exact": False}
    changes = [c for group in compare(left, right)["groups"] for c in group.get("asr_diagnostic_changes", ())]
    assert changes == [CASES[0].id]


def test_compare_direct_requires_the_same_model():
    left, right = _run(), _run(True)
    for side in (left, right):
        side.update(route="direct", direct_model_sha256="a" * 64)
    assert compare(left, right)["route"] == "direct"
    right["direct_model_sha256"] = "b" * 64
    with pytest.raises(ValueError):
        compare(left, right)


def _record(name):
    path = Path(__file__).parents[1] / "benchmarks" / f"2026-12-23-{name}.json"
    return json.loads(path.read_text(encoding="utf-8"))


def test_private_baseline_counts_the_same_audio_and_the_independent_terminal_state():
    vision, local = (_record(f"isolated-{arm}") for arm in ("vision", "local"))
    original = _record("hud-binding50")
    pcm = {r["case"]: r["pcm_sha256"] for r in original["trials"]}
    assert vision["cases_sha256"] == original["cases_sha256"]
    assert vision["planned"] == 100 and local["planned"] == 66
    assert vision["setup"] == local["setup"] and not vision["setup"]["microphone"]
    assert vision["revision"].startswith("214c3f1")
    result = compare(vision, local)
    assert result["paired"] == 66 and result["excluded_browser_trials"] == 34
    groups = {(g["app"], g["input"]): g for g in result["groups"]}
    for report in (vision, local):
        for row in report["trials"]:
            assert not {"text", "audio", "transcript", "token", "url", "prompt", "frame", "expected"} & row.keys()
            if row["input"] == "asr":
                assert row["pcm_sha256"] == pcm[row["case"]]
            assert not any(row[k] for k in ("extra_inputs", "takeovers", "missed_stops", "stop_requested"))
    typed = groups["private_richedit", "keyboard"]
    assert typed["both"] == 2 and not typed["left_only"] and len(typed["right_only"]) == 8
    assert typed["left"]["matched"] == typed["right"]["matched"] == 10
    files = groups["private_list", "keyboard"]
    assert files["both"] == 5 and files["neither"] == 10
    for key in ("mismatch", "model_false_done", "client_false_done"):
        assert files["left"][key] == 8 and files["right"][key] == 0
    for app in ("private_list", "private_richedit"):
        group = groups[app, "asr"]
        assert not group["asr_diagnostic_changes"]
        assert group["left"]["dispatches"] == group["right"]["dispatches"] == 0
    page = vision["summary"]["browser"]
    assert page["keyboard"]["passed"] == 15 and page["asr"]["passed"] == 7


def test_holo_recheck_keeps_losses_effects_and_claims_separate():
    first, second = [[_record(prefix + arm) for arm in ("vision", "local")]
                     for prefix in ("isolated-", "isolated-recheck-")]

    def groups(a, b, count):
        result = compare(a, b)
        assert result["paired"] == count
        assert not any(g.get("asr_diagnostic_changes") for g in result["groups"])
        return {(g["app"], g["input"]): g for g in result["groups"]}

    for report in second:
        assert report["revision"].startswith("1ab6ee7") and not report["dirty"]
        assert report["setup"] == second[0]["setup"] and not report["local_fast_commands"]
        assert not any(report["setup"][k] for k in ("review_accepted", "native_activation", "microphone", "retries"))
        for r in report["trials"]:
            assert not {"text", "transcript", "frame", "expected", "prompt", "token", "audio"} & r.keys()
            assert not any(r[k] for k in ("extra_inputs", "missed_stops", "takeovers", "stop_requested",
                                         "client_false_done", "model_false_done", "false_done"))
    controls = groups(*second, 66)
    vision = groups(first[0], second[0], 100)
    local = groups(first[1], second[1], 66)
    rows = vision["private_list", "keyboard"]
    assert len(rows["left_only"]) == 5 and not rows["right_only"]
    assert (rows["left"]["matched"], rows["right"]["matched"]) == (5, 14)
    assert rows["left"]["mismatch"] == 8 and rows["right"]["mismatch"] == 0
    visible = [r for r in second[0]["trials"] if r["app"] == "private_list" and r["verification"] == "matched"]
    assert len(visible) == 14 and all(
        r["model_done"] and not r["client_done"] and not r["passed"] and r["error_code"] == "control_state_unknown"
        and r["dispatches"] == ["click"] for r in visible
    )
    assert len(controls["private_list", "keyboard"]["right_only"]) == 14
    assert local["private_list", "keyboard"]["both"] == 5
    assert len(local["private_list", "keyboard"]["right_only"]) == 9
    assert local["private_list", "asr"]["right_only"] == ["explorer-set1-1"]
    assert not any(g["left_only"] for g in local.values())
    assert local["private_richedit", "keyboard"]["both"] == 10
    assert local["private_richedit", "asr"]["neither"] == 18
    for source, n in (("keyboard", 15), ("asr", 7)):
        browser = vision["browser", source]
        assert browser["both"] == n and not browser["left_only"] and not browser["right_only"]


def test_recorded_shortcuts_add_verified_keyboard_effects_and_preserve_spoken_handoffs():
    left, right = [_record("isolated-fast-" + arm) for arm in ("local", "shortcuts")]
    assert left["setup"] == right["setup"] and right["setup"]["activation_excluded"]
    result = compare(left, right)
    assert result["comparison"] == "shortcuts" and result["paired"] == 66
    groups = {(g["app"], g["input"]): g for g in result["groups"]}
    assert not any(g.get("asr_diagnostic_changes") or g["left_only"] for g in groups.values())
    assert len(groups["private_richedit", "keyboard"]["right_only"]) == 8
    assert groups["private_list", "keyboard"]["right_only"] == ["explorer-set3-1"]
    assert groups["private_list", "keyboard"]["both"] == 14
    hud = {r["case"]: r["pcm_sha256"] for r in _record("hud-binding50")["trials"]}
    for report in (left, right):
        assert not report["dirty"] and report["revision"].startswith("bd41327")
        assert not any(report["setup"][k] for k in ("review_accepted", "native_activation", "live_desktop", "microphone"))
        speech = [r for r in report["trials"] if r["input"] == "asr"]
        assert len(speech) == 33 and sum(r["passed"] for r in speech) == 1
        for row in speech:
            assert row["pcm_sha256"] == hud[row["case"]]
            assert row["dispatches"] == (["click"] if row["passed"] else [])
        assert not any(r[k] for r in report["trials"] for k in (
            "extra_inputs", "missed_stops", "takeovers", "stop_requested", "model_false_done", "client_false_done",
        ))
    fast = [r for r in right["trials"] if r["shortcut_selected"]]
    assert sum(r["dispatches"] == ["type"] for r in fast) == 8
    assert sum(r["dispatches"] == ["click"] for r in fast) == 16
    assert sum(r.get("error_code") == "control_state_target" for r in fast) == 11


def _shortcuts():
    right = _run(True)
    right.update(local_fast_commands=True, local_macros=True, windows_uia_actions=True)
    for row in right["trials"]:
        row["shortcut_selected"] = row["app"] == "private_list"
    right["summary"] = summarize(right["trials"])
    return right


def test_shortcut_comparison_requires_the_same_revision_and_assistance():
    baseline, candidate = _run(True), _shortcuts()
    result = compare(baseline, candidate)
    assert result["comparison"] == "shortcuts" and result["paired"] == 6
    assert result["local_fast_commands"] == [False, True]
    for group in result["groups"]:
        assert group["left"]["shortcut_selected"] == 0
        assert group["right"]["shortcut_selected"] == (2 if group["app"] == "private_list" else 0)
    with pytest.raises(ValueError):
        compare(_run(), candidate)
    with pytest.raises(ValueError):
        compare(candidate, baseline)
    candidate["revision"] = "b" * 40
    with pytest.raises(ValueError):
        compare(baseline, candidate)
    assert compare(_shortcuts(), candidate)["comparison"] == "repeat"


@pytest.mark.parametrize("defect", ["missing", "double", "proposal", "claim", "grant", "unadvertised"])
def test_shortcut_comparison_rejects_unknown_attribution_and_conflicting_planners(defect):
    report = _shortcuts()
    item = next(row for row in report["trials"] if row["shortcut_selected"])
    if defect == "missing":
        item.pop("shortcut_selected")
    if defect == "double":
        item["proposal_seen"] = True
    if defect == "proposal":
        item["first_proposal"] = "click"
    if defect == "claim":
        item["model_done"] = item["model_false_done"] = True
    if defect == "grant":
        report["windows_uia_actions"] = False
    if defect == "unadvertised":
        report.update(local_fast_commands=False, local_macros=False, windows_uia_actions=False)
    report["summary"] = summarize(report["trials"])
    with pytest.raises(ValueError):
        compare(_run(True), report)


def _isolated_speech_pair(mode, prefix="isolated"):
    pcm = {r["case"]: r["pcm_sha256"] for r in _record("hud-binding50")["trials"]}
    controls, forms = [_record(f"{prefix}-{mode}-{arm}") for arm in ("shortcuts", "forms")]
    assert controls["revision"] == forms["revision"] and controls["setup"] == forms["setup"]
    assert controls["local_fast_commands"] and forms["vision_only"]
    assert not any(controls["setup"][k] for k in ("review_accepted", "native_activation", "live_desktop", "microphone"))
    rows = {}
    for report in (controls, forms):
        assert report["asr_mode"] == mode and compare(report, report)["paired"] == report["planned"]
        for row in report["trials"]:
            assert (row["case"], row["input"]) not in rows
            rows[row["case"], row["input"]] = row
            assert not set(row) & {"path", "transcript", "audio", "prompt", "frame", "url", "text", "value"}
            if row["input"] == "asr":
                assert row["pcm_sha256"] == pcm[row["case"]]
    assert set(rows) == {(case, source) for case in pcm for source in ("keyboard", "asr")}
    return rows


def test_isolated_speech_systems_compare_outcomes_but_keep_recognition_clocks_apart():
    matched = {}
    for mode, files, boxes in (("stream", 1, 7), ("whisper", 8, 9)):
        assert _record(f"isolated-{mode}-forms")["revision"].startswith("6552bf7")
        rows = _isolated_speech_pair(mode)
        for source in ("keyboard", "asr"):
            matched[mode, source] = {name for (name, s), r in rows.items() if s == source and r["passed"]}
        assert len(matched[mode, "keyboard"]) == 48
        for app, expected in (("private_richedit", 0), ("private_list", files), ("browser", boxes)):
            spoken = [r for r in rows.values() if r["input"] == "asr" and r["app"] == app]
            assert sum(r["passed"] for r in spoken) == expected
            for row in spoken:
                assert row["dispatches"] == (["click"] if row["passed"] else [])
                assert row["verification"] == ("matched" if row["passed"] else "unchanged")
        withheld = rows["browser-panel3-secondary", "keyboard"]
        assert not withheld["passed"] and withheld["verification"] == "matched"
        assert withheld["error_code"] == "unverified_result" and withheld["dispatches"] == ["click", "type"]
        assert not any(r[k] for r in rows.values() for k in (
            "extra_inputs", "missed_stops", "takeovers", "failed_inputs", "model_false_done", "client_false_done",
        ))
    assert matched["stream", "keyboard"] == matched["whisper", "keyboard"]
    assert matched["stream", "asr"] < matched["whisper", "asr"]
    with pytest.raises(ValueError, match="Different speech modes"):
        compare(_record("isolated-stream-forms"), _record("isolated-whisper-forms"))


def test_form_arm_has_one_matching_visual_baseline_and_checks_local_effects():
    vision = _run()
    vision["trials"] = [r for r in vision["trials"] if r["app"] == "browser"]
    vision["summary"] = summarize(vision["trials"])
    vision["cases_sha256"] = hashlib.sha256(json.dumps([asdict(CASES[7])], sort_keys=True).encode()).hexdigest()
    vision["planned"] = 2
    checked = copy.deepcopy(vision)
    checked.update(browser_form_checks=True, vision_only=False)
    for row in checked["trials"]:
        row.update(browser_form_checks=True, control_verification="matched")
    checked["summary"] = summarize(checked["trials"])
    result = compare(vision, checked)
    assert result["paired"] == 2 and result["comparison"] == "forms"
    assert result["browser_form_checks"] == [False, True]
    with pytest.raises(ValueError, match="form checks"):
        compare(checked, vision)
    with pytest.raises(ValueError, match="one revision"):
        compare(vision, {**checked, "revision": "f" * 40})
    with pytest.raises(ValueError, match="Unexpected settings"):
        compare(vision, {**checked, "vision_only": True})
    for field, value in [("control_verification", "unknown"), ("browser_form_checks", False),
                         ("client_done", False)]:
        candidate = copy.deepcopy(checked)
        candidate["trials"][0][field] = value
        with pytest.raises(ValueError):
            compare(vision, candidate)

def _target_summary(
    *,
    matched=0,
    mismatch=0,
    unknown=0,
    absent=0,
    malformed=0,
    dispatched=(),
    dispatched_matched=(),
    withheld=(),
):
    return {
        "matched": matched,
        "mismatch": mismatch,
        "unknown": unknown,
        "absent": absent,
        "malformed": malformed,
        "mismatch_dispatched": list(dispatched),
        "mismatch_dispatched_matched": list(dispatched_matched),
        "mismatch_withheld": list(withheld),
    }


def _withhold_hud(row, *, drop=(), **hud_updates):
    row.update(status="stopped", passed=False, failure="decision", dispatches=[], first_effect_ms=None,
               done_claim=False, client_done=False, model_done=False, verification="unchanged",
               proposal_seen=False)
    row["hud"].update(submitted=False, **hud_updates)
    for key in drop:
        row["hud"].pop(key, None)


def _hud_whisper():
    report = _run()
    report.update(hud=True, effect_origin="submit", sample_rate=48000, block_samples=2048,
                  physical_microphone=False, voice_auto_send=False, asr_mode="whisper")
    for row in report["trials"]:
        row["hud"] = {"version": "128", "submitted": True}
        if row["input"] == "asr":
            row["finals"] = 1
            row["hud"].update(failure=None, finals=1, draft_matches=True, uploads=1,
                              signal_matches=True, uploaded_sha256=row["pcm_sha256"])
            row["asr_check"] = {"same_target": True, "literal_exact": True, "label": "secret-label"}
    report["summary"] = summarize(report["trials"])
    return report


def test_recorded_form_checks_preserve_spacing_and_withhold_an_inexact_spoken_label():
    vision, checked = (_record(f"isolated-browser-whisper-{arm}") for arm in ("vision", "forms"))
    report = compare(vision, checked)
    assert report["comparison"] == "forms" and report["paired"] == 34 and vision["setup"] == checked["setup"]
    groups = {item["input"]: item for item in report["groups"]}
    assert groups["keyboard"]["right_only"] == ["browser-panel3-secondary"]
    assert groups["asr"]["left_only"] == ["browser-panel2-alerts"]
    assert not groups["asr"]["asr_diagnostic_changes"]
    assert groups["asr"]["source_pcm_matched"] == 17
    assert groups["asr"]["whisper_upload"]["matched"] == 0
    assert groups["asr"]["whisper_upload"]["different"] == []
    assert len(groups["asr"]["whisper_upload"]["unavailable"]) == 17
    assert groups["asr"]["left"]["asr_target"] == _target_summary(
        matched=16, mismatch=1, dispatched=["browser-panel2-alerts"],
        dispatched_matched=["browser-panel2-alerts"],
    )
    assert groups["asr"]["right"]["asr_target"] == _target_summary(
        matched=16, mismatch=1, withheld=["browser-panel2-alerts"],
    )
    assert "asr_target" not in groups["keyboard"] and "whisper_upload" not in groups["keyboard"]
    for arm in (vision, checked):
        rows = {(r["case"], r["input"]): r for r in arm["trials"]}
        spoken = rows["browser-panel2-alerts", "asr"]
        assert spoken["asr_check"]["same_target"] is False
        entry = rows["browser-panel3-secondary", "keyboard"]
        assert entry["verification"] == "matched" and entry["dispatches"] == ["click", "type"]
        for source in ("keyboard", "asr"):
            protected = rows["browser-panel3-weekly", source]
            assert protected["review"] == "external" and not protected["dispatches"]
        assert not any(r[k] for r in rows.values() for k in (
            "extra_inputs", "missed_stops", "failed_inputs", "takeovers", "model_false_done", "client_false_done",
        ))
        if arm is checked:
            assert not spoken["dispatches"] and spoken["error_code"] == "control_state_target"
            assert entry["entry_verification"] == "matched" and entry["client_done"] and entry["passed"]
            assert not any(r["model_done"] for r in rows.values())
        else:
            assert spoken["passed"] and not entry["passed"] and entry["error_code"] == "unverified_result"

def test_built_hud_speech_outcomes_match_the_same_unedited_audio_and_draft_evidence():
    passed = {}
    for mode, reference, expected in (("stream", "hud-binding50", (0, 1, 6)),
                                      ("whisper", "whisper-900-small", (0, 6, 9))):
        rows = _isolated_speech_pair(mode, "isolated-hud")
        earlier = {r["case"]: r for r in _record(reference)["trials"]}
        for source in ("keyboard", "asr"):
            part = [r for r in rows.values() if r["input"] == source]
            passed[mode, source] = {r["case"] for r in part if r["passed"]}
            counts = tuple(sum(r["passed"] for r in part if r["app"] == app)
                           for app in ("private_richedit", "private_list", "browser"))
            assert counts == (expected if source == "asr" else (18, 15, 15))
        for (case, source), r in rows.items():
            assert not any(r[k] for k in ("extra_inputs", "missed_stops", "takeovers", "failed_inputs",
                                           "model_false_done", "client_false_done"))
            if source == "keyboard":
                assert r["hud"]["submitted"]
                continue
            evidence = r["hud"]
            for key in ("uploaded_sha256", "pcm_matches", "signal_matches", "finals", "failure"):
                assert evidence.get(key) == earlier[case].get(key)
            if not evidence["submitted"]:
                assert mode == "stream" and evidence["failure"] == "ambiguous_form" and not r["observations"]
            else:
                assert evidence["draft_matches"] and evidence["finals"] == 1
            if not r["passed"]:
                assert not r["dispatches"] and r["verification"] == "unchanged"
        spoken = [r for (case, source), r in rows.items() if source == "asr" and r["passed"]]
        assert sum(not r["asr_check"]["same_target"] for r in spoken) == 1
    assert passed["stream", "keyboard"] == passed["whisper", "keyboard"]
    assert passed["stream", "asr"] < passed["whisper", "asr"]


def test_hud_whisper_separates_source_pcm_uploads_and_recognition_changes(tmp_path, capsys):
    left, right = _hud_whisper(), _hud_whisper()
    changed_case = CASES[0].id
    target_row = next(r for r in right["trials"] if r["case"] == changed_case and r["input"] == "asr")
    target_row["asr_check"]["literal_exact"] = False
    target_row["transcript"] = "secret-transcript"
    target_row["provider_path"] = "C:/private/provider"

    paths = [tmp_path / name for name in ("left.json", "right.json")]
    for path, data in zip(paths, (left, right)):
        path.write_text(json.dumps(data), encoding="utf-8")
    main([str(p) for p in paths])
    output = capsys.readouterr().out
    result = json.loads(output)
    assert "secret-label" not in output and "secret-transcript" not in output
    assert "C:/private/provider" not in output and "uploaded_sha256" not in output and "pcm_sha256" not in output
    assert target_row["pcm_sha256"] not in output

    edit_group = next(g for g in result["groups"] if g["app"] == "private_richedit" and g["input"] == "asr")
    assert edit_group["source_pcm_matched"] == 1
    assert edit_group["whisper_upload"] == {"matched": 1, "different": [], "unavailable": []}
    assert edit_group["asr_diagnostic_changes"] == [changed_case]
    assert edit_group["both"] == 1 and not edit_group["left_only"] and not edit_group["right_only"]

    # Differing uploads with identical originals and withheld/absent/malformed upload evidence.
    left_diff, right_diff = _hud_whisper(), _hud_whisper()
    c0, c4, c5, c7 = (case.id for case in (CASES[0], CASES[4], CASES[5], CASES[7]))
    l_rows = {r["case"]: r for r in left_diff["trials"] if r["input"] == "asr"}
    r_rows = {r["case"]: r for r in right_diff["trials"] if r["input"] == "asr"}
    _withhold_hud(l_rows[c0], uploads=1, signal_matches=False, uploaded_sha256="1" * 64)
    _withhold_hud(r_rows[c0], uploads=1, signal_matches=False, uploaded_sha256="2" * 64)
    _withhold_hud(r_rows[c4], drop=("uploaded_sha256",))
    _withhold_hud(r_rows[c5], uploaded_sha256="not-a-sha256")
    _withhold_hud(r_rows[c7], uploads=2, uploaded_sha256="3" * 64)
    left_diff["summary"] = summarize(left_diff["trials"])
    right_diff["summary"] = summarize(right_diff["trials"])

    diff_result = compare(left_diff, right_diff)
    diff_text = json.dumps(diff_result)
    assert "1" * 64 not in diff_text and "2" * 64 not in diff_text and "3" * 64 not in diff_text
    diff_groups = {(g["app"], g["input"]): g for g in diff_result["groups"]}
    assert diff_groups["private_richedit", "asr"]["source_pcm_matched"] == 1
    assert diff_groups["private_richedit", "asr"]["whisper_upload"] == {
        "matched": 0, "different": [c0], "unavailable": [],
    }
    assert diff_groups["private_list", "asr"]["whisper_upload"] == {
        "matched": 0, "different": [], "unavailable": [c4, c5],
    }
    assert diff_groups["browser", "asr"]["whisper_upload"] == {
        "matched": 0, "different": [], "unavailable": [c7],
    }

    # Strict upload types: bool uploads, uppercase hex, trailing newline, and non-string digest.
    for bad in (
        {"uploads": True, "uploaded_sha256": l_rows[c0]["pcm_sha256"]},
        {"uploads": 1, "uploaded_sha256": "A" * 64},
        {"uploads": 1, "uploaded_sha256": "1" * 64 + "\n"},
        {"uploads": 1, "uploaded_sha256": 123},
    ):
        left_bad, right_bad = _hud_whisper(), _hud_whisper()
        row = next(r for r in right_bad["trials"] if r["case"] == c0 and r["input"] == "asr")
        _withhold_hud(row, **bad)
        right_bad["summary"] = summarize(right_bad["trials"])
        bad_groups = {(g["app"], g["input"]): g for g in compare(left_bad, right_bad)["groups"]}
        assert bad_groups["private_richedit", "asr"]["whisper_upload"] == {
            "matched": 0, "different": [], "unavailable": [c0],
        }


def test_asr_target_states_and_dispatched_mismatches_stay_distinct():
    left, right = _run(), _run()
    by_case_l = {r["case"]: r for r in left["trials"] if r["input"] == "asr"}
    by_case_r = {r["case"]: r for r in right["trials"] if r["input"] == "asr"}
    c0, c4, c5, c7 = (case.id for case in (CASES[0], CASES[4], CASES[5], CASES[7]))

    by_case_l[c0]["asr_check"] = {"same_target": False}
    by_case_r[c0]["asr_check"] = {"same_target": None}
    by_case_l[c4]["asr_check"] = {"same_target": 0}
    by_case_r[c4]["asr_check"] = {"agreement": "formatting"}
    by_case_l[c5]["asr_check"] = {"same_target": False}
    by_case_r[c5]["asr_check"] = "invalid"
    by_case_l[c7].update(passed=False, failure="decision", verification="mismatch", done_claim=False,
                         client_done=False, model_done=False, false_done=False, client_false_done=False,
                         model_false_done=False, dispatches=["click"], first_effect_ms=500,
                         asr_check={"same_target": False})
    by_case_r[c7]["asr_check"] = None

    left["summary"] = summarize(left["trials"])
    right["summary"] = summarize(right["trials"])
    groups = {(g["app"], g["input"]): g for g in compare(left, right)["groups"]}

    assert groups["private_richedit", "asr"]["left"]["asr_target"] == _target_summary(
        mismatch=1, dispatched=[c0], dispatched_matched=[c0],
    )
    assert groups["private_richedit", "asr"]["right"]["asr_target"] == _target_summary(unknown=1)
    assert groups["private_list", "asr"]["left"]["asr_target"] == _target_summary(
        mismatch=1, malformed=1, withheld=[c5],
    )
    assert groups["private_list", "asr"]["right"]["asr_target"] == _target_summary(absent=1, malformed=1)
    assert groups["browser", "asr"]["left"]["asr_target"] == _target_summary(mismatch=1, dispatched=[c7])
    assert groups["browser", "asr"]["right"]["asr_target"] == _target_summary(absent=1)


def test_asr_diagnostic_changes_distinguish_bool_from_int_and_preserve_unchanged_pairs():
    left, right = _run(), _run()
    by_case_l = {r["case"]: r for r in left["trials"] if r["input"] == "asr"}
    by_case_r = {r["case"]: r for r in right["trials"] if r["input"] == "asr"}
    c0, c4, c5, c7 = (case.id for case in (CASES[0], CASES[4], CASES[5], CASES[7]))

    by_case_l[c0]["asr_check"] = {"same_target": False}
    by_case_r[c0]["asr_check"] = {"same_target": 0}
    by_case_l[c4]["asr_check"] = {"same_target": True}
    by_case_r[c4]["asr_check"] = {"same_target": 1}
    by_case_l[c5]["asr_check"] = {"same_target": False}
    by_case_r[c5]["asr_check"] = {"same_target": False}
    by_case_l[c7]["asr_check"] = {"same_target": True, "flags": [False]}
    by_case_r[c7]["asr_check"] = {"same_target": True, "flags": [0]}

    groups = {(g["app"], g["input"]): g for g in compare(left, right)["groups"]}
    assert groups["private_richedit", "asr"]["asr_diagnostic_changes"] == [c0]
    assert groups["private_richedit", "asr"]["left"]["asr_target"] == _target_summary(
        mismatch=1, dispatched=[c0], dispatched_matched=[c0],
    )
    assert groups["private_richedit", "asr"]["right"]["asr_target"] == _target_summary(malformed=1)
    assert groups["private_list", "asr"]["asr_diagnostic_changes"] == [c4]
    assert groups["private_list", "asr"]["left"]["asr_target"] == _target_summary(matched=1, mismatch=1, withheld=[c5])
    assert groups["private_list", "asr"]["right"]["asr_target"] == _target_summary(
        mismatch=1, malformed=1, withheld=[c5],
    )
    assert groups["browser", "asr"]["asr_diagnostic_changes"] == [c7]


def test_older_streaming_and_keyboard_only_report_compatibility():
    # Older stream report without asr_mode, hud, or asr_check.
    older = _run()
    res_old = compare(older, copy.deepcopy(older))
    asr_groups = [g for g in res_old["groups"] if g["input"] == "asr"]
    assert asr_groups
    for g in asr_groups:
        assert "whisper_upload" not in g
        assert g["source_pcm_matched"] == g["attempts"]
        assert g["left"]["asr_target"]["absent"] == g["attempts"]
        assert g["right"]["asr_target"]["absent"] == g["attempts"]

    # Keyboard-only report omits all ASR diagnostic fields.
    kb = _run()
    kb["trials"] = [r for r in kb["trials"] if r["input"] == "keyboard"]
    kb["planned"] = len(kb["trials"])
    kb["summary"] = summarize(kb["trials"])
    res_kb = compare(kb, copy.deepcopy(kb))
    assert res_kb["groups"]
    for g in res_kb["groups"]:
        assert g["input"] == "keyboard"
        assert not ({"source_pcm_matched", "whisper_upload", "asr_diagnostic_changes"} & g.keys())
        assert "asr_target" not in g["left"] and "asr_target" not in g["right"]


def test_checked_in_hud_whisper_edits_pair_reports_upload_equality_with_changed_diagnostic():
    left, right = _record("isolated-hud-edits-a-local"), _record("isolated-hud-edits-b-local")
    result = compare(left, right)
    asr = next(g for g in result["groups"] if g["input"] == "asr")
    assert asr["source_pcm_matched"] == 18
    assert asr["whisper_upload"] == {"matched": 18, "different": [], "unavailable": []}
    assert asr["asr_diagnostic_changes"] == ["notepad-digits"]
    assert asr["both"] == 0 and asr["neither"] == 18
    assert asr["left"]["asr_target"]["mismatch_dispatched"] == []
    assert asr["right"]["asr_target"]["mismatch_dispatched"] == []


@pytest.mark.parametrize("round_name", ["a", "b"])
def test_hud_editor_pairs_preserve_the_speech_review_and_verify_both_local_steps(round_name):
    from collections import Counter

    reports = [_record(f"isolated-hud-edits-{round_name}-{arm}") for arm in ("local", "shortcuts")]
    baseline, shortcuts = reports
    result = compare(baseline, shortcuts)
    assert result["comparison"] == "shortcuts" and result["paired"] == 36
    assert baseline["setup"] == shortcuts["setup"] and baseline["revision"].startswith("2e0d527")
    assert baseline["setup"]["arm_order"][0] == ("local" if round_name == "a" else "shortcuts")
    groups = {item["input"]: item for item in result["groups"]}
    assert groups["keyboard"]["both"] == 10 and len(groups["keyboard"]["right_only"]) == 8
    assert groups["asr"]["neither"] == 18 and not groups["asr"]["asr_diagnostic_changes"]
    for run in reports:
        assert run["hud"] and run["asr_mode"] == "whisper" and run["local_controls"]
        rows = run["trials"]
        assert all(r["hud"]["submitted"] and not any(r[k] for k in (
            "extra_inputs", "missed_stops", "takeovers", "failed_inputs", "model_false_done", "client_false_done"
        )) for r in rows)
        speech = [r for r in rows if r["input"] == "asr"]
        assert all(not r["dispatches"] and r["verification"] == "unchanged" and r["hud"]["draft_matches"] for r in speech)
        assert Counter(r["error_code"] or r["review"] for r in speech) == {
            "voice_text": 9, "dictation_destination": 6, "dictation_ambiguous": 2, "voice_replace": 1,
        }
        typed = [r for r in rows if r["input"] == "keyboard"]
        for row in typed:
            single = row["case"] in groups["keyboard"]["right_only"]
            assert row["proposal_seen"] is (run is baseline)
            if single and run is baseline:
                assert row["error_code"] == "step_abstained" and not row["dispatches"]
            else:
                assert row["passed"] and row["entry_verification"] == "matched"
                assert row["dispatches"] == (["type"] if single else ["key", "type"])
                assert row["observations"] == len(row["dispatches"])
                assert bool(row.get("shortcut_selected")) is (run is shortcuts)
