from __future__ import annotations

import json
from pathlib import Path

from idp.plaintext import (
    ensure_title_in_text,
    extract_title,
    reduce_standalone_title_page,
    to_plain_text,
)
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


def test_hyphenated_line_breaks_are_joined_and_validated():
    raw = (
        "Повышение квали-  \n  фикации сотрудников и профессиональ-\n"
        "ная подготовка специалистов.\n"
        "СОЦИАЛЬНО-\nУПРАВЛЕНЧЕСКИЙ аспект рассматривается отдельно.\n"
        "Диапазон 10-\n20 и знак минуса не относятся к переносам слов."
    )
    cleaned = to_plain_text(raw)
    assert "квалификации" in cleaned
    assert "профессиональная" in cleaned
    assert "СОЦИАЛЬНОУПРАВЛЕНЧЕСКИЙ" in cleaned
    assert "10- 20" in cleaned
    assert not has_blocking_issues(validate_document_text(cleaned))
    assert "text.hyphenation" in _codes(validate_document_text(
        "Документ содержит квали-\nфикацию и другой содержательный текст."
    ))


def test_content_sentence_is_not_removed_as_signature():
    raw = (
        "ОТЧЕТ\nОтчет об испытаниях проекта Альфа\n\n"
        "Материал посвящен оценке результатов контрольных испытаний.\n\n"
        "Ответственный специалист проверяет комплектность сведений и регистрирует результат.\n\n"
        "Итоговое заключение формируется после сопоставления исходных данных.\n\n"
        "И.И. Петров"
    )
    cleaned = to_plain_text(raw)
    assert cleaned.splitlines()[0] == "Отчет об испытаниях проекта Альфа"
    assert "Ответственный специалист проверяет комплектность сведений" in cleaned
    assert "И.И. Петров" not in cleaned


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


def test_real_newspaper_garbage_removed_and_rejected_before_cleaning():
    dirty = (
        "ПЯТНИЦА\n12\n"
        "Газета Вооружённых Сил Российской Федерации выходит с 1 января 1924 года\n"
        "# КРАСНАЯ ЗВЕЗДА\nМАРТ\n2022 г.\n(27 796)\n"
        "# 2 ТВОИ ГЕРОИ, РОССИЯ\n4 марта 2022 № 24\n"
        "ТВОИ ГЕРОИ, РОССИЯ\n"
        "ǏǸǭǱǵǹǵǽ ǜǠǟǕǚ: Наши военнослужащие сражаются стойко.\n"
        "Редакция газеты «Красная звезда»: 8(495)941-21-58\n"
        "Отдел рекламы — 8(495)941-28-46\n"
        "Типография АО «Красная Звезда»: 8(499)762-63-02\n"
        "Следующий номер «Красной звезды» выйдет 9 марта 2022 года"
    )
    codes = _codes(validate_document_text(dirty))
    assert {"text.broken_font", "text.page_marker", "text.newspaper_imprint"} <= codes
    cleaned = to_plain_text(dirty)
    assert "Наши военнослужащие сражаются стойко" in cleaned
    for forbidden in ("ǏǸǭǱ", "ПЯТНИЦА", "Газета Вооружённых", "Редакция газеты",
                      "Отдел рекламы", "Типография", "Следующий номер",
                      "КРАСНАЯ ЗВЕЗДА", "ТВОИ ГЕРОИ", "МАРТ", "2022 г.",
                      "27 796", "4 марта 2022"):
        assert forbidden not in cleaned
    assert not any(line.strip().isdigit() for line in cleaned.splitlines())
    assert validate_document_text(cleaned) == []


