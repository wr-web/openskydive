"""Onset evaluation uses complete local PCM and never scores forced cleanup as a hit."""

import math
import struct
import wave

import pytest

from benchmarks.hud_onset import (
    GAINS, OFFSETS, PHRASES, RATE, background_controls, controls, load_phrase, periodic_controls, replays, stimulus,
    summarize,
)


def _wav(path, pcm, rate=16000):
    with wave.open(str(path), "wb") as out:
        out.setparams((1, 2, rate, 0, "NONE", "NONE"))
        out.writeframes(pcm)


def test_short_utterance_has_one_gain_independent_origin_and_unchanged_duration(tmp_path):
    path = tmp_path / "example.wav"
    pcm = bytes(220) + struct.pack("<hhhh", 1, -620, 660, -32768) + bytes(2100)
    _wav(path, pcm)
    assert load_phrase(path) == pcm
    assert {stimulus(pcm, gain)[1] for gain in GAINS} == {112}
    assert stimulus(pcm, 1)[0] == pcm
    scaled = stimulus(pcm, .25)[0]
    assert len(scaled) == len(pcm) and struct.unpack_from("<h", scaled, 226)[0] == -8192
    assert len(PHRASES) == 16 and not PHRASES.keys() & controls().keys()


@pytest.mark.parametrize("rate,count,silent,truncate", [
    (48000, 3200, False, False), (16000, 2200, True, False), (16000, 16, False, False),
    (16000, 65000, False, False), (16000, 2000, False, True),
])
def test_invalid_start_samples_never_reach_the_player(tmp_path, rate, count, silent, truncate):
    path = tmp_path / "invalid.wav"
    _wav(path, (b"\0\0" if silent else b"\1\0") * count, rate)
    if truncate:
        path.write_bytes(path.read_bytes()[:-2])
    with pytest.raises(ValueError):
        load_phrase(path)


@pytest.mark.parametrize("gain", [0, .5, 2, math.nan, math.inf])
def test_only_fixed_attenuations_are_replayed(gain):
    with pytest.raises(ValueError):
        stimulus(bytes([1, 2]), gain)


def test_missed_and_false_interruptions_are_reported_outside_the_latency_distribution():
    def row(gain, detected):
        return dict(gain=gain, detected=detected, late_proposals=1, extra_input=0,
                    signal_to_callback_ms=154 if detected and gain else None,
                    callback_to_ack_ms=1.5 if detected else None, send_to_ack_ms=1.1 if detected else None)

    result = summarize([row(1, True), row(.25, False), row(None, True), row(None, False)])
    assert result["missed"] == result["false_interruptions"] == 1
    assert result["detected"] == result["signal_to_callback_ms"]["n"] == result["callback_to_ack_ms"]["n"] == 1
    assert result["controls"] == result["speech"] == 2
    assert summarize([row(.1, False)])["callback_to_ack_ms"]["p95"] is None
    triggered = row(.1, True)
    triggered["signal_to_callback_ms"] = -10
    result = summarize([triggered])
    assert result["missed"] == result["before_reference"] == 1 and not result["detected"]
    assert not result["signal_to_callback_ms"]["n"]


def test_quiet_speech_challenges_keep_reference_time_and_change_only_alignment_or_background():
    pcm = bytes(366) + struct.pack("<4h", -23000, 0, 28000, 40) * 2800
    phrases = {"quiet": pcm}
    standard = list(replays(phrases))
    assert len(standard) == 3 + len(controls())
    assert [(key, gain) for key, gain, _, _ in standard] == [
        ("quiet", g) for g in GAINS
    ] + [(key, None) for key in controls()]
    assert not any(key.startswith("alert-") for key, _, _, _ in standard)
    scaled, start = stimulus(pcm, .1)
    rows = list(replays(phrases, stress=True))
    assert rows == list(replays(phrases, stress=True))
    assert len(rows) == len({r[0] for r in rows}) == 5 + 4 * len(background_controls()) + len(periodic_controls())
    alerts = periodic_controls()
    assert len(alerts) == len(set(alerts.values())) == 8
    assert set(alerts) == {f"alert-{p}-{h}" for p in (110, 180, 260, 330) for h in (3, 4)}
    assert {key: audio for key, _, audio, _ in rows if key.startswith("alert-")} == alerts
    assert alerts == periodic_controls()
    for key, audio in alerts.items():
        assert len(audio) == RATE and any(audio)
        samples = [s for s, in struct.iter_unpack("<h", audio)]
        assert len(samples) == RATE // 2
        assert max(abs(s) for s in samples) < 1000
    for (key, gain, data, reference), offset in zip(rows, OFFSETS):
        assert key == f"quiet-{offset}" and gain == .1
        assert data == bytes(2 * offset) + scaled and reference == start + offset
    key, gain, noisy, reference = rows[4]
    assert key == "quiet-room" and reference == start and gain == .1 and noisy != scaled
    assert len(noisy) == len(scaled)
    assert max(abs(a - b) for (a,), (b,) in zip(struct.iter_unpack("<h", noisy), struct.iter_unpack("<h", scaled))) == 22
    bg = background_controls()
    bg_rows = rows[5:5 + 4 * len(bg)]
    assert [(key, data) for key, _, data, _ in bg_rows] == [
        (f"{k}-{o}", bytes(2 * o) + v) for k, v in bg.items() for o in OFFSETS
    ]
    assert all(gain is reference is None and len(data) >= RATE for _, gain, data, reference in rows[5:])
    summary = summarize([
        dict(gain=.1, detected=True, late_proposals=1, extra_input=0,
             signal_to_callback_ms=80, callback_to_ack_ms=1.2, send_to_ack_ms=0.9),
        *[
            dict(gain=None, detected=(key == "alert-110-3"), late_proposals=1, extra_input=0,
                 signal_to_callback_ms=None, callback_to_ack_ms=1.0 if key == "alert-110-3" else None,
                 send_to_ack_ms=0.7 if key == "alert-110-3" else None)
            for key in alerts
        ],
    ])
    assert summary["speech"] == summary["detected"] == 1 and not summary["missed"]
    assert summary["controls"] == len(alerts) and summary["false_interruptions"] == 1
    assert summary["signal_to_callback_ms"]["n"] == summary["callback_to_ack_ms"]["n"] == 1
    assert summary["send_to_ack_ms"]["n"] == 1


