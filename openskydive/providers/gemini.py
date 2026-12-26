"""Google Gemini generateContent streaming provider."""

from __future__ import annotations

import asyncio
import base64
from typing import AsyncIterator
from urllib.parse import quote

import aiohttp

from .base import (
    THINKING_TOKEN_LIMIT, PlanContext, Provider, ProviderError, Usage, _to_int, build_history_text, build_system_prompt,
    prepare_screen_jpeg,
)
from .desktop_stream import VisibleText, load_desktop_json, read_desktop_json
from .openai_compat import _decode_inclusive
from .sse import iter_sse_data, raise_for_status


def _generation_url(base_url: str, model: str, *, stream: bool) -> str:
    base = (base_url or "https://generativelanguage.googleapis.com").rstrip("/")
    if not base.endswith("/v1beta") and not base.endswith("/v1"):
        base += "/v1beta"
    method = "streamGenerateContent?alt=sse" if stream else "generateContent"
    model_id = quote(model.removeprefix("models/"), safe="")
    return f"{base}/models/{model_id}:{method}"


class _Reply:
    """One visible candidate. A later safety result invalidates every earlier part."""

    def __init__(self, usage: Usage):
        self.usage = usage
        self.text = VisibleText()
        self.stopped = False

    def accept(self, event: dict) -> None:
        if not isinstance(event, dict) or event.get("error") is not None:
            raise ProviderError("Gemini returned an invalid or failed response.")
        feedback = event.get("promptFeedback", {})
        if not isinstance(feedback, dict) or feedback.get("blockReason"):
            raise ProviderError("Gemini blocked the prompt.")
        counts = event.get("usageMetadata")
        if isinstance(counts, dict):
            for attr, key in (("input_tokens", "promptTokenCount"), ("output_tokens", "candidatesTokenCount"),
                              ("total_tokens", "totalTokenCount")):
                setattr(self.usage, attr, max(getattr(self.usage, attr), _to_int(counts.get(key))))
        choices = event.get("candidates")
        if choices in (None, []) and isinstance(counts, dict):
            return
        if self.stopped or not isinstance(choices, list) or len(choices) != 1 or not isinstance(choices[0], dict):
            raise ProviderError("Expected one Gemini candidate.")
        choice = choices[0]
        index = choice.get("index", 0)
        if type(index) is not int or index != 0:
            raise ProviderError("Unexpected Gemini candidate index.")
        ratings = choice.get("safetyRatings", [])
        if (choice.get("finishReason") not in (None, "STOP") or not isinstance(ratings, list)
                or any(not isinstance(r, dict) or r.get("blocked") for r in ratings)):
            raise ProviderError("Gemini rejected or truncated the response.")
        self.stopped = choice.get("finishReason") == "STOP"
        content = choice.get("content", {})
        if (not isinstance(content, dict) or content.get("role", "model") != "model"
                or not isinstance(content.get("parts", []), list)):
            raise ProviderError("Invalid Gemini candidate content.")
        for part in content.get("parts", []):
            if (not isinstance(part, dict) or type(part.get("thought", False)) is not bool
                    or set(part) - {"text", "thought", "thoughtSignature"}):
                raise ProviderError("Unexpected Gemini content part.")
            if not part.get("thought"):
                self.text.append(part.get("text"))

    def result(self, *, streaming: bool) -> str:
        if streaming and not self.stopped:
            raise ProviderError("Incomplete Gemini response stream.")
        return self.text.result()


