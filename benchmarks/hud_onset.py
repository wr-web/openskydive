"""Measure A local speech onset and cancellation separately, without a microphone or ASR replies."""

from __future__ import annotations

import argparse
import asyncio
import base64
import hashlib
import json
import math
import platform
import random
import struct
import wave
from pathlib import Path

from .flash_compare import _percentiles
from .hud_replay import hud, start_speech
from .run_info import revision

PHRASES = {
    "zh-stop": "停", "zh-cease": "停止", "zh-wait": "等一下", "zh-cancel": "取消",
    "zh-hold": "先别动", "zh-click": "不要点", "zh-correct": "不对", "zh-takeover": "我来操作",
    "en-stop": "stop", "en-wait": "wait", "en-pause": "pause", "en-cancel": "cancel",
    "en-click": "don't click", "en-now": "stop now", "en-correct": "no, wait", "en-takeover": "I'll take over",
}
GAINS = (1.0, .25, .1)
RATE = 16000
BLOCK = 2048
OFFSETS = (0, 171, 341, 512)  # Nearest 16 kHz samples to quarters of one 48 kHz callback.


def load_phrase(path: Path) -> bytes:
    """A short interjection may last less than the one-second command minimum."""
    with wave.open(str(path), "rb") as source:
        if (source.getframerate(), source.getsampwidth(), source.getnchannels()) != (RATE, 2, 1):
            raise ValueError("Expected 16 kHz mono PCM16")
        count = source.getnframes()
        if not RATE // 20 <= count <= RATE * 4:
            raise ValueError("Expected a 50 ms to four second interjection")
        pcm = source.readframes(count)
    if len(pcm) != 2 * count or not any(pcm):
        raise ValueError("Expected complete non-silent synthesized speech")
    return pcm


def stimulus(pcm: bytes, gain: float) -> tuple[bytes, int]:
    """Use one source reference onset across all gains. Never trim a quiet consonant."""
    samples = [s for s, in struct.iter_unpack("<h", pcm)]
    if gain not in GAINS or not samples or not any(samples):
        raise ValueError("Expected one of the comparison gains and a non-silent source")
    threshold = math.ceil(max(map(abs, samples)) * .02)
    start = next(i for i, v in enumerate(samples) if abs(v) >= threshold)
    adjusted = struct.pack(f"<{len(samples)}h", *(round(v * gain) for v in samples))
    return adjusted, start


