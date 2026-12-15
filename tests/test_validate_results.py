from __future__ import annotations

import json
import sys
from pathlib import Path

from scripts.validate_results import main, validate_output


def _entity(entity_type: str = "document_title", value: str = "Название") -> dict:
    return {
        "type": entity_type,
        "value": value,
        "evidence": value,
        "page": 1,
        "paragraph": 1,
        "confidence": 0.95,
        "handwritten": False,
    }


def _write_valid_output(root: Path) -> None:
    (root / "txts").mkdir(parents=True)
    (root / "entities").mkdir()
    (root / "txts" / "Название.txt").write_text(
        "Название\n\nОсновное содержание документа.", encoding="utf-8",
    )
    payload = {
        "source": "doc.txt",
        "title": "Название",
        "title_evidence": "Название",
        "title_method": "vlm",
        "schema_version": "entity-v2",
        "entities": [_entity()],
    }
    (root / "entities" / "Название.json").write_text(
        json.dumps(payload, ensure_ascii=False), encoding="utf-8",
    )
    record = {
        "file": "doc.txt", "mode": "all", "status": "ok", "error": None,
        "txts": ["Название"], "entity_files": ["Название"],
        "documents": [{
            "title": "Название", "title_evidence": "Название",
            "title_method": "vlm", "rubricators": [],
        }],
    }
    (root / "results.jsonl").write_text(
        json.dumps(record, ensure_ascii=False) + "\n", encoding="utf-8",
    )


def test_validator_accepts_consistent_output_and_expected_manifest(tmp_path: Path):
    output = tmp_path / "output"
    input_root = tmp_path / "input"
    input_root.mkdir()
    _write_valid_output(output)
    (input_root / "doc.txt").write_text(
        "Название\n\nОсновное содержание документа.", encoding="utf-8",
    )
    expected = tmp_path / "expected.json"
    expected.write_text(json.dumps({
        "doc.txt": {
            "expected_title": "Название",
            "required": ["Основное содержание"],
            "forbidden": ["Министерство обороны"],
            "expected_entities": ["document_title"],
        },
    }, ensure_ascii=False), encoding="utf-8")

    report = validate_output(output, input_root=input_root, expected_path=expected)

    assert report["status"] == "ok", report["issues"]
    assert report["errors"] == 0
    assert report["expected"]["passed"] == 1
    assert report["expected"]["title_accuracy"] == 1.0
    assert report["expected"]["entity_type_recall"] == 1.0


def test_validator_rejects_missing_and_unexpected_input_sources(tmp_path: Path):
    output = tmp_path / "output"
    input_root = tmp_path / "input"
    input_root.mkdir()
    _write_valid_output(output)
    (input_root / "doc.txt").write_text("Название\n\nОсновное содержание документа.", encoding="utf-8")
    (input_root / "missing.pdf").write_bytes(b"coverage is checked without OCR")
    (input_root / "ignored.css").write_text("not a document", encoding="utf-8")

    report = validate_output(output, input_root=input_root)

    assert report["status"] == "failed"
    assert report["input_sources"] == 2
    assert report["successful_sources"] == 1
    assert "run.input_not_processed" in {issue["code"] for issue in report["issues"]}

    (input_root / "doc.txt").unlink()
    (input_root / "missing.pdf").unlink()
    report = validate_output(output, input_root=input_root)
    assert "run.source_not_in_input" in {issue["code"] for issue in report["issues"]}


def test_validator_detects_bad_text_schema_names_and_orphans(tmp_path: Path):
    output = tmp_path / "output"
    _write_valid_output(output)
    (output / "txts" / "Название.txt").write_text(
        "Министерство обороны Российской Федерации\n\nТекст документа.", encoding="utf-8",
    )
    payload_path = output / "entities" / "Название.json"
    payload = json.loads(payload_path.read_text(encoding="utf-8"))
    payload["schema_version"] = "old"
    payload["entities"] = [_entity("person", "Иванов")]
    payload_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    (output / "txts" / "orphan.txt").write_text("Посторонний текст документа.", encoding="utf-8")

    report = validate_output(output)
    codes = {issue["code"] for issue in report["issues"]}

    assert report["status"] == "failed"
    assert {
        "text.service_header", "entities.schema_version", "entity.unknown_type",
        "entity.evidence_not_in_source", "artifact.unreferenced_txt",
    } <= codes


def test_validator_cli_exit_codes_and_atomic_report(tmp_path: Path, monkeypatch):
    output = tmp_path / "output"
    _write_valid_output(output)
    monkeypatch.setattr(sys, "argv", ["validate_results.py", "--output", str(output)])
    assert main() == 0
    report_path = output / "quality_report.json"
    assert json.loads(report_path.read_text(encoding="utf-8"))["status"] == "ok"
    assert not (output / "quality_report.json.tmp").exists()

    (output / "results.jsonl").write_text("{bad json}\n", encoding="utf-8")
    assert main() == 1
    assert json.loads(report_path.read_text(encoding="utf-8"))["status"] == "failed"


