from __future__ import annotations

import json
from pathlib import Path

from idp.plaintext import to_plain_text
from idp.quality import (
    has_blocking_issues,
    validate_document_text,
    validate_entities,
    validate_mode_artifacts,
    validate_title,
)
from scripts.generate_test_documents import (
    LETTER,
    ORDER,
    REPORT,
    _manifest,
    generate_documents,
)


def _codes(issues):
    return {issue["code"] for issue in issues}


def test_quality_rules_reject_formatting_and_service_garbage():
    dirty = "# Заголовок\n\nСодержание\nГлава 1 ....... 3\n\nСтраница 1 из 2\n\nТекст.\n\nСписок литературы\n1. Книга."
    codes = _codes(validate_document_text(dirty))
    assert {"text.markdown", "text.page_marker", "text.toc_entry", "text.bibliography"} <= codes
    assert has_blocking_issues(validate_document_text(dirty))


def test_quality_rules_accept_clean_content():
    clean = "Методика проверки\n\nПроверка проводится по утвержденному плану.\n\n1. Зафиксировать результат.\n2. Оформить отчет."
    assert validate_document_text(clean) == []


def test_title_and_entity_evidence_are_mandatory():
    title_issues = validate_title(
        "Придуманная тема", source_text="Настоящий заголовок\n\nТекст.",
        evidence="Придуманная тема", method="vlm",
    )
    assert "title.not_in_source" in _codes(title_issues)

    source = "ПРИКАЗ от 14.12.2026"
    entities = [
        {"type": "other", "value": "что-то", "evidence": "", "page": 1, "paragraph": 1, "confidence": 0.8, "handwritten": False},
        {"type": "document_date", "value": "32.13.2026", "evidence": "отсутствует", "page": 0, "paragraph": -1, "confidence": 2, "handwritten": "no"},
    ]
    codes = _codes(validate_entities(entities, source_text=source))
    assert {
        "entity.unknown_type", "entity.no_evidence", "entity.evidence_not_in_source",
        "entity.bad_page", "entity.bad_paragraph", "entity.bad_confidence",
        "entity.bad_handwritten", "entity.impossible_date",
    } <= codes


def test_mode_rules_forbid_mixed_outputs(tmp_path: Path):
    txt = tmp_path / "a.txt"
    entity = tmp_path / "a.json"
    assert _codes(validate_mode_artifacts("text", [txt], [entity])) == {"mode.entities_unexpected"}
    assert _codes(validate_mode_artifacts("entities", [txt], [])) == {"mode.entities_missing", "mode.text_unexpected"}
    assert validate_mode_artifacts("all", [txt], [entity]) == []


def test_generated_order_cleaning_keeps_body_not_requisites():
    cleaned = to_plain_text(ORDER)
    for required in _manifest()["order_source.txt"]["required"]:
        assert required in cleaned
    for forbidden in _manifest()["order_source.txt"]["forbidden"]:
        assert forbidden not in cleaned
    assert validate_document_text(cleaned) == []


def test_generated_report_cleaning_removes_toc_bibliography_and_imprint():
    cleaned = to_plain_text(REPORT)
    expected = _manifest()["report_source.txt"]
    for required in expected["required"]:
        assert required in cleaned
    for forbidden in expected["forbidden"]:
        assert forbidden not in cleaned
    assert validate_document_text(cleaned) == []


def test_generated_letter_cleaning_removes_header_and_signatures():
    cleaned = to_plain_text(LETTER)
    expected = _manifest()["letter_source.txt"]
    for required in expected["required"]:
        assert required in cleaned
    for forbidden in expected["forbidden"]:
        assert forbidden not in cleaned


def test_generator_writes_documents_and_manifest(tmp_path: Path):
    manifest = generate_documents(tmp_path)
    assert len(manifest) == 7
    assert json.loads((tmp_path / "expected.json").read_text(encoding="utf-8")).keys() == manifest.keys()
    for name in manifest:
        assert (tmp_path / name).stat().st_size > 0
    assert len(manifest["order_source.txt"]["expected_entities"]) == 29


def test_generic_periodical_issue_header_removed_and_rejected():
    header = "Военный вестник № 11/2026"
    body = "Отчет о проверке\n\nПроверка подтвердила полноту учетных данных."
    assert "text.service_header" in _codes(validate_document_text(header + "\n\n" + body))
    cleaned = to_plain_text(header + "\n\n" + body)
    assert "Военный вестник" not in cleaned
    assert "Проверка подтвердила" in cleaned