def test_legal_database_annotations_removed_without_losing_law_text():
    dirty = (
        "Статья 1. Предмет регулирования настоящего Федерального закона "
        "См. комментарии к статье 1 настоящего Федерального закона "
        "Настоящий Федеральный закон определяет правовое положение иностранных граждан.\n"
        "См. предыдущую редакцию\n"
        "Федеральным законом внесены изменения См. текст подпункта в предыдущей редакции\n"
        "См. текст абзаца третьего пункта 5 статьи 5 "
        "Не допускается продление срока временного пребывания иностранного гражданина.\n"
        "Статья 32.1-1. См. комментарии к статье 32.1-1 настоящего Федерального закона "
        "Действие настоящей статьи распространяется на указанных лиц.\n"
        "См. Определение Конституционного Суда РФ от 2 марта 2006 г. N 55-О "
        "Федеральным законом в пункт 1 внесены изменения.\n"
        "См. текст главы III О миграционном учете иностранных граждан.\n"
        "См. справку о международных договорах Российской Федерации о социальной защите граждан .\n"
        "Информация об изменениях:\n"
        "Пункт 9 изменен с 8 января 2019 г. - Федеральный закон от 27 декабря 2018 г. N\n"
        "528-ФЗ\n"
        "9. Для переоформления патента иностранный гражданин представляет документы.\n"
        "Федеральным законом от 30 декабря 2015 г. N 466-ФЗ в пункт 1 статьи 5 внесены изменения\n"
        "Следующее содержательное положение закона сохраняется."
    )
    assert "text.legal_annotation" in _codes(validate_document_text(dirty))
    cleaned = to_plain_text(dirty)
    assert "Настоящий Федеральный закон определяет правовое положение" in cleaned
    assert "Федеральным законом внесены изменения" in cleaned
    assert "Не допускается продление срока временного пребывания" in cleaned
    assert "Действие настоящей статьи распространяется" in cleaned
    assert "Федеральным законом в пункт 1 внесены изменения" in cleaned
    assert "О миграционном учете иностранных граждан" in cleaned
    assert "9. Для переоформления патента" in cleaned
    assert "Следующее содержательное положение закона сохраняется" in cleaned
    assert "528-ФЗ" not in cleaned
    assert "Пункт 9 изменен" not in cleaned
    assert "N 466-ФЗ" not in cleaned
    assert "См. комментарии" not in cleaned
    assert "См. предыдущую редакцию" not in cleaned
    assert "См. текст" not in cleaned
    assert "См. Определение" not in cleaned
    assert "См. справку" not in cleaned
    assert validate_document_text(cleaned) == []


def test_multiline_bold_markers_removed_without_losing_text():
    dirty = "**САМООТВЕРЖЕННО\nРоссийские солдаты действуют мужественно**\n\nОсновной текст публикации."
    cleaned = to_plain_text(dirty)
    assert "**" not in cleaned
    assert "САМООТВЕРЖЕННО" in cleaned
    assert "Российские солдаты действуют мужественно" in cleaned
    assert "Основной текст публикации" in cleaned
    assert validate_document_text(cleaned) == []


def test_emphasized_legal_annotations_removed_before_revision_matching():
    dirty = (
        "Статья 2. Основные понятия\n\n"
        "Информация об изменениях:\n"
        "*Пункт 1 изменен с 8 января 2019 г. - Федеральный закон от 27 декабря 2018 г. N 528-ФЗ*\n\n"
        "*См. предыдущую редакцию*\n\n"
        "1. В целях настоящего Федерального закона применяются основные понятия.\n\n"
        "Федеральным законом от 30 декабря 2015 г. N 466-ФЗ в пункт 1 статьи 5 внесены изменения\n\n"
        "Федеральным законом от 11 ноября 2003 г. N 141-ФЗ статья 5 дополнена пунктом 6\n\n"
        "Статья 8 изменена с 1 ноября 2019 г. - Федеральный закон от 2 августа 2019 г. N 257-ФЗ\n\n"
        "Постановлением Правительства РФ от 16 августа 2004 г. N 413 утверждены Правила использования миграционной карты\n\n"
        "См. текст пункта в предыдущей редакции\n\n"
        "См. справку о международных договорах Российской Федерации о социальной защите граждан\n\n"
        "Федеральным законом от 1 января 2025 г. регулируется специальный порядок.\n\n"
        "Содержательное положение закона сохраняется."
    )
    cleaned = to_plain_text(dirty)
    assert "1. В целях настоящего Федерального закона" in cleaned
    assert "Федеральным законом от 1 января 2025 г. регулируется специальный порядок" in cleaned
    assert "Содержательное положение закона сохраняется" in cleaned
    for forbidden in ("Пункт 1 изменен", "528-ФЗ", "См. предыдущую", "466-ФЗ", "141-ФЗ",
                      "Статья 8 изменена", "Постановлением Правительства", "См. текст", "**"):
        assert forbidden not in cleaned
    assert validate_document_text(cleaned) == []


