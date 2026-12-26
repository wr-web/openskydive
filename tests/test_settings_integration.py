"""End-to-end settings checks in the same isolated browser as the HUD."""

import asyncio
import json
import os
import re
from urllib.parse import urlsplit

import aiohttp
import pytest
from aiohttp import web

from benchmarks.hud_replay import isolated_renderer
from openskydive.backends.virtual import VirtualRuntime
from openskydive.client.asr import selects_local_asr
from openskydive.config import Settings, load_settings, save_settings
from openskydive.routing import resolve_connection
from openskydive.server import create_app
from openskydive.store import Store

pytestmark = pytest.mark.skipif(os.getenv("OPENSKYDIVE_TEST_HUD") != "1", reason="Requires built pages and Playwright")


def test_catalog_changes_with_draft_without_sending_media_or_saving():
    async def scenario():
        settings = Settings(model="first", base_url="http://localhost:8122/v1", voice_input="off")
        app = create_app(settings, runtime=VirtualRuntime(), store=Store(":memory:"), persist_settings=False)
        requests = []

        async def catalog(request):
            requests.append((request.method, request.path, await request.read()))
            return web.json_response({"data": [
                {"id": "first", "architecture": {"input_modalities": ["text"]}},
                {"id": "second", "architecture": {"input_modalities": ["text", "image"]}},
            ]})

        app.router.add_get("/v1/models", catalog)
        async with isolated_renderer(app, "settings", 860, 685) as (page, _):
            await page.get_by_label("API address", exact=True).fill(await page.evaluate("location.origin + '/v1'"))
            await page.get_by_role("button", name="Check connection").click()
            await page.get_by_text("The selected model doesn't list image input", exact=False).wait_for()
            await page.get_by_label("Vision model", exact=True).select_option("second")
            await page.get_by_text("The catalog says it accepts images", exact=False).wait_for()
            assert "This model hasn't been tried yet" in await page.locator(".test").first.inner_text()
            await page.get_by_text("Connection and output", exact=True).wait_for()
            await page.get_by_text("Action output", exact=False).wait_for()
            await page.get_by_text("Advanced settings", exact=True).click()
            assert not await page.get_by_text("Connection and output", exact=True).is_visible()
            assert requests == [("GET", "/v1/models", b"")]
            assert settings.model == "first" and settings.base_url == "http://localhost:8122/v1"
            assert await page.evaluate("rig.mediaRequests") == 0

    asyncio.run(scenario())


_INITIAL_VISION = "http://127.0.0.1:18081/v1"
_INITIAL_STT = "http://127.0.0.1:18181/v1"
_FIXED_STT = "http://127.0.0.1:18281/v1"
_RETURN_VISION = "http://127.0.0.1:18082/v1"
_STEP_GW = "ws://127.0.0.1:18780/gateway/v1/ws"
_LIVE_GW = "ws://127.0.0.1:17880/gateway/v1/ws"


