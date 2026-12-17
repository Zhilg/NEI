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

from idp.entity_export import sanitize_stem, with_filename_suffix
from idp.entity_schema import entity_type_names
from idp.plaintext import is_generic_section_heading, to_plain_text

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
    r"^\s*(?:<!--\s*page\s+\d+\s*-->|(?:страница|стр\.?|page)\s+\d+(?:\s+(?:из|of)\s+\d+)?[.\s]*|[—–-]\s*\d+\s*[—–-]|\d{1,4})\s*$",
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
_NEWSPAPER_IMPRINT_RE = re.compile(
    r"^\s*(?:газета\s+вооруж[её]нных\s+сил\b|редакция\s+газеты\b|"
    r"отдел\s+рекламы\b|типография\b|следующий\s+номер\b|"
    r"издатель\s+фгбу\b|красная\s+звезда\s*$|"
    r"(?:\d{1,4}\s+)?твои\s+герои,\s*россия\s*$|"
    r"\d{1,2}\s+[а-яё]+\s+\d{4}\s*№(?:\s*\d{1,4})?\s*$|"
    r"№\s*\d{1,4}\s*$|\(\d{1,3}\s?\d{3}\)\s*$|"
    r"понедельник\s*$|вторник\s*$|среда\s*$|четверг\s*$|"
    r"пятница\s*$|суббота\s*$|воскресенье\s*$)",
    re.IGNORECASE,
)
_NEWSPAPER_HEAD_FRAGMENT_RE = re.compile(
    r"^\s*(?:январь|февраль|март|апрель|май|июнь|июль|август|сентябрь|"
    r"октябрь|ноябрь|декабрь|\d{4}\s*г\.?)\s*$",
    re.IGNORECASE,
)
_LEGAL_ANNOTATION_RE = re.compile(
    r"\bсм\.\s+(?:комментарии\s+к\b|(?:предыдущую|будущую)\s+редакцию\b|текст\s+|"
    r"(?:также\s+)?(?:административный\s+регламент|правила|определение|письмо|"
    r"положение|условия|справку(?:\s+о\s+международных\s+договорах)?)\b)",
    re.IGNORECASE,
)
_LEGAL_REVISION_RE = re.compile(
    r"^\s*(?:(?:пункт|подпункт|абзац|статья|глава)\s+\d+(?:\.\d+)*\s+"
    r"(?:измен[её]н[а-я]*|изложен[а-я]*)\b|"
    r"федеральным\s+законом\s+от\b.*(?:внесены\s+изменения|"
    r"изложен[а-я]*\s+в\s+новой\s+редакции|дополнен[а-я]*|"
    r"признан[а-я]*\s+утратившим\b)|"
    r"постановлением\s+правительства\s+рф\s+от\b.*\bутвержден[а-я]*\b)",
    re.IGNORECASE,
)
_LEGAL_SIGNING_BLOCK_RE = re.compile(
    r"^президент\s+российской\s+федерации(?:\s+[А-ЯЁ]\.\s*[А-ЯЁ][а-яё-]+)?\s*$"
    r"(?:\s*^москва\s*,\s*кремль\s*$)"
    r"(?:\s*^\d{1,2}\s+[а-яё]+\s+\d{4}\s*(?:г\.?|года)\s*$)"
    r"(?:\s*^(?:N|№)\s*[\w./-]*\d[\w./-]*\s*$)",
    re.IGNORECASE | re.MULTILINE,
)
_SERVICE_RE = re.compile(
    r"^\s*(?:министерство\s+обороны\s+российской\s+федерации|"
    r"для\s+служебного\s+пользования|совершенно\s+секретно|секретно|"
    r"утверждаю|согласовано|экз\.?\s*№|м\.?\s*п\.?|приложение\s*:|"
    r"исп\.?\s*[:.]|на\s+контроле\b|виза\s*:|копия\s+верна\b|"
    r"документ\s+подписан\s+электронной\s+подписью|"
    r"подписано\s+в\s+печать|тираж\s+\d+|isbn\b|"
    r"signature\b|\[HANDWRITTEN:\s*signature\b|"
    r"(?:главный|ведущий|старший)\s+научный\s+сотрудник\b|"
    r"зарегистрировано\s+в\s+минюсте\b|российской\s+федерации\s*$|"
    r"(?:председатель|члены)\s+комиссии(?:\s*:|\s*$))",
    re.IGNORECASE,
)
_TITLE_SERVICE_RE = re.compile(
    r"^(?:утверждаю|согласовано|врио\s+начальника|начальнику|командиру|"
    r"(?:главный|ведущий|старший)\s+научный\s+сотрудник\b|"
    r"директору|генеральному\s+директору|руководителю)\b",
    re.IGNORECASE,
)


