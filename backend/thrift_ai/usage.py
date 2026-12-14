"""Reading token usage out of Anthropic responses, both plain JSON and streamed (SSE)."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any


@dataclass
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0
    cache_write_5m_tokens: int = 0
    cache_write_1h_tokens: int = 0
    cache_read_tokens: int = 0
    web_search_requests: int = 0
    speed: str | None = None
    inference_geo: str | None = None

    @property
    def prompt_tokens(self) -> int:
        """Everything that counts as prompt length for long-prompt pricing."""
        return (
            self.input_tokens
            + self.cache_read_tokens
            + self.cache_write_5m_tokens
            + self.cache_write_1h_tokens
        )

    def update(self, data: dict[str, Any] | None) -> None:
        """Apply an Anthropic `usage` object. Fields that are missing or null are left alone,
        because streamed message_delta events only repeat some of them."""
        if not isinstance(data, dict):
            return

        def num(key: str) -> int | None:
            value = data.get(key)
            return value if isinstance(value, int) else None

        if (v := num("input_tokens")) is not None:
            self.input_tokens = v
        if (v := num("output_tokens")) is not None:
            self.output_tokens = v
        if (v := num("cache_read_input_tokens")) is not None:
            self.cache_read_tokens = v

        breakdown = data.get("cache_creation")
        if isinstance(breakdown, dict):
            self.cache_write_5m_tokens = int(breakdown.get("ephemeral_5m_input_tokens") or 0)
            self.cache_write_1h_tokens = int(breakdown.get("ephemeral_1h_input_tokens") or 0)
        elif (v := num("cache_creation_input_tokens")) is not None:
            # No breakdown given: the default cache lifetime is 5 minutes.
            self.cache_write_5m_tokens = v
            self.cache_write_1h_tokens = 0

        server_tools = data.get("server_tool_use")
        if isinstance(server_tools, dict) and isinstance(server_tools.get("web_search_requests"), int):
            self.web_search_requests = server_tools["web_search_requests"]

        if isinstance(data.get("speed"), str):
            self.speed = data["speed"]
        if isinstance(data.get("inference_geo"), str):
            self.inference_geo = data["inference_geo"]


@dataclass
class ResponseSummary:
    """What the proxy needs to know about one finished response."""

    usage: Usage
    model: str | None = None
    stop_reason: str | None = None
    error_type: str | None = None


def summarize_json_response(body: bytes) -> ResponseSummary:
    summary = ResponseSummary(usage=Usage())
    try:
        data = json.loads(body)
    except (ValueError, UnicodeDecodeError):
        return summary
    if not isinstance(data, dict):
        return summary
    if data.get("type") == "error" and isinstance(data.get("error"), dict):
        summary.error_type = data["error"].get("type")
        return summary
    summary.model = data.get("model")
    summary.stop_reason = data.get("stop_reason")
    summary.usage.update(data.get("usage"))
    return summary


class StreamTracker:
    """Watches a server-sent-events stream as it passes through and collects usage.

    Bytes are passed to the client untouched; this only reads a copy. Chunks can split
    events anywhere, so incomplete events are buffered until their blank-line ending arrives.
    """

    def __init__(self) -> None:
        self.summary = ResponseSummary(usage=Usage())
        self._buffer = b""

    def feed(self, chunk: bytes) -> None:
        # Normalise line endings on the whole buffer: a "\r\n" can be split across chunks.
        self._buffer = (self._buffer + chunk).replace(b"\r\n", b"\n")
        while b"\n\n" in self._buffer:
            raw_event, self._buffer = self._buffer.split(b"\n\n", 1)
            self._handle_event(raw_event)

    def _handle_event(self, raw_event: bytes) -> None:
        data_lines = [
            line[5:].lstrip() for line in raw_event.split(b"\n") if line.startswith(b"data:")
        ]
        if not data_lines:
            return
        try:
            event = json.loads(b"\n".join(data_lines))
        except (ValueError, UnicodeDecodeError):
            return
        if not isinstance(event, dict):
            return

        kind = event.get("type")
        if kind == "message_start" and isinstance(event.get("message"), dict):
            message = event["message"]
            self.summary.model = message.get("model")
            self.summary.usage.update(message.get("usage"))
        elif kind == "message_delta":
            delta = event.get("delta")
            if isinstance(delta, dict) and delta.get("stop_reason"):
                self.summary.stop_reason = delta["stop_reason"]
            self.summary.usage.update(event.get("usage"))
        elif kind == "error" and isinstance(event.get("error"), dict):
            self.summary.error_type = event["error"].get("type")
