import asyncio
import json
from contextlib import aclosing, asynccontextmanager
from unittest.mock import patch

import pytest
from aiohttp import web
from PIL import Image

from openskydive.config import Settings
from openskydive.providers.anthropic import AnthropicProvider
from openskydive.providers.base import PlanContext, ProviderError, image_data_url
from openskydive.providers.factory import create_provider
from openskydive.providers.gemini import GeminiProvider, _generation_url
from openskydive.providers.openai_compat import OpenAICompatProvider, _is_local
from openskydive.providers.sse import iter_sse_data


def make_ctx():
    img = Image.new("RGB", (64, 48), (10, 20, 30))
    return PlanContext(task="test task", step=1, screen=img, screen_size=(64, 48))


async def collect(provider, ctx):
    chunks = []
    async for chunk in provider.stream_raw(ctx):
        chunks.append(chunk)
    return "".join(chunks)


@asynccontextmanager
async def local_app(routes):
    app = web.Application()
    for method, path, handler in routes:
        app.router.add_route(method, path, handler)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]
    try:
        yield port
    finally:
        await runner.cleanup()


def test_iter_sse_data_decodes_split_utf8_and_multiline_events():
    async def main():
        payload = 'data: {"text":"你好"}\n\n'.encode("utf-8")
        split_at = payload.index("你".encode("utf-8")) + 1
        parts = [
            payload[:split_at],
            payload[split_at:] + b"data: line1\ndata: line2\n\n",
        ]

        class FakeContent:
            async def iter_any(self):
                for part in parts:
                    yield part

        class FakeResp:
            content = FakeContent()

        out = [item async for item in iter_sse_data(FakeResp())]
        assert out == ['{"text":"你好"}', "line1\nline2"]

    asyncio.run(main())


def test_openai_complete_text_passes_max_tokens():
    async def handler(request: web.Request) -> web.Response:
        body = await request.json()
        assert body["max_tokens"] == 32
        assert "stream" not in body
        return web.json_response({"choices": [{"message": {"content": "ok"}}]})

    async def main():
        async with local_app([("POST", "/v1/chat/completions", handler)]) as port:
            provider = OpenAICompatProvider(model="m", base_url=f"http://127.0.0.1:{port}/v1", api_key="k")
            assert await provider.complete_text("sys", "user", max_tokens=32) == "ok"

    asyncio.run(main())


@pytest.mark.parametrize("local", [True, False])
def test_managed_openai_reuses_http_and_negotiates_stream_options_per_session(local):
    requests = []
    transports = []

    async def handler(request):
        body = await request.json()
        requests.append(body)
        transports.append(request.transport)
        if "stream_options" in body:
            return web.json_response({"error": "unsupported include_usage"}, status=422)
        return web.json_response({"choices": [{"message": {"content": '{"type":"done"}'}}]})

    async def main():
        async with local_app([("POST", "/v1/chat/completions", handler)]) as port:
            url = f"http://127.0.0.1:{port}/v1"
            settings = Settings(provider="openai", base_url=url, api_key="test")
            provider = create_provider(settings)
            ctx = make_ctx()
            ctx.prev_screen = Image.new("RGB", ctx.screen.size, "green")
            ctx.metadata["audio_wav_b64"] = "YWJj"
            try:
                with patch("openskydive.providers.openai_compat.image_data_url", wraps=image_data_url) as encode:
                    assert await collect(provider, ctx) == '{"type":"done"}'
                    assert encode.call_count == 2  # No second JPEG pass for a 422.
                    assert requests[0]["messages"] == requests[1]["messages"]
                    ctx.metadata.clear()
                    ctx.prev_screen = None
                    assert await collect(provider, ctx) == '{"type":"done"}'
                    assert encode.call_count == 3
                assert ["stream_options" in body for body in requests] == [True, False, False]
                assert len(set(transports)) == 1
                blocks = requests[1]["messages"][1]["content"]
                assert all(b["type"] != "input_audio" for b in blocks)
                assert len(requests[2]["messages"][1]["content"]) == 2
                await provider.aclose()
                await provider.aclose()
                assert await collect(provider, ctx) == '{"type":"done"}'
                assert ["stream_options" in body for body in requests[3:]] == [True, False]
                assert len(set(transports)) == 2
            finally:
                await provider.aclose()

    asyncio.run(main())


