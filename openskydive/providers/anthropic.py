"""Anthropic Messages API provider with SSE streaming."""

from __future__ import annotations

import asyncio
import base64
from typing import AsyncIterator

import aiohttp

from .base import (
    THINKING_TOKEN_LIMIT, PlanContext, Provider, ProviderError, Usage, _to_int, build_history_text, build_system_prompt,
    prepare_screen_jpeg,
)
from .desktop_stream import VisibleText, load_desktop_json, read_desktop_json, validate_pixel_reply
from .sse import iter_sse_data, raise_for_status


def _messages_url(base_url: str) -> str:
    base = (base_url or "https://api.anthropic.com").rstrip("/")
    if base.endswith("/messages"):
        return base
    if base.endswith("/v1"):
        return base + "/messages"
    return base + "/v1/messages"


_THINKING = ("thinking", "redacted_thinking")


def _check_message(message: dict, *, initial: bool = False) -> None:
    if (not isinstance(message, dict) or message.get("type", "message") != "message"
            or message.get("role", "assistant") != "assistant" or message.get("error") is not None
            or not isinstance(message.get("content", []), list)):
        raise ProviderError("Invalid Anthropic message.")
    if initial and (message.get("content") or message.get("stop_reason") is not None):
        raise ProviderError("Invalid Anthropic stream start.")
    if message.get("stop_reason") not in (None, "end_turn"):
        raise ProviderError("Anthropic rejected or truncated the response.")


def _message_text(message: dict) -> str:
    _check_message(message)
    text = VisibleText()
    for block in message.get("content", []):
        if not isinstance(block, dict):
            raise ProviderError("Invalid Anthropic block.")
        if block.get("type") == "text":
            text.append(block.get("text"))
        elif block.get("type") not in _THINKING:
            raise ProviderError("Unexpected Anthropic content.")
    return text.result()


async def _stream_text(resp: aiohttp.ClientResponse, usage: Usage) -> str:
    """Accept only text from a complete assistant message, including its final stop."""
    text = VisibleText()
    started = ended = stopped = False
    block, index = None, 0
    async for raw in iter_sse_data(resp, strict=True):
        if not raw:
            continue
        event = load_desktop_json(raw)
        kind = event.get("type")
        if kind == "error" or event.get("error") is not None:
            raise ProviderError("Anthropic interrupted the response.")
        if kind == "ping":
            continue
        if kind == "message_start" and not started:
            message = event.get("message")
            _check_message(message, initial=True)
            counts = message.get("usage")
            if isinstance(counts, dict):
                usage.input_tokens = _to_int(counts.get("input_tokens"))
            started = True
            continue
        if not started or stopped:
            raise ProviderError("Unexpected Anthropic event order.")
        if kind == "message_stop" and ended:
            stopped = True
            continue
        if ended:
            raise ProviderError("Unexpected event after Anthropic stop reason.")
        if kind == "message_delta" and block is None:
            counts = event.get("usage")
            if isinstance(counts, dict):
                usage.output_tokens = _to_int(counts.get("output_tokens"), usage.output_tokens)
            delta = event.get("delta")
            if not isinstance(delta, dict) or delta.get("stop_reason") != "end_turn":
                raise ProviderError("Anthropic rejected or truncated the response.")
            ended = True
            continue
        if type(event.get("index")) is not int or event["index"] != index:
            raise ProviderError("Unexpected Anthropic block index.")
        if kind == "content_block_start" and block is None:
            content = event.get("content_block")
            block = content.get("type") if isinstance(content, dict) else None
            if block == "text":
                text.append(content.get("text", ""))
            elif block not in _THINKING:
                raise ProviderError("Unexpected Anthropic content.")
        elif kind == "content_block_delta" and block is not None:
            delta = event.get("delta")
            piece = delta.get("type") if isinstance(delta, dict) else None
            if block == "text" and piece == "text_delta":
                text.append(delta.get("text"))
            elif block not in _THINKING or piece not in ("thinking_delta", "signature_delta"):
                raise ProviderError("Unexpected Anthropic delta.")
        elif kind == "content_block_stop" and block is not None:
            block = None
            index += 1
        else:
            raise ProviderError("Unexpected Anthropic block order.")
    if not stopped:
        raise ProviderError("Incomplete Anthropic response stream.")
    return text.result()


