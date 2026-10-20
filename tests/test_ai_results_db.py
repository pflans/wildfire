"""AI result storage, provenance and staleness (#169)."""
import json

import pytest

import ai_client
import db

KEY = ("edit-findings", "v1", "claude-sonnet-5-5")


@pytest.fixture
def db_path(tmp_path):
    path = str(tmp_path / "ai.db")
    db.init_db(path)
    return path


@pytest.fixture
def report_id(db_path):
    return db.create_report(db_path, 101)


def _result(output=None, model="claude-sonnet-5-5", version="v1"):
    output = output if output is not None else {
        "items": [], "notes": [], "flags": ["Finding 1 is blank."],
    }
    return ai_client.AIResult(
        output=output, prompt_version=version, model=model,
        user_message=json.dumps({"items": []}), input_tokens=900, output_tokens=120,
        cache_read_tokens=4000, cache_write_tokens=0,
    )


def _save(db_path, report_id, input_hash="h1", function="edit-findings", **kwargs):
    return db.save_ai_result(db_path, report_id, function, _result(**kwargs), input_hash,
                             actor="ann")


def _actions(db_path, report_id):
    return [e["action"] for e in db.list_audit_events(db_path, report_id=report_id)]


def test_save_stores_output_and_provenance(db_path, report_id):
    result_id = _save(db_path, report_id)

    stored = db.get_ai_result(db_path, result_id)
    assert stored["report_id"] == report_id
    assert (stored["function"], stored["prompt_version"], stored["model"]) == KEY
    assert stored["input_hash"] == "h1"
    assert stored["output"]["flags"] == ["Finding 1 is blank."]
    assert stored["flags"] == ["Finding 1 is blank."]
    assert stored["user_message"] == '{"items": []}'
    assert (stored["input_tokens"], stored["output_tokens"]) == (900, 120)
    assert (stored["cache_read_tokens"], stored["cache_write_tokens"]) == (4000, 0)
    assert stored["status"] == "pending_review"
    assert stored["created_by"] == "ann"
    assert stored["created_at"]


def test_save_audits_the_run(db_path, report_id):
    result_id = _save(db_path, report_id)

    event = db.list_audit_events(db_path, report_id=report_id)[-1]
    assert (event["action"], event["entity_type"], event["entity_id"]) == (
        "ai.run", "ai_result", result_id)
    details = json.loads(event["details_json"])
    assert details["function"] == "edit-findings"
    assert details["input_hash"] == "h1"
    assert details["cache_read_tokens"] == 4000


def test_save_rejects_unknown_function_and_report(db_path, report_id):
    with pytest.raises(ValueError):
        _save(db_path, report_id, function="translate")
    with pytest.raises(db.NotFoundError):
        _save(db_path, report_id + 1)


def test_summary_result_has_no_flags(db_path, report_id):
    output = {"rating_band": "Low", "overall_risk": {"strengths": "a", "improvements": "b"},
              "conclusion": "c"}
    result_id = _save(db_path, report_id, function="summary", output=output)

    assert db.get_ai_result(db_path, result_id)["flags"] == []


def test_get_unknown_result_raises(db_path):
    with pytest.raises(db.NotFoundError):
        db.get_ai_result(db_path, 1)


# --- idempotency and staleness ---------------------------------------------------------------

def test_latest_result_is_per_key(db_path, report_id):
    assert db.latest_ai_result(db_path, report_id, *KEY) is None
    first = _save(db_path, report_id, "h1")
    second = _save(db_path, report_id, "h2")
    other_model = _save(db_path, report_id, "h3", model="claude-opus-5-5")
    other_version = _save(db_path, report_id, "h4", version="v2")

    assert db.latest_ai_result(db_path, report_id, *KEY)["id"] == second
    assert db.latest_ai_result(db_path, report_id, "edit-findings", "v1",
                               "claude-opus-5-5")["id"] == other_model
    assert db.latest_ai_result(db_path, report_id, "edit-findings", "v2",
                               "claude-sonnet-5-5")["id"] == other_version
    assert db.latest_ai_result(db_path, report_id, "summary", "v1", "claude-sonnet-5-5") is None
    assert first < second