def test_legal_annotation_never_consumes_next_clause_number():
    dirty = (
        "См. текст пункта 3 статьи 36\n\n"
        "4. Утратил силу с 1 января 2015 г.\n\n"
        "См. текст пункта в предыдущей редакции\n\n"
        "1. Иностранные граждане обязаны обратиться с заявлением.\n\n"
        "3. Утратил силу с 1 января 2005 г."
    )
    cleaned = to_plain_text(dirty)
    assert "4. Утратил силу с 1 января 2015 г." in cleaned
    assert "1. Иностранные граждане обязаны обратиться" in cleaned
    assert "3. Утратил силу с 1 января 2005 г." in cleaned
    assert "См. текст" not in cleaned
    assert validate_document_text(cleaned) == []


def test_law_signing_block_removed_but_body_president_kept():
    dirty = (
        "Статья 38. Вступление в силу\n\n"
        "Настоящий Федеральный закон вступает в силу через три месяца.\n\n"
        "Президент Российской Федерации В.Путин\n\n"
        "Москва, Кремль\n\n25 июля 2002 года\n\nN 115-ФЗ"
    )
    assert "text.service_signature" in _codes(validate_document_text(dirty))
    cleaned = to_plain_text(dirty)
    assert "Настоящий Федеральный закон вступает в силу" in cleaned
    assert "Президент Российской Федерации" not in cleaned
    assert "Москва, Кремль" not in cleaned
    assert "25 июля 2002 года" not in cleaned
    assert "N 115-ФЗ" not in cleaned

    body = to_plain_text("Статья 1. Полномочия\n\nПрезидент Российской Федерации издаёт указы.")
    assert "Президент Российской Федерации издаёт указы" in body


def test_approval_and_committee_signatures_removed_from_real_conclusion_layout():
    raw = (
        "# УТВЕРЖДАЮ\nВрио начальника ФГБУ «ГНМЦ»\nМинобороны России\n\n"
        "Д.Бачурин\n\nм.п. «25» 04 2023 г.\n\n"
        "# ЗАКЛЮЧЕНИЕ № 156\n"
        "о возможности открытого опубликования программы для ЭВМ\n\n"
        "Экспертная комиссия провела экспертизу материалов программы для ЭВМ.\n\n"
        "Заключение: программа может быть открыто опубликована.\n\n"
        "Члены комиссии: [HANDWRITTEN: signature] Заболотнов А.В.\n"
        "[HANDWRITTEN: signature] Руденкова Е.Г."
    )
    cleaned = to_plain_text(raw)
    assert cleaned.startswith("ЗАКЛЮЧЕНИЕ № 156")
    assert "Экспертная комиссия провела экспертизу" in cleaned
    assert "программа может быть открыто опубликована" in cleaned
    for forbidden in (
        "УТВЕРЖДАЮ", "Врио начальника", "Минобороны", "Д.Бачурин",
        "м.п.", "Члены комиссии", "signature", "Заболотнов", "Руденкова",
    ):
        assert forbidden not in cleaned
    assert validate_document_text(cleaned) == []


def test_multiline_approval_position_does_not_leave_header_or_consume_title():
    raw = (
        "УТВЕРЖДАЮ\nВрио начальника Краснодарского высшего\n"
        "военного училища\nполковник\n\n"
        "[Image: signature: Handwritten signature of P. Kireev]\n\n"
        "П.Киреев\n\n«[HANDWRITTEN: 21]» ноября 2024 г.\n\n"
        "РЕШЕНИЕ\n\n## о размещении научно-информационных материалов\n\n"
        "| № | Наименование |\n|---|---|\n| 1 | Учебное пособие |"
    )
    cleaned = to_plain_text(raw)
    assert cleaned.startswith("РЕШЕНИЕ")
    assert "о размещении научно-информационных материалов" in cleaned
    assert "Учебное пособие" in cleaned
    for forbidden in ("Врио начальника", "военного училища", "полковник", "П.Киреев", "ноября 2024"):
        assert forbidden not in cleaned
    assert validate_document_text(cleaned) == []


