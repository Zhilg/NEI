"""Deterministic quality gates for TXT, titles, entities and run modes.

The model is never asked to grade its own output. Every issue has a stable code,
severity and human-readable message so the same rules can run in the worker, in
unit tests and later against an existing output directory.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass
from datetime import date
from pathlib import Path

from idp.entity_schema import entity_type_names

VISUAL_ENTITY_TYPES = {"state_coat_of_arms", "armed_forces_emblem", "seal", "signature"}
LONG_ENTITY_TYPES = {
    "document_text", "reference_data", "approval_stamp", "resolution",
    "coordination_stamp", "visa", "copy_certification", "execution_and_filing",
}


@dataclass(frozen=True)
class QualityIssue:
    code: str
    severity: str
    message: str
    location: str = ""

    def to_dict(self) -> dict:
        return asdict(self)


def _issue(code: str, severity: str, message: str, location: str = "") -> dict:
    return QualityIssue(code, severity, message, location).to_dict()


def has_blocking_issues(issues: list[dict]) -> bool:
    return any(issue.get("severity") == "error" for issue in issues)


def _normalize_match(text: str) -> str:
    text = re.sub(r"\[HANDWRITTEN:\s*([^\]\n]*?)(?:\|[^\]\n]*)?\]", r"\1", text)
    lines = [re.sub(r"^\s*#{1,6}\s+", "", line).strip() for line in text.splitlines()]
    return " ".join(" ".join(lines).split())


_PAGE_RE = re.compile(
    r"^\s*(?:<!--\s*page\s+\d+\s*-->|(?:страница|стр\.?|page)\s+\d+(?:\s+(?:из|of)\s+\d+)?[.\s]*|[—–-]\s*\d+\s*[—–-])\s*$",
    re.IGNORECASE,
)
_TOC_ENTRY_RE = re.compile(r"^.{2,160}?(?:\.{3,}|…+|·{3,}|–{3,}|—{3,})\s*\d{1,4}\s*$")
_REFS_RE = re.compile(
    r"^\s*(?:список\s+(?:использованных\s+)?(?:источников|литературы)|"
    r"литература|библиограф(?:ия|ический список)|references|bibliography)\s*[.:]?\s*$",
    re.IGNORECASE,
)
_PERIODICAL_RE = re.compile(
    r"^\s*[«\"']?[^\n]{0,100}(?:вестник|журнал|газета|обозрение)[»\"']?"
    r"\s*№\s*\d{1,3}/\d{4}\s*$",
    re.IGNORECASE,
)
_SERVICE_RE = re.compile(
    r"^\s*(?:министерство\s+обороны\s+российской\s+федерации|"
    r"для\s+служебного\s+пользования|совершенно\s+секретно|секретно|"
    r"утверждаю|согласовано|экз\.?\s*№|м\.?\s*п\.?|приложение\s*:|"
    r"исп\.?\s*[:.]|на\s+контроле\b|виза\s*:|копия\s+верна\b|"
    r"документ\s+подписан\s+электронной\s+подписью|"
    r"подписано\s+в\s+печать|тираж\s+\d+|isbn\b)",
    re.IGNORECASE,
)


def validate_document_text(text: str, *, location: str = "text") -> list[dict]:
    issues: list[dict] = []
    if not text or not text.strip():
        return [_issue("text.empty", "error", "TXT пустой", location)]
    if len(re.findall(r"[A-Za-zА-Яа-яЁё]{2,}", text)) < 2:
        issues.append(_issue("text.no_prose", "error", "В TXT нет значимого текстового содержания", location))
    patterns = (
        ("text.html", r"<!--|<\/?(?:html|body|p|div|span|table)(?:\s|>)", "HTML или служебный комментарий"),
        ("text.markdown", r"^#{1,6}\s+|\*\*[^*]+\*\*|```", "Markdown-разметка"),
        ("text.base64", r"data:image/[^\s]+;base64,|^[A-Za-z0-9+/]{160,}={0,3}$", "Base64-вложение"),
        ("text.image_annotation", r"\[(?:Image|HANDWRITTEN):", "Служебная VLM-аннотация"),
    )
    for code, pattern, message in patterns:
        if re.search(pattern, text, re.IGNORECASE | re.MULTILINE):
            issues.append(_issue(code, "error", message, location))
    lines = [line for line in text.splitlines() if line.strip()]
    for index, line in enumerate(lines, 1):
        where = f"{location}:line {index}"
        if _PAGE_RE.match(line):
            issues.append(_issue("text.page_marker", "error", "Номер страницы или маркер страницы", where))
        if _TOC_ENTRY_RE.match(line):
            issues.append(_issue("text.toc_entry", "error", "Строка оглавления", where))
        if _REFS_RE.match(line):
            issues.append(_issue("text.bibliography", "error", "Заголовок списка литературы", where))
        if _SERVICE_RE.match(line) or (index <= 15 and _PERIODICAL_RE.match(line)):
            issues.append(_issue("text.service_header", "error", "Служебная шапка, гриф или выходные данные", where))
    return issues


def validate_title(
    title: str,
    *,
    source_text: str,
    evidence: str = "",
    method: str = "fallback",
    filename_stem: str = "",
    location: str = "title",
) -> list[dict]:
    issues: list[dict] = []
    if not title.strip():
        return [_issue("title.missing", "warning", "Печатный заголовок не найден; использовано имя источника", location)]
    normalized_title = _normalize_match(title)
    normalized_source = _normalize_match(source_text)
    if normalized_title not in normalized_source:
        issues.append(_issue("title.not_in_source", "error", "Название не является точным фрагментом источника", location))
    if method == "vlm":
        normalized_evidence = _normalize_match(evidence)
        if not evidence.strip():
            issues.append(_issue("title.no_evidence", "error", "Нет подтверждения названия из источника", location))
        elif normalized_title not in normalized_evidence or normalized_evidence not in normalized_source:
            issues.append(_issue("title.bad_evidence", "error", "Evidence не подтверждает точное название", location))
    else:
        issues.append(_issue("title.fallback", "warning", "Название получено эвристикой, а не VLM", location))
    if filename_stem:
        if re.search(r'[<>:"/\\|?*\x00-\x1f]', filename_stem) or filename_stem.strip(" .") != filename_stem:
            issues.append(_issue("title.unsafe_filename", "error", "Небезопасное имя файла", location))
        expected = re.sub(
            r'[<>:"/\\|?*\x00-\x1f]+', "_", " ".join(title.split()),
        ).strip().strip(".")
        if len(expected) > 240:
            expected = expected[:240].rstrip(" .")
        collision_free = re.sub(r"(?: \(\d+\)|_\d+)$", "", filename_stem)
        if collision_free != expected:
            issues.append(_issue("title.filename_mismatch", "error", "Имя файла не совпадает с названием документа", location))
    return issues


def validate_entities(
    entities: object,
    *,
    source_text: str,
    location: str = "entities",
    check_source: bool = True,
) -> list[dict]:
    if not isinstance(entities, list):
        return [_issue("entities.not_list", "error", "Сущности должны быть JSON-массивом", location)]
    issues: list[dict] = []
    allowed = entity_type_names()
    normalized_source = _normalize_match(source_text)
    seen: set[tuple[str, str]] = set()
    for index, entity in enumerate(entities):
        where = f"{location}[{index}]"
        if not isinstance(entity, dict):
            issues.append(_issue("entity.not_object", "error", "Сущность не является объектом", where))
            continue
        etype = entity.get("type")
        if etype not in allowed:
            issues.append(_issue("entity.unknown_type", "error", f"Недопустимый тип: {etype!r}", where))
        value = str(entity.get("value", "")).strip()
        if not value:
            issues.append(_issue("entity.empty_value", "error", "Пустое значение", where))
        evidence = str(entity.get("evidence", "")).strip()
        normalized_evidence = _normalize_match(evidence)
        if etype not in VISUAL_ENTITY_TYPES:
            if not evidence:
                issues.append(_issue("entity.no_evidence", "error", "Нет evidence", where))
            elif check_source and normalized_evidence not in normalized_source:
                issues.append(_issue("entity.evidence_not_in_source", "error", "Evidence отсутствует в исходном тексте", where))
            if value and etype not in LONG_ENTITY_TYPES and _normalize_match(value) not in normalized_evidence:
                issues.append(_issue("entity.value_not_in_evidence", "error", "Значение не содержится в evidence", where))
        try:
            page = int(entity.get("page", 0))
            if page < 1:
                raise ValueError
        except (TypeError, ValueError):
            issues.append(_issue("entity.bad_page", "error", "page должен быть целым числом ≥ 1", where))
        try:
            paragraph = int(entity.get("paragraph", 0))
            if paragraph < 0:
                raise ValueError
        except (TypeError, ValueError):
            issues.append(_issue("entity.bad_paragraph", "error", "paragraph должен быть целым числом ≥ 0", where))
        try:
            confidence = float(entity.get("confidence"))
            if not 0.0 <= confidence <= 1.0:
                raise ValueError
        except (TypeError, ValueError):
            issues.append(_issue("entity.bad_confidence", "error", "confidence должен быть числом от 0 до 1", where))
        if not isinstance(entity.get("handwritten"), bool):
            issues.append(_issue("entity.bad_handwritten", "error", "handwritten должен быть boolean", where))
        if etype == "document_date":
            normalized = entity.get("normalized_value")
            if normalized:
                try:
                    date.fromisoformat(str(normalized))
                except ValueError:
                    issues.append(_issue("entity.bad_normalized_date", "error", "Некорректная ISO-дата", where))
            match = re.search(r"\b(\d{2})\.(\d{2})\.(\d{4})\b", value)
            if match:
                day, month, year = map(int, match.groups())
                try:
                    date(year, month, day)
                except ValueError:
                    issues.append(_issue("entity.impossible_date", "error", "Несуществующая календарная дата", where))
        if etype == "registration_number" and re.fullmatch(r"[\d\s./-]+", value) and not re.search(r"[A-Za-zА-Яа-яЁё№]", value):
            issues.append(_issue("entity.number_looks_like_date", "warning", "Регистрационный номер похож на дату", where))
        key = (str(etype), value.casefold())
        if key in seen:
            issues.append(_issue("entity.duplicate", "warning", "Повторяющаяся сущность", where))
        seen.add(key)
    return issues


def validate_mode_artifacts(
    mode: str,
    txt_paths: list[Path],
    entity_paths: list[Path],
    *,
    location: str = "artifacts",
) -> list[dict]:
    issues: list[dict] = []
    if mode not in {"text", "entities", "all"}:
        return [_issue("mode.invalid", "error", f"Неизвестный режим: {mode}", location)]
    if mode in {"text", "all"} and not txt_paths:
        issues.append(_issue("mode.text_missing", "error", f"Режим {mode} не создал TXT", location))
    if mode in {"entities", "all"} and not entity_paths:
        issues.append(_issue("mode.entities_missing", "error", f"Режим {mode} не создал JSON сущностей", location))
    if mode == "text" and entity_paths:
        issues.append(_issue("mode.entities_unexpected", "error", "Режим text создал JSON сущностей", location))
    if mode == "entities" and txt_paths:
        issues.append(_issue("mode.text_unexpected", "error", "Режим entities создал TXT", location))
    if mode == "all" and len(txt_paths) != len(entity_paths):
        issues.append(_issue("mode.count_mismatch", "error", "Число TXT и JSON не совпадает", location))
    return issues


def summarize_issues(issues: list[dict]) -> dict:
    return {
        "errors": sum(issue.get("severity") == "error" for issue in issues),
        "warnings": sum(issue.get("severity") == "warning" for issue in issues),
        "issues": issues,
    }
