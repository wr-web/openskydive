"""Small async helpers for Server-Sent Events and HTTP error reporting."""

from __future__ import annotations

import asyncio
import codecs
import logging
import math
from typing import AsyncIterator

import aiohttp

from ..diagnostics import redact
from .base import ProviderError

logger = logging.getLogger("openskydive.providers")


async def iter_sse_data(resp: aiohttp.ClientResponse, *, strict: bool = False) -> AsyncIterator[str]:
    """Yield the payload of each ``data:`` SSE event.

    Supports CRLF line endings, comments, multi-line ``data:`` fields, and
    UTF-8 sequences split across network chunks.
    """
    decoder = codecs.getincrementaldecoder("utf-8")("strict" if strict else "replace")
    buffer = ""
    data_lines: list[str] = []

    def consume_line(line: str) -> str | None:
        line = line.rstrip("\r")
        if not line:
            if data_lines:
                payload = "\n".join(data_lines)
                data_lines.clear()
                return payload
            return None
        if line.startswith(":"):
            return None
        if line.startswith("data:"):
            data_lines.append(line[5:].strip())
        return None

    def decode(raw: bytes, *, final: bool = False) -> str:
        try:
            return decoder.decode(raw, final=final)
        except UnicodeDecodeError as exc:
            raise ProviderError("Invalid UTF-8 in response stream.") from exc

    async for raw in resp.content.iter_any():
        buffer += decode(raw)
        while "\n" in buffer:
            line, buffer = buffer.split("\n", 1)
            payload = consume_line(line)
            if payload is not None:
                yield payload
    buffer += decode(b"", final=True)
    if buffer:
        payload = consume_line(buffer)
        if payload is not None:
            yield payload
    if data_lines:
        payload = "\n".join(data_lines)
        data_lines.clear()
        yield payload


# Gemini reports a wrong key as 400, like a malformed request.
BAD_KEY = "api_key_invalid"
# Providers report an empty balance as 400, 402, 403 or 429.
_NO_CREDIT = ("insufficient_quota", "insufficient balance", "insufficient credit", "credit balance is too low", "arrearage")
_RETRYABLE_STATUSES = frozenset({429, 500, 502, 503, 504, 529})


async def raise_for_status(resp: aiohttp.ClientResponse, provider: str, hint: str = "") -> None:
    if 200 <= resp.status < 300:
        return
    # Redirect bodies can contain valid-looking proposals. Failure bodies and
    # status phrases are controlled by the remote endpoint and may echo requests.
    msg = f"{provider} API error {resp.status}"
    if resp.status >= 400:
        try:
            body = await resp.text(errors="replace")
        except (aiohttp.ClientError, asyncio.TimeoutError):
            body = ""
        # Only the local log gets the remote text, shortened and without credentials.
        logger.warning("%s. The service said: %s", msg, redact(body) or "(nothing)")
        body = body.lower()
    if resp.status in (400, 402, 403, 429):
        if resp.status == 402 or any(marker in body for marker in _NO_CREDIT):
            raise ProviderError(msg, hint="The account has no credit left. Add credit on the provider's website.", status=402)
        if BAD_KEY in body:
            raise ProviderError(msg, hint="Check the API key (environment variable or Settings → API key).", status=401)
    if 300 <= resp.status < 400:
        hint = hint or "Redirect refused. Configure the final API endpoint in Settings."
    if resp.status in (401, 403):
        hint = hint or "Check the API key (environment variable or Settings → API key)."
    elif resp.status == 404:
        hint = hint or "Check the model name and base URL in Settings."
    elif resp.status == 429:
        hint = hint or "Rate limited — wait a moment or try a faster/smaller model."
    retryable = resp.status in _RETRYABLE_STATUSES
    retry_after: float | None = None
    if retryable:
        raw_after = resp.headers.get("Retry-After")
        if raw_after:
            try:
                parsed_after = float(raw_after.strip())
                if math.isfinite(parsed_after) and parsed_after > 0:
                    retry_after = max(0.1, min(5.0, parsed_after))
            except ValueError:
                pass
    raise ProviderError(msg, hint=hint, status=resp.status, retryable=retryable, retry_after=retry_after)