def test_title_must_not_be_an_addressee_or_approval_requisite():
    source = "Врио начальника ФГБУ «ГНМЦ»\n\nЗАКЛЮЧЕНИЕ\n\nТекст заключения."
    issues = validate_title(
        "Врио начальника ФГБУ «ГНМЦ»", source_text=source,
        evidence="Врио начальника ФГБУ «ГНМЦ»", method="vlm",
    )
    assert "title.service_requisite" in _codes(issues)


def test_substantive_source_requires_document_text_entity():
    source = "Комиссия провела проверку материалов и подтвердила возможность открытого опубликования документа."
    issues = validate_entities([], source_text=source)
    assert "entities.document_text_missing" in _codes(issues)


def test_independent_entity_check_does_not_clean_away_requisite_evidence():
    body = "Комиссия провела проверку материалов и подтвердила возможность открытого опубликования документа."
    entities = [
        {
            "type": "position", "value": "Члены комиссии",
            "evidence": "Члены комиссии: [HANDWRITTEN: signature] Заболотнов А.В.",
            "page": 1, "paragraph": 2, "confidence": 0.8, "handwritten": False,
        },
        {
            "type": "document_text", "value": body, "evidence": body,
            "page": 1, "paragraph": 1, "confidence": 0.9, "handwritten": False,
        },
        {
            "type": "registration_number", "value": "156", "evidence": "ЗАКЛЮЧЕНИЕ № 156",
            "page": 1, "paragraph": 1, "confidence": 0.9, "handwritten": True,
        },
    ]
    assert validate_entities(entities, source_text=body, clean_evidence=True) == []


def test_clean_text_evidence_mismatch_is_warning_but_source_mismatch_is_error():
    body = "Комиссия проверила материалы и подтвердила возможность открытого опубликования документа."
    entity = {
        "type": "document_text", "value": body, "evidence": "Фрагмент OCR\n" + body,
        "page": 1, "paragraph": 1, "confidence": 0.9, "handwritten": False,
    }
    clean_issues = validate_entities([entity], source_text=body, clean_evidence=True)
    mismatch = next(issue for issue in clean_issues if issue["code"] == "entity.evidence_not_in_clean_text")
    assert mismatch["severity"] == "warning"
    assert "entity.evidence_not_in_source" not in _codes(clean_issues)
    assert not has_blocking_issues(clean_issues)

    source_issues = validate_entities([entity], source_text=body)
    assert "entity.evidence_not_in_source" in _codes(source_issues)
    assert has_blocking_issues(source_issues)


def test_only_actual_date_shape_warns_on_registration_number():
    entity = {
        "type": "registration_number", "value": "15.12.2026",
        "evidence": "№ 15.12.2026", "page": 1, "paragraph": 1,
        "confidence": 0.9, "handwritten": False,
    }
    assert "entity.number_looks_like_date" in _codes(
        validate_entities([entity], source_text="№ 15.12.2026")
    )


def test_orphan_image_suffixes_and_committee_staff_removed():
    raw = (
        "м.п.\n\nЗАКЛЮЧЕНИЕ\nо возможности открытого опубликования пособия\n\n"
        "Комиссия проверила материалы и разрешила открытое опубликование.\n\n"
        "Члены комиссии\n| img: 2\nслужащий Кулешов В.Е.\n"
        "| bbox: 10 20 30 40\nслужащая Шолох В.В."
    )
    cleaned = to_plain_text(raw)
    assert cleaned.startswith("ЗАКЛЮЧЕНИЕ")
    assert "Комиссия проверила материалы" in cleaned
    for forbidden in ("м.п.", "| img:", "| bbox:", "Члены комиссии", "служащий", "служащая"):
        assert forbidden not in cleaned
    assert validate_document_text(cleaned) == []


def test_repeated_trailing_signature_parentheticals_removed_once():
    tail = "(военно-политической работы в войсках (силах))"
    raw = (
        "ЗАКЛЮЧЕНИЕ\n\nКомиссия подтвердила возможность открытого опубликования.\n\n"
        + "\n\n".join([tail, tail, tail])
    )
    cleaned = to_plain_text(raw)
    assert cleaned.endswith("открытого опубликования.")
    assert tail not in cleaned
    assert to_plain_text(cleaned) == cleaned

    single = "Пояснение\n\nТекст документа.\n\n(важное содержательное уточнение)"
    assert to_plain_text(single).endswith("(важное содержательное уточнение)")