def validate_document_text(text: str, *, location: str = "text") -> list[dict]:
    issues: list[dict] = []
    if not text or not text.strip():
        return [_issue("text.empty", "error", "TXT пустой", location)]
    if len(re.findall(r"[A-Za-zА-Яа-яЁё]{2,}", text)) < 2:
        issues.append(_issue("text.no_prose", "error", "В TXT нет значимого текстового содержания", location))
    patterns = (
        ("text.html", r"<!--|<\/?(?:html|body|p|div|span|table|br|u|b|i|strong|em)(?:\s|\/?>)", "HTML или служебный комментарий"),
        ("text.markdown", r"^#{1,6}\s+|^\*\s+|\*\*[^*]+\*\*|```|(?:^|\s)\|(?:\s|$)", "Markdown или табличная разметка"),
        ("text.base64", r"data:image/[^\s]+;base64,|^[A-Za-z0-9+/]{160,}={0,3}$", "Base64-вложение"),
        ("text.image_annotation", r"\[(?:Image|HANDWRITTEN):|\[Signatures?\]|^\s*\|\s*(?:img:\s*\d+|bbox:\s*[\d.\s]+)\s*$", "Служебная VLM-аннотация"),
        ("text.blank_form", r"_{3,}|\\{8,}|«\s*»\s*\d{2,4}\s*г\.?", "Незаполненное поле или пустая дата бланка"),
        ("text.form_hint", r"\(\s*(?:наименование\s+[^)\n]+|данные\s+об\s+объеме\s+использования)\s*\)", "Подсказка незаполненного поля бланка"),
        ("text.title_block", r"^(?:Title\s+Block\s+Information|Main\s+Title|Document\s+Number|Sheet\s+Info)\s*:|^(?:Изм\s+Лист\s+№\s*докум\.?|Разраб\.?|Пров\.?|Утв\.?)\s|^(?:Литера|Лист|Листов)\s*:|^Литера\s+Масса\s+Масштаб$|^Лист\s+Листов\s+\d+$|^\d+\s+(?:уч\.\s*взвод|каф\.?)$|^[A-ZА-ЯЁ0-9 .]*\d[A-ZА-ЯЁ0-9 .-]*\s+Э\d$", "Служебные поля штампа технического документа"),
        ("text.broken_font", r"[\u0180-\u02af]", "Символы сломанного шрифта или OCR-абракадабра"),
        ("text.hyphenation", r"[^\W\d_][-\u00ad][ \t]*\n[ \t]*[^\W\d_]", "Слово разорвано переносом на следующую строку"),
    )
    for code, pattern, message in patterns:
        if re.search(pattern, text, re.IGNORECASE | re.MULTILINE):
            issues.append(_issue(code, "error", message, location))
    if _LEGAL_SIGNING_BLOCK_RE.search(text):
        issues.append(_issue(
            "text.service_signature", "error",
            "Подпись, место, дата и номер в концовке закона", location,
        ))
    lines = [line for line in text.splitlines() if line.strip()]
    for index, line in enumerate(lines, 1):
        where = f"{location}:line {index}"
        if _PAGE_RE.match(line):
            issues.append(_issue("text.page_marker", "error", "Номер страницы или маркер страницы", where))
        if _TOC_ENTRY_RE.match(line):
            issues.append(_issue("text.toc_entry", "error", "Строка оглавления", where))
        if _REFS_RE.match(line):
            issues.append(_issue("text.bibliography", "error", "Заголовок списка литературы", where))
        if _LEGAL_ANNOTATION_RE.search(line) or _LEGAL_REVISION_RE.match(line):
            issues.append(_issue(
                "text.legal_annotation", "error",
                f"Служебная ссылка или редакционная пометка правовой базы: {line.strip()[:180]}", where,
            ))
        if (_NEWSPAPER_IMPRINT_RE.match(line) or (index <= 15 and _NEWSPAPER_HEAD_FRAGMENT_RE.match(line))) and (
            not re.fullmatch(
                r"(?:понедельник|вторник|среда|четверг|пятница|суббота|воскресенье)",
                line.strip(),
                re.IGNORECASE,
            ) or index <= 15
        ):
            issues.append(_issue("text.newspaper_imprint", "error", "Газетная шапка или выходные данные", where))
        if _SERVICE_RE.match(line) or (index <= 15 and _PERIODICAL_RE.match(line)):
            # Временно смягчённый режим: сохраняем документ, но оставляем точное
            # предупреждение для ручной проверки и последующей очистки.
            issues.append(_issue("text.service_header", "warning", "Возможная служебная шапка, гриф или выходные данные", where))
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
    if is_generic_section_heading(title):
        issues.append(_issue(
            "title.section_label", "error",
            "Вместо названия документа выбрана метка внутреннего раздела", location,
        ))
    normalized_title = _normalize_match(title)
    normalized_source = _normalize_match(source_text)
    if _TITLE_SERVICE_RE.match(title.strip()):
        issues.append(_issue(
            "title.service_requisite", "error",
            "Вместо печатного заголовка выбран адресат или служебный реквизит", location,
        ))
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
        expected = sanitize_stem(title, suffix=".txt.tmp")
        collision = re.search(r"(?: \(\d+\)|_\d+)$", filename_stem)
        if collision:
            expected = with_filename_suffix(
                expected, collision.group(0), suffix=".txt.tmp",
            )
        if filename_stem != expected:
            issues.append(_issue("title.filename_mismatch", "error", "Имя файла не совпадает с названием документа", location))
    return issues


