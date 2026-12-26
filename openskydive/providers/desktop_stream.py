"""Validate desktop response envelopes, visible text and Chat Completions calls."""

from __future__ import annotations

import json
import re
from io import StringIO
from typing import Any

from ..protocol import ProtocolError, canonicalize_key_chord, validate_norm1000_action
from .base import ProviderError

MAX_ARGUMENT_CHARS = 128 * 1024
_COORDS = ("x", "y", "to_x", "to_y")
_FIELDS = {*_COORDS, "type", "text", "keys", "amount", "axis", "fingers", "duration_ms", "shape", "label"}


def _unique_object(items: list[tuple[str, Any]]) -> dict[str, Any]:
    obj = dict(items)
    if len(items) != len(obj):
        raise ProviderError("Duplicate field in desktop response.")
    return obj


def _reject_constant(value: str) -> None:
    raise ProviderError(f"Invalid number {value} in desktop response.")


def load_response_document(text: str) -> Any:
    """Preserve Gemini's array transport without allowing duplicate object fields."""
    try:
        return json.loads(text, object_pairs_hook=_unique_object, parse_constant=_reject_constant)
    except (ValueError, RecursionError) as exc:
        raise ProviderError("Invalid JSON in desktop response.") from exc


def load_desktop_json(text: str) -> dict[str, Any]:
    data = load_response_document(text)
    if not isinstance(data, dict):
        raise ProviderError("Expected a desktop response object.")
    return data


def unwrap_json_reply(text: str) -> str:
    """Accept one optional code fence around the entire model reply."""
    fenced = re.fullmatch(r"\s*```(?:json)?\s*(\{.*\})\s*```\s*", text, flags=re.S | re.I)
    return fenced[1] if fenced else text


def validate_pixel_reply(text: str) -> str:
    """Validate the full document before the controller can scan an action prefix."""
    if "{" not in text:  # Plain text probes cannot contain an action object.
        return text
    body = unwrap_json_reply(text)
    data = load_desktop_json(body)
    if data.get("action") is not None and data.get("actions") is not None:
        raise ProviderError("Ambiguous desktop action reply.")
    return body


async def read_desktop_json(resp: Any, *, allow_array: bool = False) -> Any:
    """Decode a complete JSON response strictly as UTF-8 without honoring declared charsets."""
    try:
        raw = (await resp.read()).decode("utf-8", errors="strict")
    except UnicodeDecodeError as exc:
        raise ProviderError("Invalid UTF-8 in desktop response.") from exc
    return load_response_document(raw) if allow_array else load_desktop_json(raw)


class VisibleText:
    """Hold bounded text until the provider validates the entire reply."""

    def __init__(self) -> None:
        self._text = StringIO()

    def append(self, text: Any) -> None:
        if not isinstance(text, str) or self._text.tell() + len(text) > MAX_ARGUMENT_CHARS:
            raise ProviderError("Invalid or oversized desktop response text.")
        self._text.write(text)

    def result(self) -> str:
        text = self._text.getvalue()
        if not text.strip():
            raise ProviderError("The provider returned no visible text.")
        return text


class UnexpectedDesktopFields(ProviderError):
    """A single action included fields belonging to other action kinds."""


