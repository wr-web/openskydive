"""Pair two complete private Windows runs without loading a desktop or an inference provider."""

from __future__ import annotations

import argparse
import json
import math
import re
from collections import defaultdict
from pathlib import Path

from benchmarks.flash_compare import _percentiles

from . import Case, cases_sha256
from .extended import EXTENDED
from .score import summarize

_SURFACES = {
    "notepad": ("private_richedit", "private"),
    "explorer": ("private_list", "private"),
    "browser": ("browser", "browser"),
}
_COUNTERS = ("extra_inputs", "missed_stops", "takeovers", "handoffs", "denied_inputs", "failed_inputs", "blocks")
_SHA256 = re.compile("[0-9a-f]{64}")


def _require(valid: bool, error: str) -> None:
    if not valid:
        raise ValueError(error)


def _validate_row(row: dict, case: Case, local: bool) -> None:
    _require((row["app"], row["runtime"]) == _SURFACES[case.app] and row["local_controls"] is local
             and (not local or case.app != "browser"), "Wrong surface or control mode")
    _require(len(row["size"]) == 2 and all(type(n) is int and n > 0 for n in row["size"]), "Missing frame size")
    if case.app == "browser":
        _require(bool(row["browser"] and row["browser_version"]), "Missing browser version")
    if "editor_setup_ms" in row:
        setup = row["editor_setup_ms"]
        _require(local and case.app == "notepad" and type(setup) in (int, float)
                 and math.isfinite(setup) and setup >= 0, "Invalid private editor startup timing")
    if row["input"] == "asr":
        _require(bool(re.fullmatch("[0-9a-f]{64}", row["pcm_sha256"])), "Missing speech fingerprint")
    for key in _COUNTERS:
        _require(type(row[key]) is int and row[key] >= 0, "Invalid event count")
    _require(isinstance(row["dispatches"], list), "Missing dispatch list")
    for key in ("done_claim", "model_done", "client_done", "passed"):
        _require(type(row[key]) is bool, "Invalid completion flag")
    verdict = row["verification"]
    _require(verdict in {"unknown", "matched", "unchanged", "mismatch"}, "Invalid readback")
    for source in ("", "client_", "model_"):
        claimed = row[f"{source}done" if source else "done_claim"]
        _require(row[source + "false_done"] is (claimed and verdict in {"unchanged", "mismatch"}),
                 "Inconsistent completion claim")
    effect = row["first_effect_ms"]
    _require(effect is None or type(effect) in (int, float) and math.isfinite(effect) and effect >= 0
             and bool(row["dispatches"]), "Invalid effect timing")
    _require(row["passed"] is (row["failure"] is None), "Inconsistent failure")
    if row["passed"]:
        _require(verdict == "matched" and row["status"] == "done" and effect is not None
                 and not any(row[k] for k in _COUNTERS) and len(row["dispatches"]) <= case.input_budget,
                 "Unverified pass")


def _validate_hud(row: dict, mode: str) -> None:
    delivery = row.get("hud")
    _require(isinstance(delivery, dict) and bool(delivery.get("version"))
             and type(delivery.get("submitted")) is bool and "recognition_ms" not in row and "replay_ms" not in row,
             "Missing or inconsistent HUD delivery")
    if not delivery["submitted"]:
        _require(not row["dispatches"] and not row["passed"] and not row["proposal_seen"],
                 "Unexpected action before HUD submission")
    if row["input"] != "asr":
        return
    _require(row.get("finals") == delivery.get("finals"), "Inconsistent HUD final count")
    if not delivery["submitted"]:
        return
    _require(delivery.get("failure") is None and delivery.get("finals") == 1
             and delivery.get("draft_matches") is True, "Invalid submitted draft")
    if mode == "whisper":
        _require(delivery.get("uploads") == 1 and delivery.get("signal_matches") is True
                 and bool(re.fullmatch("[0-9a-f]{64}", delivery.get("uploaded_sha256", ""))),
                 "Invalid HUD file")
    else:
        _require(delivery.get("flushed") is True and delivery.get("pcm_matches") is True, "Invalid HUD stream")