@pytest.mark.parametrize("family", ["openai", "anthropic", "gemini"])
def test_monitor_and_desktop_accept_only_visible_text_in_complete_documents(family):
    """Even a 200 response with text can contain a failed or incompatible completion."""
    from openskydive.providers.desktop_stream import MAX_ARGUMENT_CHARS

    if family == "openai":
        factory = OpenAICompatProvider
        message = {"role": "assistant", "content": "ready", "reasoning_content": "private"}
        choice = {"message": message}
        valid = {"choices": [choice]}
        desktop_valid = valid
        desktop_expected = "ready"
        invalid = [
            {"choices": [dict(choice, finish_reason="length")]},
            {"choices": [dict(choice, finish_reason="content_filter")]},
            {"choices": [dict(choice, finish_reason="private-reason")]},
            {"choices": [dict(choice, finish_reason="tool_calls")]},
            {"choices": [dict(choice, delta={"content": "ready"})]},
            {"choices": [choice, choice]},
            {"choices": []},
            {"choices": [{"message": dict(message, role="user")}]},
            {"choices": [{"message": dict(message, refusal="private")}]},
            {"choices": [{"message": dict(message, content=[{"type": "reasoning", "text": "private"}])}]},
            {"choices": [{"message": dict(message, tool_calls=[{}])}]},
            {"error": "", "choices": [choice]},
        ]
        desktop_invalid = invalid
    elif family == "anthropic":
        factory = AnthropicProvider
        block = {"type": "text", "text": "ready"}
        valid = {"content": [{"type": "thinking", "thinking": "private"}, block]}
        desktop_valid = valid
        desktop_expected = "ready"
        invalid = [
            dict(valid, stop_reason="refusal"), dict(valid, stop_reason="max_tokens"), dict(valid, role="user"),
            {"content": [block, {"type": "tool_use"}]}, {"content": [{"type": "thinking", "text": "private"}]},
        ]
        desktop_invalid = invalid
    else:
        factory = GeminiProvider
        part = {"text": "ready"}
        desktop_text = json.dumps({"action": {"type": "done", "text": "ready"}})
        desktop_part = {"text": desktop_text}
        candidate = {"content": {"role": "model", "parts": [{"text": "private", "thought": True}, part]}}
        desktop_candidate = {"content": {"role": "model", "parts": [{"text": "private", "thought": True}, desktop_part]}}
        valid = {"candidates": [candidate]}
        desktop_valid = {"candidates": [desktop_candidate]}
        desktop_expected = desktop_text
        invalid = [
            {"candidates": [dict(candidate, finishReason="SAFETY")]},
            {"candidates": [candidate, candidate]},
            {"candidates": [dict(candidate, safetyRatings=[{"blocked": True}])]},
            {"candidates": [{"content": {"parts": [{"thought": "false", "text": "private"}]}}]},
            {"candidates": [{"content": {"parts": [part, {"functionCall": {}}]}}]},
            dict(valid, promptFeedback={"blockReason": "SAFETY"}),
        ]
        desktop_invalid = [
            {"candidates": [dict(desktop_candidate, finishReason="SAFETY")]},
            {"candidates": [desktop_candidate, desktop_candidate]},
            {"candidates": [dict(desktop_candidate, safetyRatings=[{"blocked": True}])]},
            {"candidates": [{"content": {"parts": [{"thought": "false", "text": desktop_text}]}}]},
            {"candidates": [{"content": {"parts": [desktop_part, {"functionCall": {}}]}}]},
            dict(desktop_valid, promptFeedback={"blockReason": "SAFETY"}),
        ]

    async def scenario():
        content_type = "application/json"

        async def respond(request):
            await request.json()
            return web.Response(body=body, headers={"Content-Type": content_type})

        async with local_app([("POST", "/{path:.*}", respond)]) as port:
            provider = factory(model="m", base_url=f"http://127.0.0.1:{port}", api_key="test")
            async with aclosing(provider):
                body = json.dumps(valid).encode()
                assert await provider.complete_text("sys", "user") == "ready"
                body = json.dumps(desktop_valid).encode()
                assert await collect(provider, make_ctx()) == desktop_expected
                for body in [
                    *(json.dumps(r).encode() for r in invalid),
                    json.dumps(dict(valid, error={"message": "private"})).encode(),
                    json.dumps(valid).replace("ready", "x" * (MAX_ARGUMENT_CHARS + 1)).encode(),
                    b'{"error":"private","error":null,' + json.dumps(valid).encode()[1:],
                ]:
                    with pytest.raises(ProviderError) as monitor:
                        await provider.complete_text("sys", "user")
                    assert "private" not in str(monitor.value)
                for body in [
                    *(json.dumps(r).encode() for r in desktop_invalid),
                    json.dumps(dict(desktop_valid, error={"message": "private"})).encode(),
                    json.dumps(desktop_valid).replace("ready", "x" * (MAX_ARGUMENT_CHARS + 1)).encode(),
                    b'{"error":"private","error":null,' + json.dumps(desktop_valid).encode()[1:],
                ]:
                    with pytest.raises(ProviderError) as desktop:
                        await collect(provider, make_ctx())
                    assert "private" not in str(desktop.value)
                for content_type in ("application/json", "application/json; charset=latin-1"):
                    body = json.dumps(valid).replace("ready", "PRIVATE").encode().replace(b"PRIVATE", b"SE\xffCRET")
                    with pytest.raises(ProviderError) as monitor:
                        await provider.complete_text("sys", "user")
                    assert "Invalid UTF-8" in str(monitor.value) and "SE" not in str(monitor.value)
                    body = json.dumps(desktop_valid).replace("ready", "PRIVATE").encode().replace(b"PRIVATE", b"SE\xffCRET")
                    with pytest.raises(ProviderError) as desktop:
                        await collect(provider, make_ctx())
                    assert "Invalid UTF-8" in str(desktop.value) and "SE" not in str(desktop.value)

    asyncio.run(scenario())