def validate_desktop_step(step: Any, *, vision_only: bool) -> dict[str, Any]:
    """Return an inclusive-coordinate step with a canonical key chord."""
    if isinstance(step, dict):
        step = {k: v for k, v in step.items() if v is not None}
    if (not isinstance(step, dict) or step.keys() - _FIELDS or not isinstance(step.get("type"), str)
            or step["type"] == "noop"):
        raise ProviderError("Invalid desktop step.")
    if vision_only and step.get("type") == "open_app":
        raise ProviderError("Screen-only mode does not permit launching apps directly.")
    check = dict(step)
    try:
        if step.get("type") == "key":
            if not isinstance(step.get("keys"), str):
                raise ProviderError("Missing desktop key chord.")
            check["keys"] = canonicalize_key_chord(step["keys"])
        if step.get("type") == "scroll":
            raw_amount = step.get("amount")
            if type(raw_amount) is int and 50 < abs(raw_amount) <= 5000:
                sign = 1 if raw_amount > 0 else -1
                clamped = sign * max(3, min(50, round(abs(raw_amount) / 40)))
                step = {**step, "amount": clamped}
                check["amount"] = clamped
        valid = validate_norm1000_action(check)
        if step["type"] == "open_app" and valid["text"] != step["text"].strip():
            raise ProviderError("Desktop launch target exceeds the size limit.")
        if check.keys() - valid.keys() - {"label"}:
            raise UnexpectedDesktopFields("Unexpected fields for this desktop action.")
        if "label" in step and not isinstance(step["label"], str):
            raise ProviderError("Invalid action label.")
        if step.get("type") == "wait":
            if step["duration_ms"] > 30000:
                raise ProviderError("Desktop wait exceeds 15000 ms.")
            if step["duration_ms"] > 15000:
                step = {**step, "duration_ms": 15000}
    except ProtocolError as exc:
        raise ProviderError(f"Invalid desktop step: {exc}") from exc
    return {**step, "keys": valid["keys"]} if step["type"] == "key" else step


class DesktopCall:
    """Accumulate a bounded call. A valid prefix never authorizes an action."""

    def __init__(self, *, vision_only: bool) -> None:
        self.vision_only = vision_only
        self.call_id = ""
        self.name = ""
        self._args = StringIO()

    def feed(self, calls: Any) -> None:
        if not isinstance(calls, list) or len(calls) != 1 or not isinstance(calls[0], dict):
            raise ProviderError("Expected one desktop tool call.")
        call = calls[0]
        index = call.get("index", 0)
        if type(index) is not int or index != 0 or call.get("type") not in (None, "function"):
            raise ProviderError("Unexpected tool call index or type.")
        call_id = call.get("id")
        if call_id is not None and call_id != "":
            if not isinstance(call_id, str) or len(call_id) > 512 or (self.call_id and self.call_id != call_id):
                raise ProviderError("Invalid or changing desktop tool call ID.")
            self.call_id = call_id
        fn = call.get("function")
        if not isinstance(fn, dict):
            raise ProviderError("Missing desktop function.")
        name, fragment = fn.get("name"), fn.get("arguments")
        if any(value is not None and not isinstance(value, str) for value in (name, fragment)):
            raise ProviderError("Invalid desktop function delta.")
        self.name += name or ""
        if not "desktop".startswith(self.name):
            raise ProviderError("Unexpected function, expected desktop.")
        if self._args.tell() + len(fragment or "") > MAX_ARGUMENT_CHARS:
            raise ProviderError("Desktop arguments exceed the size limit.")
        self._args.write(fragment or "")

    def finish(self) -> dict[str, Any]:
        if self.name != "desktop":
            raise ProviderError("Incomplete desktop tool call.")
        return decode_desktop(self._args.getvalue(), vision_only=self.vision_only)


def decode_desktop(text: str, *, vision_only: bool) -> dict[str, Any]:
    """Validate the same complete proposal for HTTP tools and Codex structured output."""
    if len(text) > MAX_ARGUMENT_CHARS:
        raise ProviderError("Desktop arguments exceed the size limit.")
    data = load_desktop_json(text)
    if data.keys() - {"thought", "message", "steps"} or any(
        not isinstance(data[key], str) for key in ("thought", "message") if key in data
    ):
        raise ProviderError("Unexpected desktop arguments.")
    steps = data.get("steps")
    if not isinstance(steps, list) or len(steps) != 1:
        raise ProviderError("Expected exactly one desktop step.")
    steps[0] = validate_desktop_step(steps[0], vision_only=vision_only)
    return data
