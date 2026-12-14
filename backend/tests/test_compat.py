import pytest

from thrift_ai.routing import compat


def _req(**extra):
    return {"model": "claude-haiku-4-5", "max_tokens": 100, "messages": [{"role": "user", "content": "hi"}], **extra}


def test_removes_sampling_and_switches_budget_thinking():
    out = compat.adapt(_req(temperature=0, top_p=0.9, thinking={"type": "enabled", "budget_tokens": 2000}), "claude-haiku-5-5")
    assert out.payload["model"] == "claude-haiku-5-5"
    assert "temperature" not in out.payload and "top_p" not in out.payload
    assert out.payload["thinking"] == {"type": "adaptive"}


def test_disabled_thinking_becomes_low_effort_on_opus_and_sonnet():
    out = compat.adapt(_req(thinking={"type": "disabled"}), "claude-opus-5-5")
    assert "thinking" not in out.payload
    assert out.payload["output_config"]["effort"] == "low"
    # Haiku 5.5 accepts disabled thinking, so it's left alone
    assert compat.adapt(_req(thinking={"type": "disabled"}), "claude-haiku-5-5").payload["thinking"] == {"type": "disabled"}


def test_forced_tool_choice_blocks_sonnet_and_opus_only():
    req = _req(tools=[{"name": "t", "input_schema": {"type": "object"}}], tool_choice={"type": "tool", "name": "t"})
    with pytest.raises(compat.Incompatible):
        compat.adapt(req, "claude-sonnet-5-5")
    assert compat.adapt(req, "claude-haiku-5-5").payload["tool_choice"]["type"] == "tool"


def test_prefill_is_incompatible():
    req = _req()
    req["messages"].append({"role": "assistant", "content": "{"})
    with pytest.raises(compat.Incompatible):
        compat.adapt(req, "claude-haiku-5-5")


def test_fast_mode_only_kept_on_opus():
    assert "speed" not in compat.adapt(_req(speed="fast"), "claude-sonnet-5-5").payload
    assert compat.adapt(_req(speed="fast"), "claude-opus-5-5").payload["speed"] == "fast"


def test_original_request_is_not_modified():
    req = _req(temperature=0.5)
    compat.adapt(req, "claude-opus-5-5")
    assert req["temperature"] == 0.5 and req["model"] == "claude-haiku-4-5"
