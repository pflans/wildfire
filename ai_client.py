"""One validated Claude call per report for the AI edit and summary functions.

The system prompt is a frozen prompt version from `ai_prompts` (cached across reports); the
user message is the report JSON. The response is constrained to the function's output schema
and then validated locally against the full schema, because the API ignores keywords such as
`minLength` and `minimum`. Retries with exponential backoff on 429, 5xx and overloaded are done
by the SDK (`max_retries`).
"""
import json
from dataclasses import dataclass

import anthropic
import jsonschema

import ai_prompts
import config

# Schema keywords the structured-output backend does not support. They are removed from the
# schema sent to the API and still enforced by the local validation.
UNSUPPORTED_KEYWORDS = {"minLength", "maxLength", "minimum", "maximum", "multipleOf"}


class AIDisabledError(RuntimeError):
    """AI is switched off (no ANTHROPIC_API_KEY, or AI_ENABLED=0)."""


class AIInputError(ValueError):
    """The report payload does not match the function's input schema."""


class AIResponseError(RuntimeError):
    """The response was refused, cut off, or does not match the output schema."""


@dataclass(frozen=True)
class AIResult:
    output: dict
    prompt_version: str
    model: str
    user_message: str
    input_tokens: int
    output_tokens: int
    cache_read_tokens: int
    cache_write_tokens: int


def make_client() -> anthropic.Anthropic:
    if not config.AI_ENABLED:
        raise AIDisabledError("AI is disabled: set ANTHROPIC_API_KEY (and AI_ENABLED) to enable it")
    return anthropic.Anthropic(api_key=config.ANTHROPIC_API_KEY, max_retries=config.AI_MAX_RETRIES)


def _strip_unsupported(node):
    if isinstance(node, list):
        return [_strip_unsupported(n) for n in node]
    if not isinstance(node, dict):
        return node
    out = {}
    for key, value in node.items():
        if key in UNSUPPORTED_KEYWORDS:
            continue
        if key == "properties":
            # Keys here are property names, not keywords.
            out[key] = {name: _strip_unsupported(sub) for name, sub in value.items()}
        else:
            out[key] = _strip_unsupported(value)
    return out


def request_schema(function: str, version: str | None = None) -> dict:
    """The output schema as sent to the API: no top-level `$schema` / `$id`, and no
    unsupported constraint keywords."""
    schema = ai_prompts.load_schema(function, "output", version)
    schema = {k: v for k, v in schema.items() if k not in ("$schema", "$id")}
    return _strip_unsupported(schema)


def _first_error(schema: dict, instance) -> str | None:
    errors = sorted(jsonschema.Draft202012Validator(schema).iter_errors(instance), key=lambda e: list(e.path))
    if not errors:
        return None
    where = "/".join(str(p) for p in errors[0].path) or "(root)"
    return f"at {where}: {errors[0].message}"


def check_input(payload: dict, function: str, version: str | None = None) -> None:
    """Reject a payload the prompt cannot ground its output on."""
    error = _first_error(ai_prompts.load_schema(function, "input", version), payload)
    if error:
        raise AIInputError(f"payload fails the input schema {error}")


def parse_output(response, function: str, version: str | None = None) -> dict:
    """The JSON output of a response, validated against the full output schema."""
    if response.stop_reason != "end_turn":
        raise AIResponseError(f"response stopped with {response.stop_reason!r}")
    text = next((b.text for b in response.content if b.type == "text"), None)
    if text is None:
        raise AIResponseError("response has no text block")
    try:
        output = json.loads(text)
    except json.JSONDecodeError as e:
        raise AIResponseError(f"response is not JSON: {e}") from e
    error = _first_error(ai_prompts.load_schema(function, "output", version), output)
    if error:
        raise AIResponseError(f"response fails the output schema {error}")
    return output


def request_params(function: str, payload: dict, version: str, model: str | None = None) -> dict:
    """The Messages API parameters of one report: the frozen system prompt (cached across
    reports), the report JSON as the user message, and the output schema."""
    return {
        "model": model or config.AI_MODEL,
        "max_tokens": config.AI_MAX_TOKENS,
        "system": [{"type": "text", "text": ai_prompts.load_prompt(function, version),
                    "cache_control": {"type": "ephemeral"}}],
        "messages": [{"role": "user", "content": user_message(payload)}],
        "output_config": {"format": {"type": "json_schema",
                                     "schema": request_schema(function, version)}},
    }


def user_message(payload: dict) -> str:
    return json.dumps(payload, indent=2, ensure_ascii=False)


def result_from(response, function: str, version: str, payload: dict) -> AIResult:
    """The validated AIResult of a response (a Messages API response or a batch result's
    message) to the request built from payload."""
    output = parse_output(response, function, version)
    usage = response.usage
    return AIResult(
        output=output,
        prompt_version=version,
        model=response.model,
        user_message=user_message(payload),
        input_tokens=usage.input_tokens,
        output_tokens=usage.output_tokens,
        cache_read_tokens=usage.cache_read_input_tokens or 0,
        cache_write_tokens=usage.cache_creation_input_tokens or 0,
    )


def run(function: str, payload: dict, *, version: str | None = None,
        client: anthropic.Anthropic | None = None, model: str | None = None) -> AIResult:
    """Send one report to an AI function and return its validated output with provenance."""
    version = version or ai_prompts.latest_version(function)
    check_input(payload, function, version)
    params = request_params(function, payload, version, model)
    client = client or make_client()
    return result_from(client.messages.create(**params), function, version, payload)