def test_skip_when_current_and_run_again_with_force(db_path, report_id):
    assert db.needs_ai_run(db_path, report_id, *KEY, "h1")
    _save(db_path, report_id, "h1")

    assert db.is_current(db_path, report_id, *KEY, "h1")
    assert not db.needs_ai_run(db_path, report_id, *KEY, "h1")
    assert db.needs_ai_run(db_path, report_id, *KEY, "h1", force=True)


def test_changed_input_hash_is_not_current(db_path, report_id):
    _save(db_path, report_id, "h1")

    assert not db.is_current(db_path, report_id, *KEY, "h2")
    assert db.needs_ai_run(db_path, report_id, *KEY, "h2")


def test_only_the_latest_result_counts(db_path, report_id):
    _save(db_path, report_id, "h1")
    _save(db_path, report_id, "h2")

    assert not db.is_current(db_path, report_id, *KEY, "h1")
    assert db.is_current(db_path, report_id, *KEY, "h2")


def test_another_prompt_version_is_not_current(db_path, report_id):
    _save(db_path, report_id, "h1", version="v0")

    assert not db.is_current(db_path, report_id, *KEY, "h1")


# --- accept, reject and provenance states ----------------------------------------------------

FIELDS = {
    "item:marker-7:finding": ("dead tree by deck", "A dead tree stands next to the deck."),
    "note:comments": ("good siding", "The home has fire-resistant siding."),
}


def _accepted(db_path, report_id, input_hash="h1", fields=FIELDS):
    result_id = _save(db_path, report_id, input_hash)
    db.accept_ai_result(db_path, result_id, fields, actor="ann")
    return result_id


def _states(db_path, report_id, **hashes):
    current = {name.replace("_", "-"): value for name, value in hashes.items()}
    return {f: row["state"] for f, row in db.list_ai_fields(db_path, report_id, current).items()}


def test_accept_writes_ai_text_and_keeps_the_original(db_path, report_id):
    result_id = _accepted(db_path, report_id)

    fields = db.list_ai_fields(db_path, report_id)
    finding = fields["item:marker-7:finding"]
    assert finding["original_text"] == "dead tree by deck"
    assert finding["ai_text"] == finding["text"] == "A dead tree stands next to the deck."
    assert finding["updated_by"] == db.AI_ACTOR
    assert finding["result_id"] == result_id
    assert finding["function"] == "edit-findings"
    assert db.get_ai_result(db_path, result_id)["status"] == "accepted"
    event = db.list_audit_events(db_path, report_id=report_id)[-1]
    assert (event["action"], event["actor"]) == ("ai.accepted", "ann")
    assert json.loads(event["details_json"])["fields"] == sorted(FIELDS)


def test_accepted_fields_are_ai(db_path, report_id):
    _accepted(db_path, report_id)

    assert _states(db_path, report_id, edit_findings="h1") == {
        "item:marker-7:finding": "ai", "note:comments": "ai"}


def test_field_the_ai_never_wrote_is_human(db_path, report_id):
    assert db.field_state(None) == "human"
    assert db.list_ai_fields(db_path, report_id) == {}


def test_human_edit_makes_the_field_ai_edited_by_human(db_path, report_id):
    _accepted(db_path, report_id)

    db.edit_ai_field(db_path, report_id, "note:comments", "The siding is fiber cement.",
                     actor="bob")

    field = db.list_ai_fields(db_path, report_id, {"edit-findings": "h1"})["note:comments"]
    assert field["state"] == "ai-edited-by-human"
    assert field["text"] == "The siding is fiber cement."
    assert field["ai_text"] == "The home has fire-resistant siding."
    assert field["original_text"] == "good siding"
    assert field["updated_by"] == "bob"
    assert _actions(db_path, report_id)[-1] == "ai.field_edited"


def test_editing_to_the_same_text_changes_nothing(db_path, report_id):
    _accepted(db_path, report_id)
    before = _actions(db_path, report_id)

    db.edit_ai_field(db_path, report_id, "note:comments", "The home has fire-resistant siding.")

    assert _actions(db_path, report_id) == before
    assert _states(db_path, report_id)["note:comments"] == "ai"


