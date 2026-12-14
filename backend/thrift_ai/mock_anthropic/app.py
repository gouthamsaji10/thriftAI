"""A fake Anthropic Messages API for development and tests. It costs nothing to call.

It answers in the same shapes as the real API (JSON and streamed events) with made-up
text and token counts of roughly 4 characters per token.

Put one of these anywhere in the last user message to simulate things:
  [mock:error:429]  rate limited        [mock:error:500]  server error
  [mock:error:529]  overloaded          [mock:cache]      pretend most of the prompt was a cache hit
  [mock:error:529:claude-haiku-5-5]     fail only when sent to that model
  [mock:refuse:claude-haiku-5-5]        that model declines (stop_reason "refusal")

It also plays the router's Haiku check. Its verdict comes from a marker in the request:
  [mock:judge:coding:hard]                   a known task type and difficulty
  [mock:judge:new:Diagram creation:medium]   a brand-new task type
  [mock:judge:fail]                          the check fails
Without a marker it answers "chat", medium.
"""

from __future__ import annotations

import asyncio
import json
import math
import os
import re
import uuid
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, StreamingResponse

app = FastAPI(title="Mock Anthropic API")

ERRORS = {
    429: "rate_limit_error",
    500: "api_error",
    529: "overloaded_error",
}
ERROR_PATTERN = re.compile(r"\[mock:error:(\d{3})(?::([\w.-]+))?\]")
REFUSE_PATTERN = re.compile(r"\[mock:refuse:([\w.-]+)\]")
JUDGE_PATTERN = re.compile(r"\[mock:judge:([^\]:]+)(?::([^\]:]+))?(?::(easy|medium|hard))?\]")
JUDGE_MARKER = "THRIFT_ROUTER_CLASSIFIER"
STREAM_DELAY_SECONDS = float(os.environ.get("THRIFT_MOCK_STREAM_DELAY_MS", "0")) / 1000


def _error(status: int, error_type: str, message: str) -> JSONResponse:
    return JSONResponse(
        status_code=status,
        content={"type": "error", "error": {"type": error_type, "message": message}},
    )


def _tokens(text: str) -> int:
    return max(1, math.ceil(len(text) / 4))


def _last_user_text(messages: list[Any]) -> str:
    for message in reversed(messages):
        if isinstance(message, dict) and message.get("role") == "user":
            content = message.get("content")
            if isinstance(content, str):
                return content
            if isinstance(content, list):
                return " ".join(
                    block.get("text", "")
                    for block in content
                    if isinstance(block, dict) and block.get("type") == "text"
                )
    return ""


def _validate(payload: Any) -> str | None:
    if not isinstance(payload, dict):
        return "Request body must be a JSON object."
    if not isinstance(payload.get("model"), str):
        return "model: field required"
    if not isinstance(payload.get("max_tokens"), int) or payload["max_tokens"] < 1:
        return "max_tokens: must be a positive integer"
    if not isinstance(payload.get("messages"), list) or not payload["messages"]:
        return "messages: at least one message is required"
    return None


def _prompt_tokens(payload: dict) -> int:
    return _tokens(json.dumps(payload.get("system", "")) + json.dumps(payload["messages"]))