def test_multiline_deputy_approval_and_teacher_signatures_removed():
    raw = (
        "УТВЕРЖДАЮ\nВрио заместителя начальника университета по учебной и научной работе\n"
        "| img: 1\nИ. Фукс\n\nЗАКЛЮЧЕНИЕ\nо возможности опубликования диссертации\n\n"
        "Комиссия подтвердила отсутствие сведений ограниченного распространения.\n\n"
        "Председатель комиссии:\nСтарший преподаватель 23 кафедры\nполковник\n"
        "| img: 2\nДоцент 23 кафедры\n| img: 2\nПреподаватель 23 кафедры"
    )
    cleaned = to_plain_text(raw)
    assert cleaned.startswith("ЗАКЛЮЧЕНИЕ")
    assert "Комиссия подтвердила отсутствие" in cleaned
    for forbidden in (
        "Врио заместителя", "И. Фукс", "Председатель комиссии",
        "преподаватель", "Доцент", "полковник", "| img:",
    ):
        assert forbidden not in cleaned
    assert validate_document_text(cleaned) == []


def test_grounded_but_nonverbatim_value_is_warning_not_blocking_error():
    body = "Комиссия провела проверку материалов и подтвердила возможность открытого опубликования документа."
    entities = [
        {
            "type": "position", "value": "начальника", "evidence": "начальнику отдела",
            "page": 1, "paragraph": 1, "confidence": 0.9, "handwritten": False,
        },
        {
            "type": "document_text", "value": body, "evidence": body,
            "page": 1, "paragraph": 1, "confidence": 0.9, "handwritten": False,
        },
    ]
    issues = validate_entities(entities, source_text="начальнику отдела\n" + body)
    mismatch = next(issue for issue in issues if issue["code"] == "entity.value_not_in_evidence")
    assert mismatch["severity"] == "warning"
    assert not has_blocking_issues(issues)


def test_unclosed_image_annotation_is_removed_without_losing_following_text():
    raw = (
        "Заголовок документа\n\n"
        "Первый содержательный абзац.\n"
        "[Image: drawing: незавершённое описание | bbox: 10 20 30 40\n"
        "Следующий содержательный абзац сохраняется."
    )

    cleaned = to_plain_text(raw)

    assert "[Image:" not in cleaned
    assert "bbox" not in cleaned
    assert "Первый содержательный абзац." in cleaned
    assert "Следующий содержательный абзац сохраняется." in cleaned
    assert "text.image_annotation" not in _codes(validate_document_text(cleaned))


def test_unclosed_handwritten_annotation_keeps_its_text():
    raw = "Заголовок документа\n\nЗначение [HANDWRITTEN: 5000\nрублей указано в тексте."

    cleaned = to_plain_text(raw)

    assert "[HANDWRITTEN:" not in cleaned
    assert "5000" in cleaned
    assert "рублей указано в тексте." in cleaned


def test_expert_conclusion_service_dates_and_signatures_are_removed():
    raw = (
        "(г. Пенза)\nА. Цаплюк\n« 7 » 06 2018 г.\n\n"
        "ЗАКЛЮЧЕНИЕ\nо возможности открытого опубликования учебного пособия\n\n"
        "Экспертная комиссия провела экспертизу материалов.\n\n"
        "Заключение: материалы могут быть открыто опубликованы.\n\n"
        "Председатель комиссии капитан Худяков Г.В.\nЗаместитель начальника филиала по учебной работе\n"
        "Члены комиссии капитан Головка А.В.\nг.п.\n« 05 » 06 2018 г."
    )

    cleaned = to_plain_text(raw)

    assert cleaned.startswith("ЗАКЛЮЧЕНИЕ")
    assert "Экспертная комиссия провела экспертизу материалов." in cleaned
    assert "Заключение: материалы могут быть открыто опубликованы." in cleaned
    for forbidden in ("Пенза", "Цаплюк", "2018 г.", "Председатель", "г.п."):
        assert forbidden not in cleaned