def _record(name):
    import json
    from pathlib import Path

    path = Path(__file__).parents[1] / "benchmarks" / f"2026-12-23-onset-{name}.json"
    report = json.loads(path.read_text(encoding="utf8"))
    assert not report["physical_microphone"] and not report["dirty"] and report["level"] == "E0"
    assert report["sample_rate"] == 3 * report["reference_rate"] == 48000
    assert report["runtime"] == "virtual" and report["recognizer"] == "no speech events"
    stress = name.startswith("offsets-")
    assert report.get("stress", False) == stress
    positives = len(PHRASES) * (len(OFFSETS) + 1 if stress else len(GAINS))
    negatives = len(background_controls()) * len(OFFSETS) if stress else len(controls())
    results = {}
    for group in report["groups"]:
        rows = group["trials"]
        summary = group["summary"]
        assert summary == summarize(rows)
        assert summary["speech"] == positives and summary["controls"] == negatives
        assert summary["late_proposals"] == len(rows) and not summary["extra_input"]
        for r in rows:
            assert r["pcm_matches"] and "text" not in r
            assert r["detected"] == (r["detection_block"] is not None)
            if r["detected"]:
                assert r["callback_to_ack_ms"] >= r["send_to_ack_ms"] >= 0
                if r["gain"] is not None:
                    assert r["signal_to_callback_ms"] == round(r["detection_block"] * report["block_samples"] / 48
                                                              - r["reference_sample"] / 16, 2)
            else:
                assert r["callback_to_ack_ms"] is r["send_to_ack_ms"] is r["signal_to_callback_ms"] is None
            results[group["transport"], r["case"], r["gain"]] = r
    assert len(results) == 2 * (positives + negatives)
    return results


def test_short_utterance_baseline_keeps_every_miss():
    rows = _record("base")
    for route in ("direct", "gateway"):
        assert [sum(rows[route, key, gain]["detected"] for key in PHRASES) for gain in GAINS] == [16, 13, 0]
        assert not any(rows[route, key, None]["detected"] for key in controls())


def test_recorded_offset_baseline_keeps_misses_and_false_interruptions():
    rows = _record("offsets-before")
    for route in ("direct", "gateway"):
        trials = [r for (transport, *_), r in rows.items() if transport == route]
        assert sum(r["detected"] for r in trials if r["gain"] == .1) == 62
        assert sum(r["detected"] for r in trials if r["gain"] is None) == 9
        for key in PHRASES:
            origin = rows[route, key + "-0", .1]["reference_sample"]
            for offset in OFFSETS:
                assert rows[route, f"{key}-{offset}", .1]["reference_sample"] == origin + offset
            assert rows[route, key + "-room", .1]["reference_sample"] == origin


def test_recorded_quiet_interruptions_match_inputs_and_preserve_the_remaining_misses():
    old, new = _record("base"), _record("adaptive")
    assert old.keys() == new.keys()
    for key, r in new.items():
        before = old[key]
        assert (before["pcm_sha256"], before["reference_sample"]) == (r["pcm_sha256"], r["reference_sample"])
        if before["detected"]:
            assert r["detected"] and r["detection_block"] <= before["detection_block"]
    for route in ("direct", "gateway"):
        assert [(key, gain) for key in PHRASES for gain in GAINS if not new[route, key, gain]["detected"]] == [
            ("zh-stop", .1), ("zh-cease", .1), ("en-cancel", .1),
        ]
        assert not any(new[route, key, None]["detected"] for key in controls())


@pytest.mark.parametrize("old,new", [("adaptive", "waveform"), ("offsets-before", "offsets-after")])
def test_waveform_check_preserves_each_prior_hit_and_rejects_background(old, new):
    earlier, later = _record(old), _record(new)
    assert earlier.keys() == later.keys()
    for key, row in later.items():
        before = earlier[key]
        assert before["pcm_sha256"] == row["pcm_sha256"]
        assert before["reference_sample"] == row["reference_sample"]
        if row["gain"] is None:
            assert not row["detected"]
        else:
            assert row["detected"] and row["signal_to_callback_ms"] >= 0
            if before["detected"]:
                assert row["detection_block"] <= before["detection_block"]