@pytest.mark.parametrize("factory", [OpenAICompatProvider, AnthropicProvider])
def test_pixel_json_response_checks_the_whole_inner_reply_before_yielding(factory):
    async def scenario():
        async def respond(request):
            await request.json()
            if factory is AnthropicProvider:
                return web.json_response({"content": [{"type": "text", "text": reply}]})
            return web.json_response({"choices": [{"message": {"content": reply}}]})

        async with local_app([("POST", "/{path:.*}", respond)]) as port:
            provider = factory(model="m", base_url=f"http://127.0.0.1:{port}", api_key="test")
            async with aclosing(provider):
                batch = json.dumps({"actions": [{"type": "key", "keys": "tab"}, {"type": "type", "text": "{}"}]})
                reply = f"```json\n{batch}\n```"
                assert await collect(provider, make_ctx()) == batch
                for reply in (
                    r'{"action":{"type":"click","x":1,"\u0078":2,"y":3}}',
                    '{"action":{"type":"done"},"actions":[{"type":"click","x":1,"y":2}]}',
                    '{"action":{"type":"click","x":1,"y":2},"confidence":NaN}',
                    batch + '\n{"action":',
                    batch + '\n{"action":{"type":"done"}}',
                    f"```json\n{batch}\n``` private",
                ):
                    with pytest.raises(ProviderError):
                        await anext(provider.stream_raw(make_ctx()))

    asyncio.run(scenario())


