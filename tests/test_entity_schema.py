from __future__ import annotations

from idp.entity_schema import (
    build_entity_type_descriptions,
    entity_type_names,
    load_entity_schema,
    update_entity_schema,
)
from idp.prompts import entity_system_prompt
from idp.vlm_client import _process_entity

EXPECTED = [
    "state_coat_of_arms", "armed_forces_emblem", "federal_executive_body",
    "military_unit", "position", "reference_data", "document_type",
    "document_date", "registration_number", "incoming_document_reference",
    "document_place", "access_restriction", "addressee", "approval_stamp",
    "resolution", "document_title", "document_text", "control_mark",
    "attachment_mark", "coordination_stamp", "visa", "seal", "copy_certification",
    "executor", "execution_and_filing", "receipt_mark", "document_reference",
    "signature", "electronic_signature",
]


def test_schema_is_exact_closed_29_in_requested_order():
    schema = load_entity_schema()
    assert schema["version"] == "entity-v2"
    assert schema["allow_new_types"] is False
    assert [item["name"] for item in schema["entity_types"]] == EXPECTED
    assert set(entity_type_names()) == set(EXPECTED)
    assert "other" not in entity_type_names()
    assert "person" not in entity_type_names()


def test_runtime_schema_update_cannot_add_types():
    before = build_entity_type_descriptions()
    update_entity_schema([{"name": "other", "description": "junk"}])
    assert build_entity_type_descriptions() == before
    assert "other" not in entity_type_names()


def test_entity_prompt_has_no_legacy_contradictions():
    prompt = entity_system_prompt()
    assert "There is no 'other' type" in prompt
    assert "Values longer than 150" not in prompt
    assert "PERSON NAMES" not in prompt
    for etype in EXPECTED:
        assert f"- {etype}:" in prompt


def test_entity_processing_rejects_unknown_type_and_keeps_long_text():
    source = "ПРИКАЗ\n\nПервый абзац содержательного текста.\nВторой абзац текста."
    unknown = _process_entity({"type": "person", "value": "И.И. Петров"}, source, 1)
    assert unknown is None
    text = _process_entity({
        "type": "document_text", "value": source,
        "evidence": source, "confidence": 0.9, "page": 1, "paragraph": 1,
    }, source, 1)
    assert text is not None
    assert "\n" in text["value"]
    assert text["type"] == "document_text"


def test_document_date_gets_iso_normalization():
    from idp.vlm_client import normalize_entities

    result = normalize_entities([{"type": "document_date", "value": "14.12.2026"}])
    assert result[0]["normalized_value"] == "2026-12-14"