class AnthropicProvider(Provider):
    name = "anthropic"

    def __init__(self, *, model: str, base_url: str = "https://api.anthropic.com", api_key: str = "", timeout: float = 120.0) -> None:
        super().__init__()
        self.model = model
        self.base_url = base_url or "https://api.anthropic.com"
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

    async def stream_raw(self, ctx: PlanContext) -> AsyncIterator[str]:
        self.last_usage = Usage()
        if not self.api_key:
            raise ProviderError("No API key configured for Anthropic.", hint="Set ANTHROPIC_API_KEY or paste a key in Settings.")
        image_b64 = base64.b64encode(prepare_screen_jpeg(ctx.screen)).decode("ascii")
        content: list[dict] = []
        if ctx.prev_screen is not None:
            prev_b64 = base64.b64encode(prepare_screen_jpeg(ctx.prev_screen)).decode("ascii")
            content.append({"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": prev_b64}})
        content.append({"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": image_b64}})
        content.append({"type": "text", "text": build_history_text(ctx)})
        payload = {
            "model": self.model,
            "max_tokens": THINKING_TOKEN_LIMIT,
            "system": [
                {
                    "type": "text",
                    "text": build_system_prompt(ctx),
                    "cache_control": {"type": "ephemeral"},
                }
            ],
            "messages": [{"role": "user", "content": content}],
            "stream": True,
        }
        headers = {
            "Content-Type": "application/json",
            "x-api-key": self.api_key,
            "anthropic-version": "2023-06-01",
            "Accept": "text/event-stream",
        }
        try:
            session = self._ensure_session()
            async with session.post(_messages_url(self.base_url), allow_redirects=False, headers=headers, json=payload) as resp:
                await raise_for_status(resp, "Anthropic")
                if resp.content_type == "application/json":
                    data = await read_desktop_json(resp)
                    usage = data.get("usage")
                    if isinstance(usage, dict):
                        self.last_usage = Usage(_to_int(usage.get("input_tokens")), _to_int(usage.get("output_tokens")))
                    text = _message_text(data)
                else:
                    text = await _stream_text(resp, self.last_usage)
                yield validate_pixel_reply(text)
        except (aiohttp.ClientError, asyncio.TimeoutError) as exc:
            raise ProviderError(f"Could not reach Anthropic: {exc}") from exc

    async def complete_text(self, system: str, user: str, max_tokens: int = 256) -> str:
        if not self.api_key:
            raise ProviderError("No API key configured for Anthropic.")
        payload = {
            "model": self.model,
            "max_tokens": max(max_tokens, THINKING_TOKEN_LIMIT),
            "system": system,
            "messages": [{"role": "user", "content": user}],
        }
        headers = {
            "Content-Type": "application/json",
            "x-api-key": self.api_key,
            "anthropic-version": "2023-06-01",
        }
        timeout = aiohttp.ClientTimeout(total=20, sock_connect=8)
        url = _messages_url(self.base_url)
        try:
            session = self._ensure_session()
            async with session.post(url, allow_redirects=False, headers=headers, json=payload, timeout=timeout) as resp:
                await raise_for_status(resp, "Anthropic")
                data = await read_desktop_json(resp)
        except (aiohttp.ClientError, asyncio.TimeoutError) as exc:
            raise ProviderError(f"Could not reach Anthropic: {exc}") from exc
        except ValueError as exc:
            raise ProviderError(f"Invalid JSON from Anthropic: {exc}") from exc
        return _message_text(data)