def test_source_grounded_title_is_restored_to_clean_content_once():
    title = "О выплате выходного пособия"
    text = "В соответствии с законом приказываю:\n\n1. Выплачивать пособие."

    restored = ensure_title_in_text(text, title)

    assert restored == f"{title}\n\n{text}"
    assert ensure_title_in_text(restored, title) == restored


def test_signature_form_blocks_are_removed_from_act():
    raw = (
        "АКТ об использовании рационализаторского предложения\n\n"
        "Рационализаторское предложение использовано в работе.\n\n"
        "В соответствии с описанием рационализаторского предложения.\n\n"
        "Председатель комиссии кэр\nИванов И.И. (воинское звание, подпись, фамилия, инициалы)\n\n"
        "Члены комиссии кэр Петров П.П. (воинское звание, подпись, фамилия, инициалы)\n\n"
        "« » 20 г.\n\n"
        "С началом использования рационализаторского предложения ознакомлены:\n"
        "(подписи, фамилии, инициалы авторов)\n\n"
        "Приложение № 7 к Инструкции (пп. 62,63)"
    )

    cleaned = to_plain_text(raw)

    assert "Рационализаторское предложение использовано в работе." in cleaned
    assert "В соответствии с описанием рационализаторского предложения." in cleaned
    for forbidden in ("Председатель", "Члены комиссии", "подписи", "20 г.", "Приложение №"):
        assert forbidden not in cleaned


def test_html_breaks_and_underlines_become_plain_content():
    raw = "FICHA DE MATERIAL<br><br>Nº 45400<br>TIPO DE MATERIAL<br><br><u>ARMAMENTO</u>"

    cleaned = to_plain_text(raw)

    assert "<" not in cleaned and ">" not in cleaned
    assert "Nº 45400" in cleaned
    assert "ARMAMENTO" in cleaned
    assert "text.html" in _codes(validate_document_text(raw))


def test_reflowed_signature_fragments_and_position_tails_are_removed():
    raw = (
        "ЗАКЛЮЧЕНИЕ\n\nЭкспертная комиссия провела экспертизу.\n\n"
        "Заключение: материалы могут быть открыто опубликованы.\n\n"
        "к/р Иванов (воинское звание, подпись, фамилия, инициалы)\n\n"
        "по учебной и научной работе (руководитель-эксперт)\n\n"
        "подпись"
    )

    cleaned = to_plain_text(raw)

    assert "Экспертная комиссия провела экспертизу." in cleaned
    assert "Заключение: материалы могут быть открыто опубликованы." in cleaned
    assert "подпись" not in cleaned.lower()
    assert "руководитель-эксперт" not in cleaned



def test_title_block_metadata_removed_but_printed_titles_kept():
    raw = (
        "Приложение Б\n\nTitle Block Information:\n\n"
        "Изм  Лист  № докум.  Подп.  Дата\n"
        "Разраб.  Навродский  18.05\nПров.  Сеньков  22.05\nУтв.  Уласень  23.05\n\n"
        "Main Title: Система АПЧМ СОЦ Subtitle: Схема электрическая функциональная "
        "Document Number: АБВГ.11.05.0211.268 Э2 Department: 11 каф. Sheet Info: Лист 1"
    )

    cleaned = to_plain_text(raw)

    assert "Система АПЧМ СОЦ" in cleaned
    assert "Схема электрическая функциональная" in cleaned
    for forbidden in ("Title Block", "Main Title", "Document Number", "Разраб.", "Пров.", "Утв."):
        assert forbidden not in cleaned
    assert "text.title_block" in _codes(validate_document_text(raw))
    assert not has_blocking_issues(validate_document_text(cleaned))


def test_all_table_pipes_are_flattened_to_plain_text():
    raw = (
        "FICHA DE MATERIAL\n\n| | FICHA DE MATERIAL\n"
        "Nº 45400 | DESIGNAÇÃO\nARMAMENTO | | |\n\n"
        "| B, b | произносится как русский звук б | bomba [бомба]"
    )

    cleaned = to_plain_text(raw)

    assert "Nº 45400  DESIGNAÇÃO" in cleaned
    assert "B, b  произносится как русский звук б  bomba [бомба]" in cleaned
    assert "|" not in cleaned
    assert "text.markdown" in _codes(validate_document_text(raw))
    assert not has_blocking_issues(validate_document_text(cleaned))