def _expected_with_both_kinds(path: Path) -> None:
    path.write_text(json.dumps({
        "doc.txt": {
            "expected_title": "Название",
            "required": ["Основное содержание"],
            "forbidden": ["Министерство обороны"],
            "expected_entities": ["document_title"],
        },
    }, ensure_ascii=False), encoding="utf-8")


def test_expected_text_mode_does_not_require_entity_json(tmp_path: Path):
    output = tmp_path / "output"
    _write_valid_output(output)
    (output / "entities" / "Название.json").unlink()
    record_path = output / "results.jsonl"
    record = json.loads(record_path.read_text(encoding="utf-8"))
    record["mode"] = "text"
    record.pop("entity_files")
    record_path.write_text(json.dumps(record, ensure_ascii=False) + "\n", encoding="utf-8")
    expected = tmp_path / "expected.json"
    _expected_with_both_kinds(expected)

    report = validate_output(output, expected_path=expected, mode="text")

    assert report["status"] == "ok", report["issues"]
    assert report["expected"]["required_snippets_found"] == 1
    assert report["expected"]["expected_entity_types"] == 0


def test_expected_entities_mode_does_not_require_txt(tmp_path: Path):
    output = tmp_path / "output"
    _write_valid_output(output)
    (output / "txts" / "Название.txt").unlink()
    record_path = output / "results.jsonl"
    record = json.loads(record_path.read_text(encoding="utf-8"))
    record["mode"] = "entities"
    record.pop("txts")
    record_path.write_text(json.dumps(record, ensure_ascii=False) + "\n", encoding="utf-8")
    expected = tmp_path / "expected.json"
    _expected_with_both_kinds(expected)

    report = validate_output(output, expected_path=expected, mode="entities")

    assert report["status"] == "ok", report["issues"]
    assert report["expected"]["required_snippets"] == 0
    assert report["expected"]["entity_type_recall"] == 1.0


def _change_source_to_pdf(output: Path) -> None:
    payload_path = output / "entities" / "Название.json"
    payload = json.loads(payload_path.read_text(encoding="utf-8"))
    payload["source"] = "doc.pdf"
    payload_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    record_path = output / "results.jsonl"
    record = json.loads(record_path.read_text(encoding="utf-8"))
    record["file"] = "doc.pdf"
    record_path.write_text(json.dumps(record, ensure_ascii=False) + "\n", encoding="utf-8")


def test_pdf_evidence_checked_against_ocr_derived_txt_not_text_layer(tmp_path: Path):
    output = tmp_path / "output"
    input_root = tmp_path / "input"
    input_root.mkdir()
    _write_valid_output(output)
    _change_source_to_pdf(output)
    (input_root / "doc.pdf").write_bytes(b"not a real PDF and must never be parsed")
    payload_path = output / "entities" / "Название.json"
    payload = json.loads(payload_path.read_text(encoding="utf-8"))
    payload["entities"][0]["evidence"] = "## Название"
    payload_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")

    report = validate_output(output, input_root=input_root)

    assert report["status"] == "ok", report["issues"]
    assert "entities.source_unavailable" not in {issue["code"] for issue in report["issues"]}


def test_pdf_quoted_title_evidence_matches_unquoted_clean_title(tmp_path: Path):
    output = tmp_path / "output"
    input_root = tmp_path / "input"
    input_root.mkdir()
    _write_valid_output(output)
    _change_source_to_pdf(output)
    (input_root / "doc.pdf").write_bytes(b"OCR is never replaced by the text layer")
    payload_path = output / "entities" / "Название.json"
    payload = json.loads(payload_path.read_text(encoding="utf-8"))
    payload["entities"][0]["evidence"] = '"Название"'
    payload_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")

    report = validate_output(output, input_root=input_root)

    assert report["status"] == "ok", report["issues"]
    payload["entities"][0]["evidence"] = '"Выдуманное название"'
    payload_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    report = validate_output(output, input_root=input_root)
    assert "entity.evidence_not_in_source" in {issue["code"] for issue in report["issues"]}


def test_pdf_cleaned_evidence_still_rejects_unverified_value(tmp_path: Path):
    output = tmp_path / "output"
    _write_valid_output(output)
    _change_source_to_pdf(output)
    payload_path = output / "entities" / "Название.json"
    payload = json.loads(payload_path.read_text(encoding="utf-8"))
    payload["entities"][0]["evidence"] = "Выдуманное название"
    payload_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")

    report = validate_output(output)

    assert "entity.evidence_not_in_source" in {issue["code"] for issue in report["issues"]}


def test_pdf_service_entity_is_checked_by_value_not_removed_from_clean_txt(tmp_path: Path):
    output = tmp_path / "output"
    _write_valid_output(output)
    _change_source_to_pdf(output)
    payload_path = output / "entities" / "Название.json"
    payload = json.loads(payload_path.read_text(encoding="utf-8"))
    payload["entities"].append(_entity("signature", "И.Иванов"))
    payload_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")

    report = validate_output(output)

    assert report["status"] == "ok", report["issues"]
