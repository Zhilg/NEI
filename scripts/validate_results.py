"""Revalidate saved TXT/JSON artifacts and optionally compare a test corpus.

Run inside the worker container, for example:
    python scripts/validate_results.py --output /output
    python scripts/validate_results.py --output /output --input /input \
        --expected /input/expected.json

The command never calls a VLM and never rewrites documents. It writes an atomic
``quality_report.json`` and returns 1 when at least one blocking issue is found.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from idp.quality import (  # noqa: E402
    QualityIssue,
    has_blocking_issues,
    summarize_issues,
    validate_document_text,
    validate_entities,
    validate_mode_artifacts,
    validate_title,
)


def _issue(code: str, severity: str, message: str, location: str) -> dict:
    return QualityIssue(code, severity, message, location).to_dict()


def _norm(text: object) -> str:
    return " ".join(str(text or "").split())


def _read_json(path: Path) -> object:
    return json.loads(path.read_text(encoding="utf-8"))


def _load_latest_records(path: Path, issues: list[dict]) -> list[dict]:
    if not path.is_file():
        issues.append(_issue("run.results_missing", "error", "Нет results.jsonl", str(path)))
        return []
    latest: dict[tuple[str, str], dict] = {}
    with path.open(encoding="utf-8") as handle:
        for line_number, line in enumerate(handle, 1):
            if not line.strip():
                continue
            location = f"{path}:line {line_number}"
            try:
                record = json.loads(line)
            except json.JSONDecodeError as exc:
                issues.append(_issue("run.bad_jsonl", "error", f"Битая JSONL-строка: {exc.msg}", location))
                continue
            if not isinstance(record, dict) or not str(record.get("file", "")).strip():
                issues.append(_issue("run.bad_record", "error", "Запись без имени исходного файла", location))
                continue
            mode = str(record.get("mode") or "text")
            if mode not in {"text", "entities", "all"}:
                issues.append(_issue("mode.invalid", "error", f"Неизвестный режим: {mode}", location))
                continue
            latest[(str(record["file"]), mode)] = record
    return list(latest.values())


def _safe_artifact(root: Path, stem: object, suffix: str, location: str, issues: list[dict]) -> Path | None:
    value = str(stem or "")
    if not value or value in {".", ".."} or Path(value).name != value or any(c in value for c in "/\\\x00"):
        issues.append(_issue("artifact.unsafe_path", "error", f"Небезопасное имя артефакта: {value!r}", location))
        return None
    return root / f"{value}{suffix}"


def _source_text(input_root: Path | None, source: str, location: str, issues: list[dict]) -> str | None:
    if input_root is None:
        return None
    candidate = (input_root / source).resolve()
    try:
        candidate.relative_to(input_root.resolve())
    except ValueError:
        issues.append(_issue("source.unsafe_path", "error", "Источник выходит за пределы input", location))
        return None
    if not candidate.is_file():
        issues.append(_issue("source.missing", "warning", "Исходный файл недоступен для проверки evidence", location))
        return None
    try:
        if candidate.suffix.lower() in {".txt", ".md"}:
            raw = candidate.read_bytes()
            for encoding in ("utf-8-sig", "utf-8", "cp1251", "utf-16"):
                try:
                    return raw.decode(encoding)
                except UnicodeDecodeError:
                    continue
            return raw.decode("utf-8", errors="replace")
        if candidate.suffix.lower() == ".pdf":
            # PDF никогда не сверяем со встроенным текстовым слоем: production
            # использует только OCR. В режиме all источником проверки служит TXT.
            return None
        if candidate.suffix.lower() == ".docx":
            from idp.docx_converter import extract_docx_text
            return extract_docx_text(candidate)
        if candidate.suffix.lower() in {".html", ".htm"}:
            from idp.html_converter import extract_html_text
            return extract_html_text(candidate)
    except Exception as exc:  # a validator must report, not abort the whole corpus
        issues.append(_issue("source.read_error", "warning", f"Не удалось прочитать источник: {exc}", location))
        return None
    return None


def _input_sources(input_root: Path) -> set[str]:
    """Return the same ordinary document files that the batch worker accepts."""
    from idp.worker import IGNORED_EXTENSIONS, SUPPORTED_EXTENSIONS

    return {
        path.relative_to(input_root).as_posix()
        for path in input_root.rglob("*")
        if path.is_file()
        and path.suffix.lower() in SUPPORTED_EXTENSIONS
        and path.suffix.lower() not in IGNORED_EXTENSIONS
    }


def validate_output(
    output_root: Path,
    *,
    input_root: Path | None = None,
    expected_path: Path | None = None,
    mode: str | None = None,
) -> dict:
    if mode not in {None, "text", "entities", "all"}:
        raise ValueError(f"Неизвестный режим проверки: {mode!r}")
    issues: list[dict] = []
    records = _load_latest_records(output_root / "results.jsonl", issues)
    referenced_txt: set[Path] = set()
    referenced_entities: set[Path] = set()
    by_source: dict[str, dict] = {}
    source_cache: dict[str, str | None] = {}

    for record in records:
        source = str(record["file"])
        mode = str(record.get("mode") or "text")
        location = f"record:{source}:{mode}"
        bucket = by_source.setdefault(source, {"txt": [], "entities": [], "titles": [], "records": []})
        bucket["records"].append(record)
        if record.get("status") == "error":
            issues.append(_issue("run.file_error", "error", str(record.get("error") or "Ошибка обработки"), location))
            continue
        if record.get("status") not in {"ok", "skip"}:
            issues.append(_issue("run.bad_status", "error", f"Неизвестный статус: {record.get('status')!r}", location))
            continue

        txt_paths: list[Path] = []
        entity_paths: list[Path] = []
        clean_sources: dict[str, str] = {}
        documents = record.get("documents") or []
        if not isinstance(documents, list):
            issues.append(_issue("run.bad_documents", "error", "documents должен быть массивом", location))
            documents = []
        for index, stem in enumerate(record.get("txts") or []):
            path = _safe_artifact(output_root / "txts", stem, ".txt", location, issues)
            if path is None:
                continue
            txt_paths.append(path)
            referenced_txt.add(path)
            if not path.is_file():
                issues.append(_issue("artifact.txt_missing", "error", "TXT из журнала не найден", str(path)))
                continue
            try:
                text = path.read_text(encoding="utf-8")
            except (OSError, UnicodeError) as exc:
                issues.append(_issue("artifact.txt_unreadable", "error", str(exc), str(path)))
                continue
            issues.extend(validate_document_text(text, location=str(path)))
            clean_sources[path.stem] = text
            bucket["txt"].append({"path": path, "text": text})
            if index < len(documents) and isinstance(documents[index], dict):
                info = documents[index]
                title = str(info.get("title") or "")
                evidence = str(info.get("title_evidence") or "")
                method = str(info.get("title_method") or "fallback")
                bucket["titles"].append(title)
                issues.extend(validate_title(
                    title,
                    source_text=evidence or title,
                    evidence=evidence,
                    method=method,
                    filename_stem=path.stem,
                    location=f"{location}:doc{index + 1}",
                ))

        for index, stem in enumerate(record.get("entity_files") or []):
            path = _safe_artifact(output_root / "entities", stem, ".json", location, issues)
            if path is None:
                continue
            entity_paths.append(path)
            referenced_entities.add(path)
            if not path.is_file():
                issues.append(_issue("artifact.entities_missing", "error", "JSON из журнала не найден", str(path)))
                continue
            try:
                payload = _read_json(path)
            except (OSError, UnicodeError, json.JSONDecodeError) as exc:
                issues.append(_issue("artifact.bad_entity_json", "error", str(exc), str(path)))
                continue
            if not isinstance(payload, dict):
                issues.append(_issue("artifact.bad_entity_payload", "error", "Корень JSON должен быть объектом", str(path)))
                continue
            if payload.get("schema_version") != "entity-v2":
                issues.append(_issue("entities.schema_version", "error", "Ожидалась схема entity-v2", str(path)))
            if payload.get("source") != source:
                issues.append(_issue("entities.source_mismatch", "error", "Источник JSON не совпадает с журналом", str(path)))
            title = str(payload.get("title") or "")
            evidence = str(payload.get("title_evidence") or "")
            method = str(payload.get("title_method") or "fallback")
            bucket["titles"].append(title)
            issues.extend(validate_title(
                title, source_text=evidence or title, evidence=evidence,
                method=method, filename_stem=path.stem, location=str(path),
            ))
            clean_source = clean_sources.get(path.stem)
            if clean_source is None and source not in source_cache:
                source_cache[source] = _source_text(input_root, source, str(path), issues)
            raw_source = clean_source if clean_source is not None else source_cache.get(source)
            if raw_source is None:
                issues.append(_issue(
                    "entities.source_unavailable", "warning",
                    "Evidence проверено структурно; исходный OCR-текст недоступен", str(path),
                ))
            entities = payload.get("entities")
            issues.extend(validate_entities(
                entities, source_text=raw_source or "", check_source=raw_source is not None,
                clean_evidence=clean_source is not None, location=str(path),
            ))
            bucket["entities"].append({"path": path, "payload": payload})

        if record.get("status") == "ok":
            issues.extend(validate_mode_artifacts(mode, txt_paths, entity_paths, location=location))
            if mode in {"text", "all"} and len(txt_paths) != len(documents):
                issues.append(_issue(
                    "run.document_count_mismatch", "error",
                    "Количество документов и TXT в записи не совпадает", location,
                ))

    for path in sorted((output_root / "txts").glob("*.txt")) if (output_root / "txts").is_dir() else []:
        if path not in referenced_txt:
            issues.append(_issue("artifact.unreferenced_txt", "error", "TXT не связан с актуальной записью журнала", str(path)))
    for path in sorted((output_root / "entities").glob("*.json")) if (output_root / "entities").is_dir() else []:
        if path not in referenced_entities:
            issues.append(_issue("artifact.unreferenced_entities", "error", "JSON не связан с актуальной записью журнала", str(path)))

    expected_summary: dict | None = None
    if expected_path is not None:
        try:
            expected = _read_json(expected_path)
            if not isinstance(expected, dict):
                raise ValueError("корень expected.json должен быть объектом")
        except (OSError, UnicodeError, ValueError, json.JSONDecodeError) as exc:
            issues.append(_issue("expected.unreadable", "error", str(exc), str(expected_path)))
            expected = {}
        expected_summary = {
            "documents": len(expected), "passed": 0, "title_matches": 0,
            "required_snippets": 0, "required_snippets_found": 0,
            "expected_entity_types": 0, "found_entity_types": 0,
        }
        for filename, rules in expected.items():
            location = f"expected:{filename}"
            before = len(issues)
            if not isinstance(rules, dict):
                issues.append(_issue("expected.bad_rules", "error", "Правила должны быть объектом", location))
                continue
            bucket = by_source.get(filename)
            if bucket is None:
                matches = [value for key, value in by_source.items() if Path(key).name == filename]
                bucket = matches[0] if len(matches) == 1 else None
            if bucket is None:
                issues.append(_issue("expected.source_missing", "error", "Нет актуальной записи обработки", location))
                continue
            expected_title = _norm(rules.get("expected_title"))
            if expected_title:
                if any(_norm(title) == expected_title for title in bucket["titles"]):
                    expected_summary["title_matches"] += 1
                else:
                    issues.append(_issue("expected.title_mismatch", "error", f"Ожидалось название: {expected_title}", location))
            combined_text = "\n".join(item["text"] for item in bucket["txt"])
            check_text = mode in {None, "text", "all"}
            check_entities = mode in {None, "entities", "all"}
            if check_text:
                for snippet in rules.get("required") or []:
                    expected_summary["required_snippets"] += 1
                    if _norm(snippet) in _norm(combined_text):
                        expected_summary["required_snippets_found"] += 1
                    else:
                        issues.append(_issue("expected.required_missing", "error", f"Потерян фрагмент: {snippet}", location))
                for snippet in rules.get("forbidden") or []:
                    if _norm(snippet) in _norm(combined_text):
                        issues.append(_issue("expected.forbidden_present", "error", f"Остался мусор: {snippet}", location))
            if check_entities:
                actual_types = {
                    str(entity.get("type"))
                    for item in bucket["entities"]
                    for entity in item["payload"].get("entities") or []
                    if isinstance(entity, dict)
                }
                wanted_types = set(rules.get("expected_entities") or [])
                if expected_title and "document_title" in wanted_types:
                    actual_titles = [
                        _norm(entity.get("value"))
                        for item in bucket["entities"]
                        for entity in item["payload"].get("entities") or []
                        if isinstance(entity, dict) and entity.get("type") == "document_title"
                    ]
                    if expected_title not in actual_titles:
                        issues.append(_issue(
                            "expected.entity_title_mismatch", "error",
                            f"document_title не совпал с эталоном: {expected_title}", location,
                        ))
                expected_summary["expected_entity_types"] += len(wanted_types)
                expected_summary["found_entity_types"] += len(wanted_types & actual_types)
                for entity_type in sorted(wanted_types - actual_types):
                    issues.append(_issue("expected.entity_type_missing", "error", f"Не найден тип: {entity_type}", location))
            if not any(issue["severity"] == "error" for issue in issues[before:]):
                expected_summary["passed"] += 1
        total = expected_summary["documents"]
        expected_summary["title_accuracy"] = round(expected_summary["title_matches"] / total, 4) if total else 0.0
        wanted = expected_summary["expected_entity_types"]
        expected_summary["entity_type_recall"] = round(expected_summary["found_entity_types"] / wanted, 4) if wanted else 0.0

    input_sources: set[str] | None = None
    if input_root is not None:
        input_sources = _input_sources(input_root)
        actual_sources = set(by_source)
        for source in sorted(input_sources - actual_sources):
            issues.append(_issue(
                "run.input_not_processed", "error",
                "Исходный файл не имеет итоговой записи обработки", f"input:{source}",
            ))
        for source in sorted(actual_sources - input_sources):
            issues.append(_issue(
                "run.source_not_in_input", "error",
                "Запись результата не соответствует файлу во входном каталоге", f"record:{source}",
            ))

    summary = summarize_issues(issues)
    successful_sources = sum(
        any(record.get("status") in {"ok", "skip"} for record in bucket["records"])
        for bucket in by_source.values()
    )
    return {
        "status": "failed" if has_blocking_issues(issues) else "ok",
        "created_at": datetime.now(timezone.utc).isoformat(),
        "output_root": str(output_root),
        "expected_mode": mode or "auto",
        "records_total": len(records),
        "sources": len(by_source),
        "input_sources": len(input_sources) if input_sources is not None else None,
        "successful_sources": successful_sources,
        "txt_files": len(referenced_txt),
        "entity_files": len(referenced_entities),
        "errors": summary["errors"],
        "warnings": summary["warnings"],
        "expected": expected_summary,
        "issues": issues,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path("/output"))
    parser.add_argument("--input", type=Path, default=None)
    parser.add_argument("--expected", type=Path, default=None)
    parser.add_argument(
        "--mode", choices=("text", "entities", "all"), default=None,
        help="Какие expected-правила применять; без флага проверяются оба вида результатов",
    )
    parser.add_argument("--report", type=Path, default=None)
    args = parser.parse_args()
    report = validate_output(
        args.output, input_root=args.input, expected_path=args.expected, mode=args.mode,
    )
    report_path = args.report or args.output / "quality_report.json"
    report_path.parent.mkdir(parents=True, exist_ok=True)
    temporary = report_path.with_suffix(report_path.suffix + ".tmp")
    temporary.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporary.replace(report_path)
    print(json.dumps({key: value for key, value in report.items() if key != "issues"}, ensure_ascii=False, indent=2))
    for issue in report["issues"]:
        print(f"{issue['severity'].upper()} {issue['code']}: {issue['location']} — {issue['message']}")
    print(f"Quality report: {report_path}")
    return 1 if report["status"] == "failed" else 0


if __name__ == "__main__":
    raise SystemExit(main())