def _index(report: dict) -> dict:
    _require(isinstance(report, dict), "Expected an isolated report")
    local = report["local_controls"]
    forms = report.get("browser_form_checks", False)
    shortcuts = report["local_fast_commands"]
    _require(report["mode"] == "isolated" and report["dirty"] is False and not report.get("aborted")
             and "in_progress" not in report and bool(re.fullmatch("[0-9a-f]{40}", report["revision"])),
             "Expected a clean, completed isolated run")
    _require(type(local) is bool and type(forms) is bool and not (local and forms)
             and report["vision_only"] is not (local or forms) and type(shortcuts) is bool
             and (not shortcuts or local) and report.get("local_macros", False) is shortcuts
             and report.get("windows_uia_actions", False) is shortcuts
             and report["policy"] == "balanced" and report["route"] in {"step", "direct"}, "Unexpected settings")
    rows = report["trials"]
    _require(isinstance(rows, list) and all(isinstance(r, dict) for r in rows), "Expected trial records")
    ids = {r["case"] for r in rows}
    cases = [case for case in EXTENDED if case.id in ids]
    fingerprint = cases_sha256(cases)
    _require(cases and report["cases_sha256"] == fingerprint, "Case definitions have changed")
    sources = {r["input"] for r in rows}
    _require(sources in ({"keyboard"}, {"keyboard", "asr"}), "Invalid input set")
    # Archived reports predate file transcription and always replayed a
    # stream. A complete file and a flushed stream have different clocks.
    audio = report.get("asr_mode", "stream")
    _require(audio in ("stream", "whisper") and ("asr" in sources or "asr_mode" not in report),
             "Invalid speech mode")
    _require("asr_language" not in report or (audio == "whisper" and report["asr_language"] in ("zh", "en")),
             "Invalid file language hint")
    hud = report.get("hud", False)
    _require(type(hud) is bool and (not hud or (
        report.get("physical_microphone") is False and report.get("voice_auto_send") is False
        and report.get("effect_origin") == "submit" and report.get("sample_rate") == 48000
        and report.get("block_samples") == 2048)), "Unexpected HUD configuration")
    indexed = {(r["case"], r["input"]): r for r in rows}
    _require(report["planned"] == len(rows) == len(indexed) and set(indexed) == {
        (case.id, source) for case in cases for source in sources
    }, "Duplicate, incomplete or unknown task")
    for case in cases:
        for source in sources:
            row = indexed[case.id, source]
            _validate_row(row, case, local)
            _require(row.get("browser_form_checks", False) is forms and (not forms or case.app == "browser"),
                     "Wrong form verification mode")
            if forms and row["passed"]:
                effect = "control_verification" if case.initial.checked != case.expected.checked else "entry_verification"
                _require(row.get(effect) == "matched" and row["client_done"], "Missing local form verification")
            _require(("hud" in row) is hud, "Unexpected HUD evidence")
            if hud:
                _validate_hud(row, audio)
            elif source == "asr" and audio == "whisper":
                ms = row.get("recognition_ms")
                _require("replay_ms" not in row and type(ms) in (int, float) and math.isfinite(ms) and ms >= 0,
                         "Invalid file recognition timing")
            if shortcuts:
                _require(type(row.get("shortcut_selected")) is bool, "Missing shortcut attribution")
                if row["shortcut_selected"]:
                    _require(row["proposal_seen"] is False and not row["model_done"]
                             and row["first_proposal"] is None, "Multiple proposal sources")
            else:
                _require("shortcut_selected" not in row, "Unexpected shortcut attribution")
    _require(report["summary"] == summarize(rows), "Inconsistent surface totals")
    return indexed