def test_unfilled_form_fields_and_signature_annotations_are_removed():
    raw = (
        "АКТ об использовании рационализаторского предложения\n\n"
        "Рационализаторское предложение № " + "\\" * 12 + "\n\n"
        "Рационализаторское предложение № Усовершенствование стенда "
        "(наименование рационализаторского предложения)\n\n"
        "использовано с « » 20 г. в учебном процессе "
        "(данные об объеме использования)\n\n"
        "В соответствии с описанием рационализаторского предложения.\n\n"
        "кэр А.В. Кирichenko кэр Д.А. Волочин\n\n"
        "кэр = В. Кириченко кэр = Д. Дорожин\n\n"
        "«_» __________ 20_ г.\n\n[Signatures] А. Наборов"
    )

    cleaned = to_plain_text(raw)

    assert "Усовершенствование стенда" in cleaned
    assert "использовано в учебном процессе" in cleaned
    assert "В соответствии с описанием" in cleaned
    for forbidden in ("наименование", "данные об объеме", "кэр", "Signatures", "___", "« »"):
        assert forbidden not in cleaned
    assert not has_blocking_issues(validate_document_text(cleaned))


def test_crossword_section_label_is_not_document_title():
    source = "Unit 6/3 Variant 2\n\nAcross\n\n4. приложение"
    issues = validate_title(
        "Across", source_text=source, evidence="Across", method="vlm",
    )
    assert "title.section_label" in _codes(issues)
    assert has_blocking_issues(issues)



def test_main_title_raw_source_is_title_fallback():
    raw = (
        "Title Block Information:\n"
        "Main Title: Система АПЧМ СОЦ Subtitle: Схема электрическая функциональная "
        "Document Number: ВА ВПВО ВС РФ.11.05.0211.268 Э2 "
        "Department: 11 каф. 354 уч. взвод Sheet Info: Лист 1, Листов 1"
    )

    assert extract_title(raw) == "Система АПЧМ СОЦ"
    cleaned = to_plain_text(raw)
    assert "Система АПЧМ СОЦ" in cleaned
    assert "Схема электрическая функциональная" in cleaned
    assert "Document Number" not in cleaned
    assert to_plain_text(cleaned) == cleaned


def test_technical_document_number_sheet_and_unit_metadata_removed():
    raw = (
        "Приложение Б\n\nВА ВПВО ВС РФ.11.05.0211.268 Э2\n\n"
        "Система АПЧМ СОЦ Схема электрическая функциональная\n\n"
        "Литера: У Лист: 1 Листов: 1 11 каф.\n354 уч. взвод\n\n"
        "| Литера | Масса | Масштаб |\n| У | | |\n| Лист | Листов | 1 |"
    )

    cleaned = to_plain_text(raw)

    assert "Система АПЧМ СОЦ Схема электрическая функциональная" in cleaned
    for forbidden in ("ВА ВПВО", "Литера", "Листов", "Масса", "11 каф.", "354 уч. взвод"):
        assert forbidden not in cleaned
    assert "\nУ\n" not in f"\n{cleaned}\n"
    assert not has_blocking_issues(validate_document_text(cleaned))



def test_engineering_stamp_removed_after_many_diagram_labels():
    labels = "\n\n".join(f"Блок {index}" for index in range(1, 36))
    raw = (
        labels + "\n\n"
        "| Изм | Лист | № докум. | Подп. | Дата | Система АПЧМ СОЦ | Литера | Масса | Масштаб |\n"
        "|---|---|---|---|---|---|---|---|---|\n"
        "| Разраб. | | Навродский | | 18.05 | Схема электрическая функциональная | У | | |\n"
        "| Пров. | | Сеньков | | 22.05 | | | | |\n"
        "| | | | | | | Лист | Листов 1 | |\n"
        "| Утв. | | Уласень | | 23.05 | | 11 каф. | | |\n"
        "| | | | | | | 354 уч. взвод | | |\n\n"
        "ВА ВПВО ВС РФ.11.05.0211.268 Э2"
    )

    cleaned = to_plain_text(raw)

    assert "Блок 1" in cleaned and "Блок 35" in cleaned
    for forbidden in ("Изм", "Разраб.", "Пров.", "Утв.", "Листов", "11 каф.", "354 уч.", "ВА ВПВО"):
        assert forbidden not in cleaned
    assert not has_blocking_issues(validate_document_text(cleaned))