class GeminiProvider(Provider):
    name = "gemini"

    def __init__(self, *, model: str, base_url: str = "https://generativelanguage.googleapis.com", api_key: str = "", timeout: float = 120.0) -> None:
        super().__init__()
        self.model = model
        self.base_url = base_url or "https://generativelanguage.googleapis.com"
        self.api_key = api_key
        self.timeout = timeout
        self._session: aiohttp.ClientSession | None = None

    def _ensure_session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession(
                timeout=aiohttp.ClientTimeout(total=self.timeout, sock_connect=20)
            )
        return self._session

    async def aclose(self) -> None:
        session, self._session = self._session, None
        if session is not None and not session.closed:
            await session.close()

    def _payload(self, ctx: PlanContext) -> dict:
        image_b64 = base64.b64encode(prepare_screen_jpeg(ctx.screen)).decode("ascii")
        parts: list[dict] = []
        if ctx.prev_screen is not None:
            prev_b64 = base64.b64encode(prepare_screen_jpeg(ctx.prev_screen)).decode("ascii")
            parts.append({"inlineData": {"mimeType": "image/jpeg", "data": prev_b64}})
        parts.append({"inlineData": {"mimeType": "image/jpeg", "data": image_b64}})
        parts.append({"text": build_history_text(ctx, normalized=True)})
        return {
            # Gemini locates things on a 0 to 1000 scale whatever the size of the picture.
            "systemInstruction": {"parts": [{"text": build_system_prompt(ctx, normalized=True)}]},
            "contents": [{"role": "user", "parts": parts}],
            "generationConfig": {"maxOutputTokens": THINKING_TOKEN_LIMIT, "responseMimeType": "application/json"},
        }

    async def stream_raw(self, ctx: PlanContext) -> AsyncIterator[str]:
        # Coordinates need converting, so wait for the whole proposal.
        yield _decode_inclusive("".join([chunk async for chunk in self._stream_text(ctx)]), ctx)

    async def _stream_text(self, ctx: PlanContext) -> AsyncIterator[str]:
        self.last_usage = Usage()
        if not self.api_key:
            raise ProviderError("No API key configured for Gemini.", hint="Set GEMINI_API_KEY or paste a key in Settings.")
        url = _generation_url(self.base_url, self.model, stream=True)
        try:
            session = self._ensure_session()
            async with session.post(url, allow_redirects=False, headers={"x-goog-api-key": self.api_key},
                                    json=self._payload(ctx)) as resp:
                await raise_for_status(resp, "Gemini")
                reply = _Reply(self.last_usage)
                streaming = resp.content_type != "application/json"
                if streaming:
                    async for raw in iter_sse_data(resp, strict=True):
                        if raw:
                            reply.accept(load_desktop_json(raw))
                else:
                    document = await read_desktop_json(resp, allow_array=True)
                    streaming = isinstance(document, list)
                    for event in document if streaming else [document]:
                        reply.accept(event)
                yield reply.result(streaming=streaming)
        except (aiohttp.ClientError, asyncio.TimeoutError) as exc:
            message = str(exc)
            if self.api_key:
                message = message.replace(self.api_key, "***").replace(quote(self.api_key, safe=""), "***")
            raise ProviderError(f"Could not reach Gemini: {message}") from exc

    async def complete_text(self, system: str, user: str, max_tokens: int = 256) -> str:
        if not self.api_key:
            raise ProviderError("No API key configured for Gemini.")
        payload = {
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": [{"role": "user", "parts": [{"text": user}]}],
            "generationConfig": {"maxOutputTokens": max(max_tokens, THINKING_TOKEN_LIMIT)},
        }
        timeout = aiohttp.ClientTimeout(total=20, sock_connect=8)
        url = _generation_url(self.base_url, self.model, stream=False)
        try:
            session = self._ensure_session()
            async with session.post(url, allow_redirects=False, headers={"x-goog-api-key": self.api_key},
                                    json=payload, timeout=timeout) as resp:
                await raise_for_status(resp, "Gemini")
                data = await read_desktop_json(resp)
        except (aiohttp.ClientError, asyncio.TimeoutError) as exc:
            message = str(exc)
            if self.api_key:
                message = message.replace(self.api_key, "***").replace(quote(self.api_key, safe=""), "***")
            raise ProviderError(f"Could not reach Gemini: {message}") from exc
        except ValueError as exc:
            raise ProviderError(f"Invalid JSON from Gemini: {exc}") from exc
        reply = _Reply(Usage())
        reply.accept(data)
        return reply.result(streaming=False)