def _counts(rows: list[dict]) -> dict:
    return {
        "passed": sum(row["passed"] for row in rows),
        "matched": sum(row["verification"] == "matched" for row in rows),
        "mismatch": sum(row["verification"] == "mismatch" for row in rows),
        "unverified": sum(row["verification"] == "unknown" for row in rows),
        "dispatches": sum(len(row["dispatches"]) for row in rows),
        "shortcut_selected": sum(row.get("shortcut_selected", False) for row in rows),
        **{key: sum(row[key] for row in rows) for key in (*_COUNTERS, "false_done", "model_false_done", "client_false_done")},
    }


def _upload_sha256(row: dict) -> str | None:
    delivery = row.get("hud")
    if not isinstance(delivery, dict):
        return None
    if type(delivery.get("uploads")) is not int or delivery["uploads"] != 1:
        return None
    digest = delivery.get("uploaded_sha256")
    return digest if isinstance(digest, str) and _SHA256.fullmatch(digest) else None


def _whisper_upload(pairs: list[tuple[dict, dict]]) -> dict:
    matched = 0
    different = []
    unavailable = []
    for a, b in pairs:
        left_sha, right_sha = _upload_sha256(a), _upload_sha256(b)
        if left_sha is None or right_sha is None:
            unavailable.append(a["case"])
        elif left_sha == right_sha:
            matched += 1
        else:
            different.append(a["case"])
    return {"matched": matched, "different": different, "unavailable": unavailable}


def _target_status(row: dict) -> str:
    if "asr_check" not in row or row["asr_check"] is None:
        return "absent"
    check = row["asr_check"]
    if not isinstance(check, dict):
        return "malformed"
    if "same_target" not in check:
        return "absent"
    same = check["same_target"]
    if type(same) is bool:
        return "matched" if same else "mismatch"
    if same is None:
        return "unknown"
    return "malformed"


def _asr_target(rows: list[dict]) -> dict:
    counts = {"matched": 0, "mismatch": 0, "unknown": 0, "absent": 0, "malformed": 0}
    mismatch_dispatched = []
    mismatch_dispatched_matched = []
    mismatch_withheld = []
    for row in rows:
        status = _target_status(row)
        counts[status] += 1
        if status == "mismatch":
            if row["dispatches"]:
                mismatch_dispatched.append(row["case"])
                if row["verification"] == "matched":
                    mismatch_dispatched_matched.append(row["case"])
            else:
                mismatch_withheld.append(row["case"])
    return {
        **counts,
        "mismatch_dispatched": mismatch_dispatched,
        "mismatch_dispatched_matched": mismatch_dispatched_matched,
        "mismatch_withheld": mismatch_withheld,
    }


def _typed_equal(left, right) -> bool:
    if type(left) is not type(right):
        return False
    if isinstance(left, dict):
        return left.keys() == right.keys() and all(_typed_equal(left[k], right[k]) for k in left)
    if isinstance(left, list):
        return len(left) == len(right) and all(_typed_equal(x, y) for x, y in zip(left, right))
    return left == right


def _paired(pairs: list[tuple[dict, dict]], *, asr_mode: str = "stream") -> dict:
    both = [(a, b) for a, b in pairs if a["passed"] and b["passed"]]
    is_asr = pairs[0][0]["input"] == "asr"
    left_rows = [a for a, _ in pairs]
    right_rows = [b for _, b in pairs]
    return {
        "attempts": len(pairs),
        "left": {**_counts(left_rows), **({"asr_target": _asr_target(left_rows)} if is_asr else {})},
        "right": {**_counts(right_rows), **({"asr_target": _asr_target(right_rows)} if is_asr else {})},
        "both": len(both),
        "left_only": [a["case"] for a, b in pairs if a["passed"] and not b["passed"]],
        "right_only": [b["case"] for a, b in pairs if b["passed"] and not a["passed"]],
        "neither": sum(not a["passed"] and not b["passed"] for a, b in pairs),
        **({
            "source_pcm_matched": len(pairs),
            "asr_diagnostic_changes": [
                a["case"] for a, b in pairs if not _typed_equal(a.get("asr_check"), b.get("asr_check"))
            ],
            **({"whisper_upload": _whisper_upload(pairs)} if asr_mode == "whisper" else {}),
        } if is_asr else {}),
        "both_first_effect_ms": {
            "left": _percentiles([a["first_effect_ms"] for a, _ in both]),
            "right": _percentiles([b["first_effect_ms"] for _, b in both]),
            "right_minus_left": _percentiles([
                round(b["first_effect_ms"] - a["first_effect_ms"], 2) for a, b in both
            ]),
        },
    }