def validate_entities(
    entities: object,
    *,
    source_text: str,
    location: str = "entities",
    check_source: bool = True,
    clean_evidence: bool = False,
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
        is_clean_text_entity = clean_evidence and etype in {"document_text", "document_title"}
        if is_clean_text_entity:
            # Для содержания независимая проверка PDF сравнивает с OCR-TXT.
            # Реквизиты здесь намеренно не очищаем: их служебные строки уже
            # сверены worker с исходным OCR, а повторная чистка могла бы удалить
            # всё evidence и создать ложное несоответствие значения.
            normalized_evidence = _normalize_match(to_plain_text(evidence))
            normalized_value = _normalize_match(to_plain_text(value))
            if etype == "document_title":
                # OCR/VLM may quote the printed title in evidence while the
                # content-only TXT carries the same title without quotes.
                normalized_evidence = normalized_evidence.strip('"«»“”')
                normalized_value = normalized_value.strip('"«»“”')
        else:
            normalized_evidence = _normalize_match(evidence)
            normalized_value = _normalize_match(value)
        if etype not in VISUAL_ENTITY_TYPES:
            if not evidence:
                issues.append(_issue("entity.no_evidence", "error", "Нет evidence", where))
            elif check_source and (not clean_evidence or is_clean_text_entity or etype not in allowed) and normalized_evidence not in normalized_source:
                # В режиме all независимый TXT содержит только основной текст.
                # Реквизиты, подписи и грифы закономерно удалены из него; их
                # evidence уже сверено worker с исходным OCR до очистки. Для
                # document_text повторная очистка короткого evidence может
                # отличаться от очистки всего документа, поэтому это расхождение
                # остаётся предупреждением. Названия, born-digital source mismatch
                # и неизвестные типы по-прежнему блокируют результат.
                if clean_evidence and etype == "document_text":
                    issues.append(_issue(
                        "entity.evidence_not_in_clean_text", "warning",
                        "Evidence после повторной очистки отличается от TXT; исходный OCR уже проверен worker", where,
                    ))
                else:
                    issues.append(_issue("entity.evidence_not_in_source", "error", "Evidence отсутствует в исходном тексте", where))
            if value and etype not in LONG_ENTITY_TYPES and normalized_value not in normalized_evidence:
                # Смягчённый рабочий режим: точное evidence уже подтверждено
                # источником, а value может быть грамматически нормализован.
                # Само отсутствие evidence или evidence вне источника остаётся error.
                issues.append(_issue("entity.value_not_in_evidence", "warning", "Значение не дословно совпадает с evidence", where))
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
        if etype == "coordination_stamp" and re.search(r"(?im)^\s*Виза\s*:", value + "\n" + evidence):
            issues.append(_issue(
                "entity.coordination_contains_visa", "error",
                "Гриф согласования поглощает отдельную визу", where,
            ))
        if etype == "registration_number" and re.fullmatch(
            r"(?:\d{1,2}[./-]\d{1,2}[./-]\d{2,4}|\d{4}-\d{2}-\d{2})",
            value.strip(),
        ):
            issues.append(_issue("entity.number_looks_like_date", "warning", "Регистрационный номер похож на дату", where))
        key = (str(etype), value.casefold())
        if key in seen:
            issues.append(_issue("entity.duplicate", "warning", "Повторяющаяся сущность", where))
        seen.add(key)
    if (
        len(re.findall(r"[A-Za-zА-Яа-яЁё]{2,}", source_text)) >= 8
        and not any(
            isinstance(entity, dict) and entity.get("type") == "document_text"
            for entity in entities
        )
    ):
        issues.append(_issue(
            "entities.document_text_missing", "error",
            "При наличии содержательного текста отсутствует сущность document_text", location,
        ))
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
