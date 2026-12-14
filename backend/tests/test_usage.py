import json

from thrift_ai.usage import StreamTracker, Usage, summarize_json_response


def test_usage_reads_cache_breakdown_and_server_tools():
    usage = Usage()
    usage.update({
        "input_tokens": 10,
        "output_tokens": 20,
        "cache_creation_input_tokens": 300,
        "cache_read_input_tokens": 40,
        "cache_creation": {"ephemeral_5m_input_tokens": 100, "ephemeral_1h_input_tokens": 200},
        "server_tool_use": {"web_search_requests": 2},
        "speed": "fast",
        "inference_geo": "us",
    })
    assert (usage.cache_write_5m_tokens, usage.cache_write_1h_tokens) == (100, 200)
    assert usage.web_search_requests == 2
    assert usage.prompt_tokens == 10 + 40 + 300


def test_usage_without_breakdown_treats_cache_writes_as_5_minute():
    usage = Usage()
    usage.update({"cache_creation_input_tokens": 50})
    assert usage.cache_write_5m_tokens == 50


def test_json_error_response():
    body = json.dumps({"type": "error", "error": {"type": "rate_limit_error", "message": "x"}})
    assert summarize_json_response(body.encode()).error_type == "rate_limit_error"
    assert summarize_json_response(b"not json").error_type is None


def test_stream_tracker_handles_events_split_across_chunks():
    events = [
        {"type": "message_start", "message": {"model": "claude-haiku-5-5",
         "usage": {"input_tokens": 25, "output_tokens": 1, "cache_read_input_tokens": 5}}},
        {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "hi"}},
        {"type": "message_delta", "delta": {"stop_reason": "end_turn"}, "usage": {"output_tokens": 42}},
        {"type": "message_stop"},
    ]
    stream = b"".join(
        f"event: {e['type']}\r\ndata: {json.dumps(e)}\r\n\r\n".encode() for e in events
    )
    tracker = StreamTracker()
    for i in range(0, len(stream), 7):  # deliberately awkward chunk size
        tracker.feed(stream[i : i + 7])
    s = tracker.summary
    assert s.model == "claude-haiku-5-5"
    assert s.stop_reason == "end_turn"
    assert (s.usage.input_tokens, s.usage.output_tokens, s.usage.cache_read_tokens) == (25, 42, 5)