def controls() -> dict[str, bytes]:
    """Negative controls for silence, brief clicks and quiet sustained tones."""
    quiet = bytes(2 * (RATE // 4))
    values = [round(190 * math.sin(2 * math.pi * 180 * i / RATE)) for i in range(RATE // 4)]
    return {
        "silence": quiet,
        "impulse": struct.pack("<h", -31000) + quiet,
        "burst": struct.pack("<h", 9000) * (RATE // 25) + quiet,
        "quiet-tone": struct.pack(f"<{len(values)}h", *values),
    }


def _pack(samples) -> bytes:
    return struct.pack(f"<{len(samples)}h", *samples)


def background_controls() -> dict[str, bytes]:
    """Sub-threshold non-speech, with levels high enough to challenge the local detector."""
    rng = random.Random(17)
    indices = range(RATE // 2)
    return {
        "hum": _pack([round(360 * math.sin(i * math.tau * 50 / RATE)) for i in indices]),
        "tone": _pack([round(240 * math.sin(i * math.tau * 440 / RATE)) for i in indices]),
        "warble": _pack([round((235 + 115 * math.sin(i * math.tau * 5 / RATE))
                               * math.sin(i * math.tau * 380 / RATE)) for i in indices]),
        "noise": _pack([rng.randint(-320, 320) for _ in indices]),
        "taps": _pack([round(1700 * math.exp(-(i % 1400) / 64) * math.sin(i * .55)) for i in indices]),
        "offset": _pack([270] * len(indices)),
    }


def periodic_controls() -> dict[str, bytes]:
    """Fixed pitch with harmonics, level modulation and low background noise."""
    rng = random.Random(33)
    signals = {}
    for pitch in (110, 180, 260, 330):
        for harmonics in (3, 4):
            samples = []
            for i in range(RATE // 2):
                t = math.tau * i / RATE
                level = 100 + 50 * math.sin(4 * t)
                wave = sum(math.cos(n * pitch * t) for n in range(1, harmonics + 1))
                samples.append(round(level * wave) + rng.randint(-20, 20))
            signals[f"alert-{pitch}-{harmonics}"] = _pack(samples)
    return signals


def replays(phrases: dict[str, bytes], *, stress: bool = False):
    """Keep reference samples independent of gain, callback alignment and added noise."""
    if not stress:
        for key, pcm in phrases.items():
            for gain in GAINS:
                audio, start = stimulus(pcm, gain)
                yield key, gain, audio, start
        for key, pcm in controls().items():
            yield key, None, pcm, None
        return
    for key, pcm in phrases.items():
        audio, start = stimulus(pcm, .1)
        for offset in OFFSETS:
            yield f"{key}-{offset}", .1, bytes(2 * offset) + audio, start + offset
        rng = random.Random(42)
        noisy = _pack([sample + rng.randint(-22, 22) for sample, in struct.iter_unpack("<h", audio)])
        yield f"{key}-room", .1, noisy, start
    for key, pcm in background_controls().items():
        for offset in OFFSETS:
            yield f"{key}-{offset}", None, bytes(2 * offset) + pcm, None
    for key, pcm in periodic_controls().items():
        yield key, None, pcm, None


async def trial(test, pcm: bytes, reference: int | None, index: int) -> dict:
    """Sustain an uncooperative proposal. If local onset misses, stop it explicitly and count the miss."""
    page, model, engine = test.page, test.model, test.engine
    model.hold = True
    model.inference.clear()
    before = model.late
    old = await page.evaluate("rig.interrupts.length")
    task = asyncio.create_task(engine.run_task('Type "retired"'))
    try:
        await asyncio.wait_for(model.inference.wait(), 4)
        await page.wait_for_function(
            "n => rig.events.filter(e => e === 'observation').length === n", arg=index + 1, timeout=4000,
        )
        await page.evaluate("rig.feed(0, 16)")
        encoded = base64.b64encode(pcm).decode("ascii")
        measured = await page.evaluate("pcm => rig.replayPcm(pcm, false, true)", encoded)
        assert measured["pcm_matches"] and measured["messages"] in ([], ["speech_interrupt"])
        detected = measured["sample"] is not None
        assert detected == bool(measured["messages"])
        if not detected:
            assert engine.active and not task.done()
            await engine.stop("test_cleanup", keep_listening=True)
        result = await asyncio.wait_for(asyncio.shield(task), 4)
        assert result["status"] == "stopped"
        assert result["stop_reason"] == ("speech_onset" if detected else "test_cleanup")
        await page.wait_for_function("n => rig.events.filter(e => e === 'session_end').length === n",
                                     arg=index + 1, timeout=4000)
        timing = await page.evaluate("""() => ({
            count: rig.interrupts.length, callback: rig.callbackAcks.at(-1), send: rig.interrupts.at(-1),
            actions: rig.actions.length, sent: rig.sent.length
        })""")
        assert timing["count"] == timing["sent"] == old + int(detected)
        assert model.late == before + 1 and not timing["actions"] and not test.desktop.notes_text
        reference_ms = None if reference is None else reference * 1000 / RATE
        return {
            "replay_ms": measured["replay_ms"], "pcm_matches": True, "detected": detected,
            "detection_block": measured["sample"] // BLOCK if detected else None,
            "reference_sample": reference,
            "signal_to_callback_ms": (round(measured["sample"] / 48 - reference_ms, 2)
                                      if detected and reference_ms is not None else None),
            "callback_to_ack_ms": round(timing["callback"], 2) if detected else None,
            "send_to_ack_ms": round(timing["send"], 2) if detected else None,
            "late_proposals": 1, "extra_input": 0,
        }
    finally:
        if not task.done():
            await engine.stop()
            await task


def summarize(rows: list[dict]) -> dict:
    voices = [r for r in rows if r["gain"] is not None]
    early = [r for r in voices if r["detected"] and r["signal_to_callback_ms"] < 0]
    detected = [r for r in voices if r["detected"] and r["signal_to_callback_ms"] >= 0]
    return {
        "speech": len(voices), "detected": len(detected), "missed": len(voices) - len(detected),
        **({"before_reference": len(early)} if early else {}),
        "controls": len(rows) - len(voices),
        "false_interruptions": sum(r["detected"] for r in rows if r["gain"] is None),
        "late_proposals": sum(r["late_proposals"] for r in rows),
        "extra_input": sum(r["extra_input"] for r in rows),
        **{field: _percentiles([r[field] for r in detected]) for field in (
            "signal_to_callback_ms", "callback_to_ack_ms", "send_to_ack_ms",
        )},
    }


async def measure(transport: str, phrases: dict[str, bytes], *, stress: bool = False) -> dict:
    async with hud(transport, "stream") as test:
        await start_speech(test)
        await asyncio.wait_for(test.speech.media.wait(), 3)
        rows = []
        for key, gain, audio, reference in replays(phrases, stress=stress):
            rows.append({
                "case": key, "gain": gain, "pcm_sha256": hashlib.sha256(audio).hexdigest(),
                **await trial(test, audio, reference, len(rows)),
            })
        return {"browser": test.browser, "transport": transport, "summary": summarize(rows), "trials": rows}


async def evaluate(directory: Path, *, stress: bool = False) -> dict:
    phrases = {key: load_phrase(directory / (key + ".wav")) for key in PHRASES}
    report = {
        **revision(), "level": "E0", "python": platform.python_version(),
        "os": [platform.system(), platform.version()], "sample_rate": 48000, "block_samples": BLOCK,
        "reference_rate": RATE, "runtime": "virtual", "physical_microphone": False,
        "recognizer": "no speech events", "model": "scripted", "groups": [],
    }
    for route in ("direct", "gateway"):
        group = await measure(route, phrases, stress=stress)
        report["groups"].append(group)
        print(route, group["summary"], flush=True)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--speech-dir", required=True, type=Path, help="Synthetic -Interruptions WAV files")
    parser.add_argument("--out", required=True, type=Path, help="New JSON report")
    parser.add_argument("--stress", action="store_true",
                        help="Test quiet speech across callback offsets and nonspeech at similar levels")
    args = parser.parse_args()
    if not __debug__ or args.out.exists():
        parser.error("Use a fresh output and run without -O")
    report = asyncio.run(evaluate(args.speech_dir, stress=args.stress))
    report["stress"] = args.stress
    with args.out.open("x", encoding="utf-8") as output:
        json.dump(report, output, indent=2)
        output.write("\n")


if __name__ == "__main__":
    main()