def test_standalone_thesis_title_page_keeps_only_kind_and_printed_title():
    raw = (
        "Военный университет имени князя Александра Невского\n\n"
        "Факультет: № 4\nДопускаю к защите\nС.САКУН\n\n"
        "МАГИСТЕРСКАЯ ДИССЕРТАЦИЯ\n\n"
        "ФОРМИРОВАНИЕ АВТОРИТЕТА КОМАНДИРА СОЕДИНЕНИЯ\n\n"
        "Слушатель 2 курса майор ДИДЕНКО Денис Александрович\n"
        "Москва 2023 г."
    )
    title = "ФОРМИРОВАНИЕ АВТОРИТЕТА КОМАНДИРА СОЕДИНЕНИЯ"

    cleaned = reduce_standalone_title_page(to_plain_text(raw), title)

    assert cleaned == "МАГИСТЕРСКАЯ ДИССЕРТАЦИЯ\n\n" + title
    assert not has_blocking_issues(validate_document_text(cleaned))

    joined = raw.replace("МАГИСТЕРСКАЯ ДИССЕРТАЦИЯ\n\n", "МАГИСТЕРСКАЯ ДИССЕРТАЦИЯ\n")
    assert reduce_standalone_title_page(to_plain_text(joined), title) == cleaned


def test_scientific_signatures_legal_tails_and_markdown_bullets_removed():
    raw = (
        "1. Сведения не подлежат засекречиванию.\n\n"
        "Заключение: материалы могут быть открыто опубликованы.\n\n"
        "*   первый содержательный пункт;\n*   второй содержательный пункт.\n\n"
        "Главный научный сотрудник  Кузнецов А.А.\n"
        "Ведущий научный сотрудник  Парфенов Е.И.\n"
        "Зарегистрировано в Минюсте РФ 30 июля 2002 г. Регистрационный N 3635\n"
        "Российской Федерации\n« 19  » мая  2022 г."
    )

    cleaned = to_plain_text(raw)

    assert "Заключение: материалы могут быть открыто опубликованы." in cleaned
    assert "- первый содержательный пункт;" in cleaned
    for forbidden in ("*", "Кузнецов", "Парфенов", "Минюсте", "Российской Федерации", "19"):
        assert forbidden not in cleaned
    assert extract_title("Главный научный сотрудник Кузнецов А.А.") is None
    assert not has_blocking_issues(validate_document_text(cleaned))


def test_legal_reference_to_handbook_is_not_content():
    raw = (
        "Постановление Правительства РФ\n\n"
        "О размерах предельной величине базы за предыдущие периоды см. справку\n\n"
        "1. Установить размер базы 718000 рублей."
    )

    cleaned = to_plain_text(raw)

    assert "см. справку" not in cleaned
    assert "718000 рублей" in cleaned
    assert "text.legal_annotation" in _codes(validate_document_text(raw))


def test_coordination_stamp_must_not_absorb_visa():
    source = "СОГЛАСОВАНО\nВиза: начальник отдела, А.А. Смирнов, 26.10.2026."
    merged = {"type": "coordination_stamp", "value": source, "evidence": source,
              "page": 1, "paragraph": 1, "confidence": 0.9, "handwritten": False}
    issues = validate_entities([merged], source_text=source)
    assert "entity.coordination_contains_visa" in _codes(issues)
    assert has_blocking_issues(issues)

    separate = [
        {**merged, "value": "СОГЛАСОВАНО", "evidence": "СОГЛАСОВАНО"},
        {**merged, "type": "visa", "value": source.splitlines()[1],
         "evidence": source.splitlines()[1]},
    ]
    assert "entity.coordination_contains_visa" not in _codes(
        validate_entities(separate, source_text=source)
    )