def test_revert_puts_the_original_back_and_is_human(db_path, report_id):
    _accepted(db_path, report_id)

    db.revert_ai_field(db_path, report_id, "item:marker-7:finding", actor="bob")

    field = db.list_ai_fields(db_path, report_id)["item:marker-7:finding"]
    assert field["text"] == "dead tree by deck"
    assert field["ai_text"] == "A dead tree stands next to the deck."
    assert field["state"] == "human"
    event = db.list_audit_events(db_path, report_id=report_id)[-1]
    assert event["action"] == "ai.reverted"
    assert json.loads(event["details_json"])["after"] == "dead tree by deck"


def test_revert_without_original_text_raises(db_path, report_id):
    _accepted(db_path, report_id, fields={"summary:conclusion": (None, "In conclusion...")})

    with pytest.raises(db.ConflictError):
        db.revert_ai_field(db_path, report_id, "summary:conclusion")


def test_edit_or_revert_of_unknown_field_raises(db_path, report_id):
    with pytest.raises(db.NotFoundError):
        db.edit_ai_field(db_path, report_id, "note:comments", "x")
    with pytest.raises(db.NotFoundError):
        db.revert_ai_field(db_path, report_id, "note:comments")


def test_changed_inputs_mark_the_summary_stale(db_path, report_id):
    result_id = _save(db_path, report_id, "s1", function="summary", output={})
    db.accept_ai_result(db_path, result_id, {"summary:conclusion": (None, "In conclusion...")})

    assert _states(db_path, report_id, summary="s1") == {"summary:conclusion": "ai"}
    assert _states(db_path, report_id, summary="s2") == {"summary:conclusion": "stale"}
    # A function without a current hash is never stale.
    assert _states(db_path, report_id) == {"summary:conclusion": "ai"}


def test_human_edited_ai_text_is_stale_when_inputs_change(db_path, report_id):
    _accepted(db_path, report_id)
    db.edit_ai_field(db_path, report_id, "note:comments", "Edited.")

    assert _states(db_path, report_id, edit_findings="h2")["note:comments"] == "stale"


def test_staleness_never_calls_the_api(db_path, report_id, monkeypatch):
    def fail(*args, **kwargs):
        raise AssertionError("staleness must not call the API")
    monkeypatch.setattr(ai_client, "run", fail)
    monkeypatch.setattr(ai_client, "make_client", fail)
    _accepted(db_path, report_id)

    assert set(_states(db_path, report_id, edit_findings="h2").values()) == {"stale"}
    assert not db.is_current(db_path, report_id, *KEY, "h2")


def test_accepting_a_new_result_replaces_the_field(db_path, report_id):
    _accepted(db_path, report_id)
    db.edit_ai_field(db_path, report_id, "note:comments", "Edited.")

    second = _accepted(db_path, report_id, "h2",
                       fields={"note:comments": ("good siding", "The siding is good.")})

    field = db.list_ai_fields(db_path, report_id, {"edit-findings": "h2"})["note:comments"]
    assert (field["text"], field["result_id"], field["state"]) == (
        "The siding is good.", second, "ai")


def test_fields_can_be_accepted_one_at_a_time(db_path, report_id):
    result_id = _save(db_path, report_id)
    for field, texts in FIELDS.items():
        db.accept_ai_result(db_path, result_id, {field: texts})

    assert set(db.list_ai_fields(db_path, report_id)) == set(FIELDS)


def test_reject_keeps_the_report_text(db_path, report_id):
    result_id = _save(db_path, report_id)

    db.reject_ai_result(db_path, result_id, actor="ann")

    assert db.get_ai_result(db_path, result_id)["status"] == "rejected"
    assert db.list_ai_fields(db_path, report_id) == {}
    assert _actions(db_path, report_id)[-1] == "ai.rejected"
    with pytest.raises(db.ConflictError):
        db.accept_ai_result(db_path, result_id, FIELDS)
    with pytest.raises(db.ConflictError):
        db.reject_ai_result(db_path, result_id)


def test_ai_text_equal_to_the_original_is_ai(db_path, report_id):
    _accepted(db_path, report_id, fields={"note:comments": ("Same text.", "Same text.")})

    assert _states(db_path, report_id, edit_findings="h1") == {"note:comments": "ai"}
