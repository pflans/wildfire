import json

import jsonschema
import pytest

import ai_prompts

FUNCTIONS = ["edit-findings", "summary"]


def test_each_function_runs_its_latest_version():
    assert ai_prompts.versions() == ["v1", "v2"]
    assert ai_prompts.versions("summary") == ["v1"]
    assert ai_prompts.latest_version("edit-findings") == "v2"
    assert ai_prompts.latest_version("summary") == "v1"
    # A release uses each function's latest version up to it.
    assert ai_prompts.version_for("edit-findings", "v1") == "v1"
    assert ai_prompts.version_for("summary", "v2") == "v1"
    with pytest.raises(ValueError):
        ai_prompts.load_prompt("summary", "v2")


@pytest.mark.parametrize("function", FUNCTIONS)
def test_load_prompt_fills_both_slots(function):
    prompt = ai_prompts.load_prompt(function)
    assert "{{style_guide}}" not in prompt
    assert "{{examples}}" not in prompt
    style_guide = (ai_prompts.PROMPTS_DIR / "v1" / "style-guide.md").read_text().strip()
    assert style_guide in prompt
    assert "Input:\n{" in prompt and "Output:\n{" in prompt


@pytest.mark.parametrize("function", FUNCTIONS)
def test_load_prompt_takes_only_the_text_after_the_rule(function):
    prompt = ai_prompts.load_prompt(function)
    assert prompt.startswith("You are ")
    assert "Template slots" not in prompt


@pytest.mark.parametrize("function", FUNCTIONS)
def test_load_prompt_drops_source_notes(function):
    examples = ai_prompts.load_examples(function)
    assert examples and all("_source" in e for e in examples)
    prompt = ai_prompts.load_prompt(function)
    assert "_source" not in prompt
    assert examples[0]["_source"] not in prompt


def test_render_examples_numbers_input_and_output():
    text = ai_prompts.render_examples([
        {"_source": "note", "input": {"a": 1}, "output": {"b": "é"}},
        {"input": {"a": 2}, "output": {"b": 3}},
    ])
    assert text == (
        '### Example 1\nInput:\n{\n  "a": 1\n}\n\nOutput:\n{\n  "b": "é"\n}\n\n'
        '### Example 2\nInput:\n{\n  "a": 2\n}\n\nOutput:\n{\n  "b": 3\n}'
    )


def test_examples_per_function():
    assert len(ai_prompts.load_examples("edit-findings")) == 3
    assert len(ai_prompts.load_examples("summary")) == 5


@pytest.mark.parametrize("function", FUNCTIONS)
def test_every_example_validates_against_its_schemas(function):
    input_schema = ai_prompts.load_schema(function, "input")
    output_schema = ai_prompts.load_schema(function, "output")
    for example in ai_prompts.load_examples(function):
        jsonschema.Draft202012Validator(input_schema).validate(example["input"])
        jsonschema.Draft202012Validator(output_schema).validate(example["output"])


def test_edit_examples_round_trip_item_keys():
    for example in ai_prompts.load_examples("edit-findings"):
        sent = [(i["id"], i["type"], i["number"]) for i in example["input"]["items"]]
        got = [(i["id"], i["type"], i["number"]) for i in example["output"]["items"]]
        assert sent == got


def test_unknown_function_or_version_raises():
    with pytest.raises(ValueError):
        ai_prompts.load_prompt("rewrite")
    with pytest.raises(ValueError):
        ai_prompts.load_prompt("summary", "v9")


def test_schemas_are_valid_draft_2020_12():
    for function in FUNCTIONS:
        for kind in ("input", "output"):
            schema = ai_prompts.load_schema(function, kind)
            assert schema["$schema"] == "https://json-schema.org/draft/2020-12/schema"
            jsonschema.Draft202012Validator.check_schema(schema)


@pytest.mark.parametrize("version", ["v1", "v2"])
def test_edit_examples_pass_the_app_checks(version):
    import ai_edit
    for example in ai_prompts.load_examples("edit-findings", version):
        for kind in ("input", "output"):
            jsonschema.Draft202012Validator(
                ai_prompts.load_schema("edit-findings", kind, version)).validate(example[kind])
        payload = {"notes": [], **example["input"]}  # the app always sends notes
        ai_edit.check_round_trip(payload, example["output"])
        ai_edit.check_facts(payload, example["output"])
    assert all("sections" in e["input"] for e in ai_prompts.load_examples("edit-findings", "v2"))