@pytest.mark.parametrize("json_format", ["pixel", "normalized", "norm1000", "compact"])
@pytest.mark.parametrize("fault", [
    "error_empty", "empty_choices_no_usage", "message_in_stream", "reasoning_part", "wrong_role", "private_finish_reason",
])
def test_openai_stream_rejects_ambiguous_or_hidden_events(json_format, fault):
    text = {
        "pixel": '{"action":{"type":"done","text":"ok"}}',
        "normalized": '{"action":{"type":"done","text":"ok"}}',
        "norm1000": '{"action":{"type":"done","text":"ok"}}',
        "compact": "done ok",
    }[json_format]
    bad_event = {
        "error_empty": {"error": "", "choices": []},
        "empty_choices_no_usage": {"choices": []},
        "message_in_stream": {"choices": [{"index": 0, "message": {"content": text}}]},
        "reasoning_part": {"choices": [{"index": 0, "delta": {"content": [{"type": "reasoning", "text": "private"}]}}]},
        "wrong_role": {"choices": [{"index": 0, "delta": {"role": "user", "content": text}}]},
        "private_finish_reason": {"choices": [{"index": 0, "delta": {}, "finish_reason": "private-reason"}]},
    }[fault]
    events = [
        {"choices": [{"index": 0, "delta": {"role": "assistant", "content": text}}]},
        bad_event,
        {"choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]},
    ]
    wire = "".join(f"data: {json.dumps(e)}\n\n" for e in events).encode()

    async def scenario():
        async def handle(request):
            await request.json()
            return web.Response(content_type="text/event-stream", body=wire)

        async with local_app([("POST", "/v1/chat/completions", handle)]) as port:
            provider = OpenAICompatProvider(
                model="m", base_url=f"http://127.0.0.1:{port}/v1", api_key="k", json_format=json_format,
            )
            async with aclosing(provider):
                with pytest.raises(ProviderError) as exc:
                    await collect(provider, make_ctx())
                assert "private" not in str(exc.value)

    asyncio.run(scenario())


@pytest.mark.parametrize("partial", [False, True])
def test_failed_stream_options_retry_does_not_disable_usage(partial):
    attempts = []

    async def handler(request):
        attempts.append("stream_options" in await request.json())
        if len(attempts) == 1:
            return web.json_response({"error": "stream_options not supported"}, status=400)
        if len(attempts) == 2:
            if partial:
                return web.Response(
                    text='data: {"choices":[{"delta":{"content":"part"}}]}\n\ndata: {"error":"interrupted"}\n\n',
                    content_type="text/event-stream",
                )
            return web.json_response({"error": "unavailable"}, status=503)
        return web.json_response({"choices": [{"message": {"content": "ok"}}], "usage": {"total_tokens": 5}})

    async def main():
        async with local_app([("POST", "/v1/chat/completions", handler)]) as port:
            settings = Settings(
                provider="openai",
                base_url=f"http://127.0.0.1:{port}",
                api_key="test",
                openai_tool_calling=False,
            )
            provider = create_provider(settings)
            try:
                with pytest.raises(ProviderError) as error:
                    await collect(provider, make_ctx())
                if partial:
                    assert "interrupted" in str(error.value)
                else:
                    assert error.value.status == 503
                assert await collect(provider, make_ctx()) == "ok"
                assert provider.last_usage.total_tokens == 5
                assert attempts == [True, False, True]
            finally:
                await provider.aclose()

    asyncio.run(main())


def test_openai_stream_rejects_garbage_only_and_tolerates_bad_usage():
    async def garbage_handler(request: web.Request) -> web.StreamResponse:
        resp = web.StreamResponse(status=200, headers={"Content-Type": "text/event-stream"})
        await resp.prepare(request)
        await resp.write(b"data: not-json-at-all\n\n")
        await resp.write_eof()
        return resp

    async def usage_handler(request: web.Request) -> web.StreamResponse:
        resp = web.StreamResponse(status=200, headers={"Content-Type": "text/event-stream"})
        await resp.prepare(request)
        events = [
            {"choices": [{"delta": {"content": '{"type":"done"}'}}]},
            {"choices": [], "usage": {"prompt_tokens": "bad", "completion_tokens": 2, "total_tokens": 3}},
        ]
        for ev in events:
            await resp.write(f"data: {json.dumps(ev)}\n\n".encode())
        await resp.write(b"data: [DONE]\n\n")
        await resp.write_eof()
        return resp

    async def main():
        async with local_app([("POST", "/v1/chat/completions", garbage_handler)]) as port:
            provider = OpenAICompatProvider(model="m", base_url=f"http://127.0.0.1:{port}/v1", api_key="k")
            with pytest.raises(ProviderError, match="Invalid JSON"):
                await collect(provider, make_ctx())
        async with local_app([("POST", "/v1/chat/completions", usage_handler)]) as port:
            provider = OpenAICompatProvider(model="m", base_url=f"http://127.0.0.1:{port}/v1", api_key="k")
            assert await collect(provider, make_ctx()) == '{"type":"done"}'
            assert provider.last_usage.input_tokens == 0
            assert provider.last_usage.output_tokens == 2

    asyncio.run(main())


def test_openai_local_detection_uses_hostname():
    assert _is_local("http://localhost:1234/v1")
    assert _is_local("http://127.0.0.1:1234/v1")
    assert not _is_local("https://localhost.evil.example/v1")
    assert not _is_local("https://api.example.com/localhost/v1")


def test_openai_consume_ignores_malformed_choices():
    async def main():
        provider = OpenAICompatProvider(model="m", base_url="http://127.0.0.1:1/v1", api_key="k")
        out = []
        async for chunk in provider._consume_json_response({"choices": ["bad"]}, stream=True):
            out.append(chunk)
        async for chunk in provider._consume_json_response({"choices": [{"delta": "bad"}]}, stream=True):
            out.append(chunk)
        async for chunk in provider._consume_json_response({"choices": [{"message": "bad"}]}, stream=False):
            out.append(chunk)
        assert out == []

    asyncio.run(main())


def test_gemini_json_array_response_and_error_shape_and_url_quoting():
    async def handler(request: web.Request) -> web.Response:
        assert request.headers["x-goog-api-key"] == "a b&c"
        assert dict(request.query) == {"alt": "sse"}
        return web.json_response(
            [
                {"candidates": [{"content": {"parts": [{"text": '{"action": {"type": "click", '}]}}]},
                {
                    "candidates": [{"content": {"parts": [{"text": '"x": 500, "y": 250}}'}]}, "finishReason": "STOP"}],
                    "usageMetadata": {"promptTokenCount": 3, "candidatesTokenCount": 2, "totalTokenCount": 5},
                },
            ]
        )

    async def main():
        async with local_app([("POST", "/v1beta/models/gemini-test:streamGenerateContent", handler)]) as port:
            provider = GeminiProvider(model="models/gemini-test", base_url=f"http://127.0.0.1:{port}", api_key="a b&c")
            async with aclosing(provider):
                text = await collect(provider, make_ctx())
                assert json.loads(text)["action"] == {"type": "click", "x": 32, "y": 12}
                assert provider.last_usage.input_tokens == 3
                assert provider.last_usage.output_tokens == 2
                assert provider.last_usage.total_tokens == 5

        async def failure(request):
            return web.json_response({"error": "private error detail"})

        async with local_app([("POST", "/v1beta/models/m:streamGenerateContent", failure)]) as port:
            provider = GeminiProvider(model="m", base_url=f"http://127.0.0.1:{port}", api_key="k")
            async with aclosing(provider):
                with pytest.raises(ProviderError) as error:
                    await collect(provider, make_ctx())
            assert "Gemini" in str(error.value) and "private" not in str(error.value)

    asyncio.run(main())
    url = _generation_url("https://example.invalid", "models/gemini-x?", stream=True)
    assert url.endswith("/models/gemini-x%3F:streamGenerateContent?alt=sse")


def test_anthropic_complete_text():
    async def handler(request: web.Request) -> web.Response:
        body = await request.json()
        assert body["max_tokens"] >= 8192  # Reasoning counts towards the limit, so 64 could leave no answer.
        assert request.headers["x-api-key"] == "ak"
        return web.json_response({"content": [{"type": "text", "text": "hel"}, {"type": "text", "text": "lo"}]})

    async def main():
        async with local_app([("POST", "/v1/messages", handler)]) as port:
            provider = AnthropicProvider(model="claude-test", base_url=f"http://127.0.0.1:{port}", api_key="ak")
            async with aclosing(provider):
                assert await provider.complete_text("sys", "user", max_tokens=64) == "hello"

    asyncio.run(main())


def test_openai_transcribe_and_server_stt_api(tmp_path):
    from aiohttp.test_utils import TestClient, TestServer
    from openskydive.backends.virtual import VirtualRuntime
    from openskydive.providers.openai_compat import transcribe_openai_compat
    from openskydive.server import create_app
    from openskydive.store import Store

    captured: list[dict[str, object]] = []

    async def stt_handler(request: web.Request) -> web.Response:
        reader = await request.multipart()
        fields: dict[str, object] = {"auth": request.headers.get("Authorization", "")}
        while True:
            part = await reader.next()
            if part is None:
                break
            if part.name == "file":
                fields["filename"] = part.filename
                fields["bytes"] = await part.read()
            else:
                fields[part.name] = (await part.text()).strip()
        captured.append(fields)
        return web.json_response({"text": "打开记事本写一段测试"})

    async def main():
        async with local_app([("POST", "/v1/audio/transcriptions", stt_handler)]) as port:
            base = f"http://127.0.0.1:{port}/v1"
            res = await transcribe_openai_compat(
                audio_bytes=b"RIFF....WAVEfmt ",
                base_url=base,
                api_key="stt-secret",
                model="whisper-1",
                language="zh-CN",
            )
            assert res["ok"] is True
            assert res["text"] == "打开记事本写一段测试"
            assert captured[-1]["auth"] == "Bearer stt-secret"
            assert captured[-1]["model"] == "whisper-1"
            assert captured[-1]["language"] == "zh"
            assert captured[-1]["bytes"] == b"RIFF....WAVEfmt "

            settings = Settings(
                provider="openai",
                base_url="https://api.example.invalid/v1",
                api_key="llm-key",
                stt_base_url=base,
                stt_api_key="dedicated-stt-key",
                stt_model="gpt-4o-mini-transcribe",
                voice_lang="zh",
            )
            pub = settings.public_dict()
            assert pub["stt_api_key"] == ""
            assert pub["has_stt_api_key"] is True
            assert pub["effective_stt_model"] == "gpt-4o-mini-transcribe"

            app = create_app(
                runtime=VirtualRuntime(),
                settings=settings,
                store=Store(tmp_path / "stt.db"),
                persist_settings=False,
            )
            async with TestServer(app) as server, TestClient(server) as client:
                resp = await client.post(
                    "/api/audio/transcribe",
                    data=b"RIFFtestWAVE",
                    headers={"Content-Type": "audio/wav"},
                )
                assert resp.status == 200
                payload = await resp.json()
                assert payload["ok"] is True
                assert payload["text"] == "打开记事本写一段测试"
                assert captured[-1]["auth"] == "Bearer dedicated-stt-key"
                assert captured[-1]["model"] == "gpt-4o-mini-transcribe"

    asyncio.run(main())



@pytest.mark.parametrize("name", ["openai", "deepseek", "gemini", "anthropic"])
@pytest.mark.parametrize("status", [307, 401, 503])
def test_http_error_body_never_becomes_an_action_or_diagnostic(name, status):
    from openskydive.providers.factory import _create_external

    async def main():
        paths = []

        async def reply(request):
            paths.append(request.path)
            await request.read()
            assert "private-test" not in request.path_qs
            if name == "gemini":
                assert request.headers["x-goog-api-key"] == "private-test"
            return web.json_response({
                "choices": [{"message": {"content": "private-test"}}],
                "content": [{"type": "text", "text": "private-test"}],
                "candidates": [{"content": {"parts": [{"text": "private-test"}]}}],
            }, status=status, headers={"Location": "/redirected"})

        async with local_app([("POST", "/{path:.*}", reply)]) as port:
            provider = _create_external(Settings(
                provider=name, model="test", base_url=f"http://127.0.0.1:{port}", api_key="private-test",
            ))
            try:
                for operation in (lambda: collect(provider, make_ctx()), lambda: provider.complete_text("a", "b")):
                    with pytest.raises(ProviderError) as error:
                        await operation()
                    assert error.value.status == status
                    assert "private-test" not in str(error.value)
                assert len(paths) == 2 and "/redirected" not in paths
            finally:
                await provider.aclose()

    asyncio.run(main())