def _isolate_env(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENSKYDIVE_HOME", str(tmp_path))
    for name in ("OPENAI_API_KEY", "OPENSKYDIVE_L2_API_KEY", "OPENSKYDIVE_GROUNDER_API_KEY"):
        monkeypatch.delenv(name, raising=False)


def _direct_settings(*, voice_input="whisper", stt_base_url=_INITIAL_STT, stt_api_key="stt-test-key", api_key="direct-test-key"):
    settings = Settings(
        provider="openai", base_url=_INITIAL_VISION, model="vision-a", api_key=api_key,
        voice_input=voice_input, stt_base_url=stt_base_url if voice_input != "off" else "",
        stt_api_key=stt_api_key if voice_input != "off" else "", stt_model="whisper-1", policy="strict",
    )
    source = save_settings(settings)
    return settings, source, source.read_bytes()


def _fake_local_asr(monkeypatch):
    """Replace LocalASR so tests never spawn a worker process or download models."""
    record = {"configured": [], "downloads": 0, "instance": None}

    class FakeLocalASR:
        def __init__(self):
            self.enabled, self.state, self.reason = False, "disabled", ""
            record["instance"] = self

        def status(self):
            return {"enabled": self.enabled, "state": self.state, "reason": self.reason}

        async def configure(self, enabled):
            record["configured"].append(enabled)
            self.enabled = enabled
            self.state, self.reason = ("failed", "models") if enabled else ("disabled", "")

        async def download(self):
            if not self.enabled or self.state != "failed" or self.reason not in {"models", "download"}:
                return False
            record["downloads"] += 1
            self.state, self.reason = "downloading", ""
            return True

        async def connect(self, *, test=False):
            raise AssertionError("Unexpected local ASR connection")

    monkeypatch.setattr("openskydive.server.LocalASR", FakeLocalASR)
    return record


def _fake_provider_checks(monkeypatch, models, try_result):
    provider_calls = []

    async def fake_probe(*, provider, base_url, api_key="", timeout=12.0):
        provider_calls.append(("probe", provider, base_url, api_key))
        return {"ok": True, "status": 200, "latency_ms": 1.0, "models": models, "advertised": {}}

    async def fake_try(probe, *, timeout=60.0):
        provider_calls.append(("try", probe.provider, probe.effective_base_url, probe.effective_api_key, probe.effective_model))
        return {"model": probe.effective_model, "latency_ms": 2.0, **try_result}

    monkeypatch.setattr("openskydive.providers.catalog.probe_provider", fake_probe)
    monkeypatch.setattr("openskydive.providers.check.try_model", fake_try)
    return provider_calls


def _observe_mutations(app):
    calls = []

    @web.middleware
    async def record(request, handler):
        if request.method == "GET":
            return await handler(request)
        body = (await request.json() if request.content_type == "application/json" and request.can_read_body else None)
        response = await handler(request)
        calls.append((request.method, request.path, response.status, body))
        return response

    app.middlewares.append(record)
    return calls


def _assert_no_secrets(calls, forbidden, excluded_keys=()):
    for _, _, _, body in calls:
        assert not (set(excluded_keys) & (body or {}).keys())
        dumped = json.dumps(body)
        for secret in forbidden:
            assert secret not in dumped


async def _destination(page):
    return (await page.locator(".privacy-strip").inner_text()).strip()


async def _has_saved_key(page, label_prefix):
    label = page.locator("label.field").filter(
        has=page.locator("input[type='password']"),
        has_text=re.compile(rf"^{re.escape(label_prefix)}(?:Saved)?\s*$"),
    )
    assert await label.count() == 1
    return await label.locator("small", has_text="Saved").count() == 1


async def _assert_no_activity(page, sockets):
    assert not sockets
    assert await page.evaluate("rig.mediaRequests") == 0
    assert await page.evaluate("rig.actions.length") == 0
    assert await page.evaluate("rig.sent.length") == 0


async def _ensure_advanced_open(page):
    details = page.locator("details.advanced-quiet").filter(has_text="Advanced settings")
    if await details.get_attribute("open") is None:
        await details.locator("summary").click()


def test_save_and_reload_a_step_b_continuous_and_back_to_a_direct(tmp_path, monkeypatch):
    _isolate_env(tmp_path, monkeypatch)
    asr = _fake_local_asr(monkeypatch)
    provider_calls = _fake_provider_checks(monkeypatch, ["vision-return"], {"ok": True})
    settings, source, initial_bytes = _direct_settings()

    expected_initial_dest = "Data destination: Screen → 127.0.0.1:18081 · Voice → 127.0.0.1:18181"
    expected_step_dest = "Data destination: Screen → Local gateway · Voice → Local gateway"
    expected_live_dest = "Data destination: Screen → Local full-duplex service · Voice → Local full-duplex service"
    expected_return_dest = "Data destination: Screen → 127.0.0.1:18082 · Voice → 127.0.0.1:18281"

    async def scenario():
        app = create_app(settings, runtime=VirtualRuntime(), store=Store(":memory:"))
        calls = _observe_mutations(app)
        sockets = []
        async with isolated_renderer(app, "settings", 920, 740) as (page, _):
            page.on("websocket", sockets.append)
            save_btn = page.get_by_role("button", name="Save and apply", exact=True)
            check_save_btn = page.get_by_role("button", name="Check and save", exact=True)
            saved_notice = page.locator("footer").get_by_text("Settings saved and applied", exact=True)
            local_option = page.get_by_role("group", name="Local option")
            local_runtime = page.get_by_role("group", name="Local runtime")
            safeguards = page.get_by_label("Safeguards")
            voice = page.get_by_label("Voice input", exact=True)

            await save_btn.wait_for()
            assert await _destination(page) == expected_initial_dest
            assert await _has_saved_key(page, "API key")
            assert await _has_saved_key(page, "Transcription API key")

            # Unsaved edits across controls and modes must not patch, check, connect, capture, save or alter permissions.
            await safeguards.select_option("permissive")
            await page.get_by_label(re.compile(r"^API key")).fill("discarded-direct-key")
            await local_runtime.get_by_role("button", name="Local gateway", exact=True).click()
            await page.get_by_label(re.compile(r"^Gateway token")).fill("discarded-step-token")
            assert not calls and not provider_calls and asr["configured"] == [False] and asr["downloads"] == 0
            assert source.read_bytes() == initial_bytes and settings.policy == "strict"
            assert resolve_connection(settings) == resolve_connection(load_settings())
            assert (resolve_connection(settings).architecture, resolve_connection(settings).voice) == ("A", "whisper")
            await _assert_no_activity(page, sockets)

            await page.get_by_role("button", name="Discard changes", exact=True).click()
            assert await safeguards.input_value() == ""
            assert await page.get_by_role("group", name="Permissions").get_by_role("button", name="Ask me more often").get_attribute("aria-pressed") == "true"
            assert await _destination(page) == expected_initial_dest

            # A Step with gateway ASR: saved direct keys and discarded draft keys must stay off the wire.
            await local_runtime.get_by_role("button", name="Local gateway", exact=True).click()
            await page.get_by_label("Gateway address", exact=True).fill(_STEP_GW)
            await page.get_by_label(re.compile(r"^Gateway token")).fill("step-test-token")
            await voice.select_option("gateway")
            assert await _destination(page) == expected_step_dest
            assert not calls and not provider_calls and source.read_bytes() == initial_bytes

            await save_btn.click()
            await saved_notice.wait_for()
            assert [(m, p, s) for m, p, s, _ in calls] == [("PUT", "/api/settings", 200)]
            assert not provider_calls and asr["downloads"] == 0
            payload = calls[0][3]
            assert (payload["connection_revision"], payload["gateway_url"], payload["gateway_profile"],
                    payload["voice_input"], payload["gateway_token"]) == (0, _STEP_GW, "step", "gateway", "step-test-token")
            _assert_no_secrets(calls, ("direct-test-key", "stt-test-key", "discarded-"), ("api_key", "stt_api_key"))

            for state in (settings, load_settings()):
                plan = resolve_connection(state)
                assert (plan.architecture, plan.transport, plan.profile, plan.mode, plan.voice) == (
                    "A", "gateway", "step", "step", "gateway",
                )
                assert state.gateway_url == _STEP_GW and state.policy == "strict" and state.gateway_token == "step-test-token"

            await page.reload()
            await save_btn.wait_for()
            assert await _destination(page) == expected_step_dest
            assert await _has_saved_key(page, "Gateway token")
            await _assert_no_activity(page, sockets)

            # B Continuous with native speech via the simple local option on a different loopback gateway URL.
            await local_option.get_by_role("button", name="Live audio & screen", exact=True).click()
            assert await local_option.get_by_role("button", name="Live audio & screen", exact=True).get_attribute("aria-pressed") == "true"
            assert await page.get_by_label("Enable live voice").is_checked()
            await _ensure_advanced_open(page)
            assert await page.get_by_label("Inference gateway address", exact=True).input_value() == _LIVE_GW
            assert not await _has_saved_key(page, "Gateway token")
            await voice.select_option("stream")
            await page.get_by_label("Separate transcription address", exact=True).fill("http://127.0.0.1:18381")
            await page.get_by_label(re.compile(r"^Transcription API key")).fill("discarded-b-stt-key")
            await voice.select_option("native")
            assert await _destination(page) == expected_live_dest
            assert len(calls) == 1 and not provider_calls and asr["downloads"] == 0

            await save_btn.click()
            await saved_notice.wait_for()
            assert len(calls) == 2 and calls[1][:3] == ("PUT", "/api/settings", 200)
            assert not provider_calls and asr["downloads"] == 0
            payload = calls[1][3]
            assert (payload["connection_revision"], payload["gateway_url"], payload["gateway_profile"],
                    payload["voice_input"]) == (1, _LIVE_GW, "continuous", "native")
            _assert_no_secrets(calls[1:], ("step-test-token", "direct-test-key", "stt-test-key", "discarded-"),
                               ("gateway_token", "api_key", "stt_api_key"))

            for state in (settings, load_settings()):
                plan = resolve_connection(state)
                assert (plan.architecture, plan.transport, plan.profile, plan.mode, plan.voice) == (
                    "B", "gateway", "continuous", "realtime", "native",
                )
                assert state.gateway_url == _LIVE_GW
                assert not state.gateway_token and not state.public_dict()["has_gateway_token"]

            await page.reload()
            await save_btn.wait_for()
            assert await _destination(page) == expected_live_dest
            await _ensure_advanced_open(page)
            assert not await _has_saved_key(page, "Gateway token")
            await _assert_no_activity(page, sockets)

            # Back to A Direct on new endpoints via the simple local option, then Advanced Local API and whisper ASR.
            await local_option.get_by_role("button", name="Local model (Ollama)", exact=True).click()
            assert "Voice → This computer (offline)" in await _destination(page)
            assert len(calls) == 2 and not provider_calls and not any(asr["configured"]) and asr["downloads"] == 0
            await _ensure_advanced_open(page)
            await local_runtime.get_by_role("button", name="Local API", exact=True).click()
            await page.get_by_label("API protocol").select_option("openai")
            await page.get_by_label("API address", exact=True).fill(_RETURN_VISION)
            await page.get_by_label("Vision model", exact=True).fill("vision-return")
            assert not await _has_saved_key(page, "API key")
            await voice.select_option("whisper")
            await page.get_by_label("Separate transcription address", exact=True).fill(_FIXED_STT)
            await page.get_by_label("Transcription model", exact=True).fill("whisper-1")
            assert not await _has_saved_key(page, "Transcription API key")
            assert await _destination(page) == expected_return_dest
            assert len(calls) == 2 and not provider_calls and asr["downloads"] == 0

            # Normal save of a changed direct connection runs model catalog + picture check before PUT /api/settings.
            await check_save_btn.click()
            await saved_notice.wait_for()
            assert [(m, p, s) for m, p, s, _ in calls[2:]] == [
                ("POST", "/api/provider/test", 200),
                ("POST", "/api/provider/try", 200),
                ("PUT", "/api/settings", 200),
            ]
            assert provider_calls == [
                ("probe", "openai", _RETURN_VISION, ""),
                ("try", "openai", _RETURN_VISION, "", "vision-return"),
            ]
            assert asr["downloads"] == 0
            payload = calls[4][3]
            assert (payload["connection_revision"], payload["gateway_url"], payload["provider"],
                    payload["base_url"], payload["voice_input"], payload["stt_base_url"]) == (
                2, "", "openai", _RETURN_VISION, "whisper", _FIXED_STT,
            )
            _assert_no_secrets(calls[2:], ("direct-test-key", "stt-test-key", "step-test-token", "discarded-"),
                               ("api_key", "stt_api_key", "gateway_token"))

            for state in (settings, load_settings()):
                plan = resolve_connection(state)
                assert (plan.architecture, plan.transport, plan.profile, plan.mode, plan.voice) == (
                    "A", "direct", "auto", "step", "whisper",
                )
                assert not state.gateway_url
                assert state.effective_base_url == _RETURN_VISION and state.effective_stt_base_url == _FIXED_STT
                assert not state.effective_api_key and not state.effective_stt_api_key and not state.gateway_token
                pub = state.public_dict()
                assert not pub["has_api_key"] and not pub["has_stt_api_key"] and not pub["has_gateway_token"]

            await page.reload()
            await save_btn.wait_for()
            assert await _destination(page) == expected_return_dest
            assert not await _has_saved_key(page, "API key")
            assert not await _has_saved_key(page, "Transcription API key")
            await _assert_no_activity(page, sockets)

    asyncio.run(scenario())


def test_rejected_invalid_and_stale_saves_preserve_route_and_recover(tmp_path, monkeypatch):
    _isolate_env(tmp_path, monkeypatch)
    asr = _fake_local_asr(monkeypatch)
    settings, source, initial_bytes = _direct_settings()

    async def scenario():
        app = create_app(settings, runtime=VirtualRuntime(), store=Store(":memory:"))
        calls = _observe_mutations(app)
        async with isolated_renderer(app, "settings", 920, 740) as (page, _):
            save_btn = page.get_by_role("button", name="Save and apply", exact=True)
            saved_notice = page.locator("footer").get_by_text("Settings saved and applied", exact=True)
            error_notice = page.locator('footer [role="status"].error')
            stt_input = page.get_by_label("Separate transcription address", exact=True)
            safeguards = page.get_by_label("Safeguards")
            permissions = page.get_by_role("group", name="Permissions")

            await save_btn.wait_for()
            initial_plan = resolve_connection(settings)

            # Invalid save: rejected with feedback, file and active route unchanged, recoverable by editing.
            await stt_input.fill("http://bad-key@127.0.0.1:18281/v1")
            await save_btn.click()
            await error_notice.wait_for()
            msg = await error_notice.inner_text()
            assert "http or https URL" in msg and "bad-key" not in msg
            assert calls[-1][:3] == ("PUT", "/api/settings", 400)
            assert source.read_bytes() == initial_bytes and resolve_connection(settings) == initial_plan
            assert settings.effective_stt_base_url == _INITIAL_STT and settings.effective_stt_api_key == "stt-test-key"

            await stt_input.fill(_FIXED_STT)
            await save_btn.click()
            await saved_notice.wait_for()
            assert calls[-1][:3] == ("PUT", "/api/settings", 200)
            recovered = load_settings()
            assert recovered.effective_stt_base_url == _FIXED_STT and not recovered.effective_stt_api_key

            # Stale save: external revision bump causes 409; reload recovers without clobbering disk state.
            parsed = urlsplit(page.url)
            async with aiohttp.ClientSession() as client:
                async with client.put(
                    f"{parsed.scheme}://{parsed.netloc}/api/settings",
                    json={"policy": "balanced", "connection_revision": 1},
                ) as resp:
                    assert resp.status == 200
            after_external_bytes = source.read_bytes()

            await safeguards.select_option("permissive")
            await save_btn.click()
            await error_notice.wait_for()
            assert "Settings changed" in await error_notice.inner_text()
            assert calls[-1][:3] == ("PUT", "/api/settings", 409)
            assert source.read_bytes() == after_external_bytes
            assert settings.policy == "balanced" and load_settings().policy == "balanced"

            await page.reload()
            await save_btn.wait_for()
            assert await permissions.get_by_role("button", name="Go ahead", exact=True).get_attribute("aria-pressed") == "true"
            await permissions.get_by_role("button", name="Ask me more often", exact=True).click()
            await save_btn.click()
            await saved_notice.wait_for()
            assert calls[-1][:3] == ("PUT", "/api/settings", 200)
            assert settings.policy == "strict" and load_settings().policy == "strict"
            assert asr["downloads"] == 0 and await page.evaluate("rig.mediaRequests") == 0

    asyncio.run(scenario())


def test_direct_check_bypass_and_offline_voice_download(tmp_path, monkeypatch):
    _isolate_env(tmp_path, monkeypatch)
    asr = _fake_local_asr(monkeypatch)
    provider_calls = _fake_provider_checks(monkeypatch, ["vision-a", "vision-b"], {"ok": False, "reason": "model", "status": 404})
    settings, source, initial_bytes = _direct_settings(voice_input="off", api_key="")

    async def scenario():
        app = create_app(settings, runtime=VirtualRuntime(), store=Store(":memory:"))
        calls = _observe_mutations(app)
        async with isolated_renderer(app, "settings", 920, 740) as (page, _):
            check_save_btn = page.get_by_role("button", name="Check and save", exact=True)
            saved_notice = page.locator("footer").get_by_text("Settings saved and applied", exact=True)
            error_notice = page.locator('footer [role="status"].error')

            await page.get_by_label("Vision model", exact=True).select_option(":type")
            await page.get_by_label("Vision model", exact=True).fill("vision-b")
            await page.get_by_label("Enable voice input").check()
            await page.get_by_text("The first time, saving downloads a voice pack of about 240 MB. Audio stays on this computer.", exact=True).wait_for()
            assert "Voice → This computer (offline)" in await _destination(page)
            assert not calls and not provider_calls and asr["configured"] == [False] and asr["downloads"] == 0
            assert source.read_bytes() == initial_bytes

            # Normal save stops when the model check fails and does not PUT or download offline voice.
            await check_save_btn.click()
            await error_notice.wait_for()
            assert "Not saved. The model connection needs a fix." in await error_notice.inner_text()
            assert [(m, p, s) for m, p, s, _ in calls] == [
                ("POST", "/api/provider/test", 200),
                ("POST", "/api/provider/try", 200),
            ]
            assert provider_calls == [
                ("probe", "openai", _INITIAL_VISION, ""),
                ("try", "openai", _INITIAL_VISION, "", "vision-b"),
            ]
            _assert_no_secrets(calls, ("direct-test-key", "stt-test-key", "discarded-"), ("api_key", "stt_api_key"))
            assert source.read_bytes() == initial_bytes and asr["downloads"] == 0
            assert settings.effective_model == "vision-a" and settings.voice_input == "off"

            # Explicit bypass skips provider checks, saves, and triggers the one-time offline voice download.
            await page.get_by_role("button", name="Save without checking", exact=True).click()
            await saved_notice.wait_for()
            await page.get_by_text("Downloading the voice pack. You can close this window.", exact=True).wait_for()
            assert [(m, p, s) for m, p, s, _ in calls[2:]] == [
                ("PUT", "/api/settings", 200),
                ("POST", "/api/audio/stream/local", 200),
            ]
            assert len(provider_calls) == 2 and calls[3][3] == {"action": "download", "connection_revision": 1}
            assert asr["configured"] == [False, True] and asr["downloads"] == 1
            for state in (settings, load_settings()):
                assert state.effective_model == "vision-b"
                assert selects_local_asr(state.voice_input, state.stt_base_url, state.stt_api_key)

            # Reloading with offline voice already enabled must not trigger another automatic download.
            asr["instance"].state, asr["instance"].reason = "failed", "models"
            await page.reload()
            await page.get_by_role("button", name="Download voice pack", exact=True).wait_for()
            assert asr["downloads"] == 1
            assert [(m, p, s) for m, p, s, _ in calls] == [
                ("POST", "/api/provider/test", 200),
                ("POST", "/api/provider/try", 200),
                ("PUT", "/api/settings", 200),
                ("POST", "/api/audio/stream/local", 200),
            ]

    asyncio.run(scenario())