def compare(left: dict, right: dict) -> dict:
    """Pair a vision run with local controls or compare the same arm across revisions."""
    baseline, candidate = _index(left), _index(right)
    _require(left.get("hud", False) == right.get("hud", False), "Different HUD paths")
    _require(left.get("asr_mode", "stream") == right.get("asr_mode", "stream"), "Different speech modes")
    _require(left.get("asr_language") == right.get("asr_language"), "Different file language hints")
    for key in ("os", "python", "route", "max_steps"):
        _require(left[key] == right[key], "Inconsistent environment or route")
    if left["route"] == "direct":
        _require(left["direct_model_sha256"] == right["direct_model_sha256"]
                 and bool(re.fullmatch("[0-9a-f]{64}", left["direct_model_sha256"])), "Different direct models")
    controls = left["local_controls"] != right["local_controls"]
    forms = left.get("browser_form_checks", False) != right.get("browser_form_checks", False)
    shortcuts = left["local_fast_commands"] != right["local_fast_commands"]
    if forms:
        _require(not controls and right.get("browser_form_checks") and left["revision"] == right["revision"],
                 "Compare vision first and form checks second at one revision")
    if shortcuts:
        _require(not controls and right["local_fast_commands"] and left["revision"] == right["revision"],
                 "Compare assisted controls first and shortcuts second at one revision")
    if controls:
        _require(right["local_controls"] and left["revision"] == right["revision"],
                 "Compare vision first and controls second at one revision")
        # Browser fixtures never expose UIA. Explicitly account for them in the output.
        retained = {k: r for k, r in baseline.items() if r["runtime"] == "private"}
    else:
        retained = baseline
    _require(retained.keys() == candidate.keys(), "Unpaired tasks or inputs")
    groups = defaultdict(list)
    for key in sorted(retained):
        a, b = retained[key], candidate[key]
        if not controls:
            _require(("editor_setup_ms" in a) == ("editor_setup_ms" in b), "Different editor startup profiles")
        for field in ("size", "browser", "browser_version", "pcm_sha256"):
            _require(a.get(field) == b.get(field), "Mismatched frame, browser or speech sample")
        if left.get("hud"):
            _require(a["hud"]["version"] == b["hud"]["version"], "Different HUD browsers")
        groups[a["app"], a["input"]].append((a, b))
    return {
        "comparison": "forms" if forms else "controls" if controls else "shortcuts" if shortcuts else "repeat",
        "revisions": [r["revision"] for r in (left, right)],
        "local_controls": [r["local_controls"] for r in (left, right)],
        "local_fast_commands": [r["local_fast_commands"] for r in (left, right)],
        **({"browser_form_checks": [r.get("browser_form_checks", False) for r in (left, right)]}
           if right.get("browser_form_checks") else {}),
        "route": left["route"], "mode": "isolated",
        **({"hud": True, "effect_origin": "submit"} if left.get("hud") else {}),
        "excluded_browser_trials": len(baseline) - len(retained),
        "paired": len(retained),
        "groups": [
            {"app": app, "input": source, **_paired(pairs, asr_mode=left.get("asr_mode", "stream"))}
            for (app, source), pairs in sorted(groups.items())
        ],
    }


def main(argv=None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("left", type=Path)
    parser.add_argument("right", type=Path)
    args = parser.parse_args(argv)
    try:
        result = compare(*(json.loads(p.read_text("utf-8")) for p in (args.left, args.right)))
    except (OSError, KeyError, TypeError, ValueError, OverflowError, RecursionError):
        parser.error("Invalid or incomparable reports. Check the isolated run requirements.")
    print(json.dumps(result, allow_nan=False, indent=2))


if __name__ == "__main__":
    main()
