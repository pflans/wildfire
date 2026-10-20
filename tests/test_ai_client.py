import json
from types import SimpleNamespace

import pytest

import ai_client
import ai_prompts
import config

SUMMARY = ai_prompts.load_examples("summary")[0]
EDIT = ai_prompts.load_examples("edit-findings")[0]


def _response(output, stop_reason="end_turn", model="claude-sonnet-5-5"):
    text = output if isinstance(output, str) else json.dumps(output)
    return SimpleNamespace(
        stop_reason=stop_reason,
        model=model,
        content=[SimpleNamespace(type="thinking", thinking=""), SimpleNamespace(type="text", text=text)],
        usage=SimpleNamespace(input_tokens=120, output_tokens=80,
                              cache_read_input_tokens=3000, cache_creation_input_tokens=None),
    )


class FakeClient:
    def __init__(self, response):
        self.response = response
        self.calls = []
        self.messages = SimpleNamespace(create=self._create)

    def _create(self, **kwargs):
        self.calls.append(kwargs)
        return self.response


def _walk(node):
    if isinstance(node, dict):
        yield node
        for v in node.values():
            yield from _walk(v)
    elif isinstance(node, list):
        for v in node:
            yield from _walk(v)


def test_run_returns_output_and_metadata():
    client = FakeClient(_response(SUMMARY["output"]))
    result = ai_client.run("summary", SUMMARY["input"], client=client)
    assert result.output == SUMMARY["output"]
    assert result.prompt_version == "v1"
    assert result.model == "claude-sonnet-5-5"
    assert json.loads(result.user_message) == SUMMARY["input"]
    assert (result.input_tokens, result.output_tokens) == (120, 80)
    assert (result.cache_read_tokens, result.cache_write_tokens) == (3000, 0)


def test_run_sends_cached_system_prompt_and_report_json():
    client = FakeClient(_response(EDIT["output"]))
    ai_client.run("edit-findings", EDIT["input"], client=client, model="claude-opus-5-5")
    (call,) = client.calls
    assert call["model"] == "claude-opus-5-5"
    assert call["max_tokens"] == config.AI_MAX_TOKENS
    assert call["system"] == [{
        "type": "text",
        "text": ai_prompts.load_prompt("edit-findings", "v1"),
        "cache_control": {"type": "ephemeral"},
    }]
    assert call["messages"] == [{"role": "user", "content": json.dumps(EDIT["input"], indent=2, ensure_ascii=False)}]


@pytest.mark.parametrize("function", ["edit-findings", "summary"])
def test_schema_sent_has_no_schema_id_or_unsupported_keywords(function):
    example = ai_prompts.load_examples(function)[0]
    client = FakeClient(_response(example["output"]))
    ai_client.run(function, example["input"], client=client)
    fmt = client.calls[0]["output_config"]["format"]
    assert fmt["type"] == "json_schema"
    sent = fmt["schema"]
    assert "$schema" not in sent and "$id" not in sent
    for node in _walk(sent):
        assert not ai_client.UNSUPPORTED_KEYWORDS & set(node) - {"properties"}
    full = ai_prompts.load_schema(function, "output")
    assert sent["required"] == full["required"]
    assert set(sent["properties"]) == set(full["properties"])


def test_strip_keeps_properties_named_like_keywords():
    schema = {"type": "object", "properties": {"minimum": {"type": "integer", "minimum": 1}}}
    assert ai_client._strip_unsupported(schema) == {
        "type": "object", "properties": {"minimum": {"type": "integer"}}}


def test_invalid_output_raises():
    bad = dict(SUMMARY["output"], conclusion="")  # minLength 1, enforced only locally
    with pytest.raises(ai_client.AIResponseError, match="conclusion"):
        ai_client.run("summary", SUMMARY["input"], client=FakeClient(_response(bad)))


def test_missing_field_raises():
    bad = {k: v for k, v in EDIT["output"].items() if k != "flags"}
    with pytest.raises(ai_client.AIResponseError, match="flags"):
        ai_client.run("edit-findings", EDIT["input"], client=FakeClient(_response(bad)))


def test_non_json_output_raises():
    with pytest.raises(ai_client.AIResponseError, match="not JSON"):
        ai_client.run("summary", SUMMARY["input"], client=FakeClient(_response("Here is the summary")))


@pytest.mark.parametrize("stop_reason", ["refusal", "max_tokens", "pause_turn", None])
def test_refused_or_truncated_response_raises(stop_reason):
    client = FakeClient(_response(SUMMARY["output"], stop_reason=stop_reason))
    with pytest.raises(ai_client.AIResponseError, match=repr(stop_reason)):
        ai_client.run("summary", SUMMARY["input"], client=client)


def test_payload_not_matching_input_schema_raises():
    client = FakeClient(_response(SUMMARY["output"]))
    with pytest.raises(ai_client.AIInputError, match="input schema"):
        ai_client.run("summary", {"garbage": 1}, client=client)
    assert client.calls == []


def test_disabled_without_key(monkeypatch):
    monkeypatch.setattr(config, "AI_ENABLED", False)
    with pytest.raises(ai_client.AIDisabledError):
        ai_client.run("summary", SUMMARY["input"])


def test_client_uses_key_and_retries(monkeypatch):
    monkeypatch.setattr(config, "AI_ENABLED", True)
    monkeypatch.setattr(config, "ANTHROPIC_API_KEY", "sk-test")
    monkeypatch.setattr(config, "AI_MAX_RETRIES", 5)
    client = ai_client.make_client()
    assert client.api_key == "sk-test"
    assert client.max_retries == 5


def test_real_sdk_retries_overloaded_and_sends_request(monkeypatch):
    # Drive the real SDK over a mock transport: one 529 overloaded, then a success.
    import anthropic
    import httpx2

    requests = []

    def handler(request):
        requests.append(request)
        if len(requests) == 1:
            return httpx2.Response(529, json={"type": "error", "error": {"type": "overloaded_error", "message": "busy"}})
        return httpx2.Response(200, json={
            "id": "msg_1", "type": "message", "role": "assistant", "model": "claude-sonnet-5-5",
            "content": [{"type": "text", "text": json.dumps(SUMMARY["output"])}],
            "stop_reason": "end_turn", "stop_sequence": None,
            "usage": {"input_tokens": 5, "output_tokens": 6,
                      "cache_read_input_tokens": 7, "cache_creation_input_tokens": 8},
        })

    client = anthropic.Anthropic(
        api_key="sk-test", max_retries=2,
        http_client=anthropic.DefaultHttpxClient(transport=httpx2.MockTransport(handler)))
    monkeypatch.setattr(client, "_calculate_retry_timeout", lambda *a, **k: 0)
    result = ai_client.run("summary", SUMMARY["input"], client=client)

    assert len(requests) == 2
    assert requests[-1].url.path == "/v1/messages"
    body = json.loads(requests[-1].content)
    assert body["system"][0]["cache_control"] == {"type": "ephemeral"}
    assert "$schema" not in body["output_config"]["format"]["schema"]
    assert result.output == SUMMARY["output"]
    assert (result.cache_read_tokens, result.cache_write_tokens) == (7, 8)