@app.post("/v1/messages")
async def create_message(request: Request):
    if not request.headers.get("x-api-key"):
        return _error(401, "authentication_error", "x-api-key header is required")
    try:
        payload = await request.json()
    except ValueError:
        return _error(400, "invalid_request_error", "Request body must be valid JSON.")
    if problem := _validate(payload):
        return _error(400, "invalid_request_error", problem)

    user_text = _last_user_text(payload["messages"])
    model = payload["model"]
    is_judge = JUDGE_MARKER in json.dumps(payload.get("system", ""))

    if is_judge and "[mock:judge:fail]" in user_text:
        return _error(500, "api_error", "Simulated failure of the router check.")
    if not is_judge:
        for match in ERROR_PATTERN.finditer(user_text):
            status, only_for = int(match.group(1)), match.group(2)
            if status in ERRORS and (only_for is None or only_for == model):
                return _error(status, ERRORS[status], f"Simulated {status} from the mock.")

    refused = not is_judge and any(m.group(1) == model for m in REFUSE_PATTERN.finditer(user_text))
    if is_judge:
        reply = _judge_verdict(user_text)
    elif refused:
        reply = ""
    else:
        reply = f"[mock {model}] You said: {user_text[:200]}"
    prompt_tokens = _prompt_tokens(payload)
    cache_read = 0
    if "[mock:cache]" in user_text:
        cache_read = int(prompt_tokens * 0.9)
    input_tokens = prompt_tokens - cache_read

    output_tokens = _tokens(reply) if reply else 0
    stop_reason = "refusal" if refused else "end_turn"
    if output_tokens > payload["max_tokens"]:
        reply = reply[: payload["max_tokens"] * 4]
        output_tokens = payload["max_tokens"]
        stop_reason = "max_tokens"

    usage = {
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "cache_creation_input_tokens": 0,
        "cache_read_input_tokens": cache_read,
        "cache_creation": {"ephemeral_5m_input_tokens": 0, "ephemeral_1h_input_tokens": 0},
        "service_tier": "standard",
    }
    message_id = f"msg_mock_{uuid.uuid4().hex[:24]}"
    headers = {"request-id": f"req_mock_{uuid.uuid4().hex[:24]}"}

    if payload.get("stream") is True:
        return StreamingResponse(
            _stream(message_id, model, reply, usage, stop_reason),
            media_type="text/event-stream",
            headers=headers,
        )

    return JSONResponse(
        headers=headers,
        content={
            "id": message_id,
            "type": "message",
            "role": "assistant",
            "model": model,
            "content": [{"type": "text", "text": reply}] if reply else [],
            "stop_reason": stop_reason,
            "stop_sequence": None,
            "usage": usage,
        },
    )


def _judge_verdict(text: str) -> str:
    verdict = {"task_type": "chat", "new_task_name": "", "difficulty": "medium",
               "keywords": [], "reason": "mock default"}
    if match := JUDGE_PATTERN.search(text):
        first, second, difficulty = match.groups()
        if first == "new":
            verdict.update(task_type="new", new_task_name=second or "Mystery task",
                           keywords=[w.lower() for w in (second or "").split()][:3])
        else:
            verdict["task_type"] = first
            if second in ("easy", "medium", "hard"):
                difficulty = second
        verdict["difficulty"] = difficulty or "medium"
        verdict["reason"] = "mock verdict from marker"
    return json.dumps(verdict)


def _sse(event: str, data: dict) -> bytes:
    return f"event: {event}\ndata: {json.dumps(data)}\n\n".encode()


async def _stream(message_id: str, model: str, reply: str, usage: dict, stop_reason: str):
    start_usage = {**usage, "output_tokens": 1}
    yield _sse("message_start", {
        "type": "message_start",
        "message": {
            "id": message_id, "type": "message", "role": "assistant", "model": model,
            "content": [], "stop_reason": None, "stop_sequence": None, "usage": start_usage,
        },
    })
    yield _sse("content_block_start", {
        "type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""},
    })
    for word in re.findall(r"\S+\s*", reply):
        if STREAM_DELAY_SECONDS:
            await asyncio.sleep(STREAM_DELAY_SECONDS)
        yield _sse("content_block_delta", {
            "type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": word},
        })
    yield _sse("content_block_stop", {"type": "content_block_stop", "index": 0})
    yield _sse("message_delta", {
        "type": "message_delta",
        "delta": {"stop_reason": stop_reason, "stop_sequence": None},
        "usage": {"output_tokens": usage["output_tokens"]},
    })
    yield _sse("message_stop", {"type": "message_stop"})


@app.post("/v1/messages/count_tokens")
async def count_tokens(request: Request):
    try:
        payload = await request.json()
    except ValueError:
        return _error(400, "invalid_request_error", "Request body must be valid JSON.")
    if not isinstance(payload, dict) or not isinstance(payload.get("messages"), list):
        return _error(400, "invalid_request_error", "messages: field required")
    return {"input_tokens": _prompt_tokens(payload)}


@app.get("/healthz")
async def healthz() -> dict:
    return {"status": "ok"}
