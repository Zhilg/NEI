"""VLM client tests: stub transport, retry/rotation, markdown helpers."""

from __future__ import annotations

import asyncio

import pytest

from idp.config import settings
from idp.prompts import markdown_system_prompt
from idp.vlm_client import (
    VlmClient,
    _entity_items,
    _ground_entity_in_source,
    _process_entity,
    ensure_document_text_entity,
    extract_paragraphs,
    normalize_entities,
    reconstruct_markdown,
    strip_bbox_annotations,
    with_feedback,
)
from tests import fixtures
from tests.vlm_stub import StubServer


@pytest.fixture()
def two_stubs():
    """Two stub endpoints (one flaky) to exercise round-robin rotation."""
    with StubServer(fail_first=1) as flaky, StubServer() as healthy:
        previous = (settings.vl_endpoints, settings.vl_endpoint)
        settings.vl_endpoints = [flaky.endpoint, healthy.endpoint]
        settings.vl_endpoint = flaky.endpoint
        try:
            yield flaky, healthy
        finally:
            settings.vl_endpoints, settings.vl_endpoint = previous


def _run(coro):
    async def _wrapped():
        try:
            return await coro
        finally:
            from idp.vlm_client import close_vlm_client

            await close_vlm_client()

    return asyncio.run(_wrapped())


def test_reconstruct_markdown_from_stub(tmp_path):
    pages = [fixtures.make_png(tmp_path / f"p{index}.png") for index in range(3)]
    with StubServer() as server:
        settings.vl_endpoints = [server.endpoint]
        try:
            markdown = _run(reconstruct_markdown(pages))
        finally:
            settings.vl_endpoints = []
    # Маркеров <!-- page N --> больше нет — в корпусе только чистый текст.
    assert markdown.count("## Страница") == 3, "one section per page image"
    temperatures = [request["temperature"] for request in server.state.requests if "temperature" in request]
    assert temperatures and all(temperature == 0.0 for temperature in temperatures)


def test_ocr_prompt_requires_diagram_text_transcription():
    prompt = markdown_system_prompt()
    assert "including labels inside diagrams" in prompt
    assert "NEVER a replacement for transcription" in prompt
    assert "engineering title blocks" in prompt


def test_truncated_chunk_splits_into_single_pages(tmp_path):
    """finish_reason='length' на чанке из 2 стр. -> разбивка на одиночные."""
    pages = [fixtures.make_png(tmp_path / f"p{index}.png") for index in range(2)]
    with StubServer(truncate_first=1) as server:
        settings.vl_endpoints = [server.endpoint]
        try:
            markdown = _run(reconstruct_markdown(pages))
        finally:
            settings.vl_endpoints = []
    assert markdown.count("## Страница") == 2, "обе страницы должны дойти до текста"
    # 1-й запрос — чанк из 2 изображений (обрезан), дальше 2 одиночных
    assert [len(r["images"]) for r in server.state.requests] == [2, 1, 1]


def test_truncated_single_page_retries_with_double_budget(tmp_path):
    """Одиночная страница с обрезкой -> повтор с удвоенным max_tokens."""
    page = fixtures.make_png(tmp_path / "p.png")
    with StubServer(truncate_first=2) as server:
        settings.vl_endpoints = [server.endpoint]
        try:
            markdown = _run(reconstruct_markdown([page]))
        finally:
            settings.vl_endpoints = []
    assert "## Страница" in markdown
    budgets = [r["max_tokens"] for r in server.state.requests]
    assert len(budgets) == 3, "исходный запрос + два повтора с ростом бюджета"
    assert budgets[1] == budgets[0] * 2
    assert budgets[2] == budgets[0] * 4


def test_retry_and_rotation_recovers(two_stubs, tmp_path):
    page = fixtures.make_png(tmp_path / "p.png")
    markdown = _run(reconstruct_markdown([page]))
    assert "## Страница" in markdown, "request must be retried on another endpoint"


def test_exhausted_retries_raise():
    from idp.vlm_client import VlmClient

    with StubServer(fail_first=10) as server:
        settings.vl_endpoints = [server.endpoint]
        client = VlmClient()
        try:
            with pytest.raises(RuntimeError, match="after.*retries"):
                _run(client.generate_document_annotation(text="аннотация документа"))
        finally:
            settings.vl_endpoints = []


def test_strip_bbox_annotations():
    text = "Сумма 5000 рублей.\n[Image: photo: портрет | bbox: 100 200 300 400 | img: 2]\n"
    cleaned = strip_bbox_annotations(text)
    assert "bbox" not in cleaned
    assert "[Image: photo: портрет" in cleaned


def test_extract_paragraphs_tracks_pages_and_sections():
    markdown = (
        "<!-- page 1 -->\n"
        "# Документ\n\n"
        "Первый абзац первой страницы.\n\n"
        "## Раздел\n\n"
        "Текст раздела.\n\n"
        "<!-- page 2 -->\n\n"
        "Текст второй страницы.\n"
    )
    paragraphs = extract_paragraphs(markdown)
    assert len(paragraphs) == 5
    assert paragraphs[0]["text"] == "# Документ"
    assert paragraphs[0]["section"] == "Документ"
    assert paragraphs[1]["text"] == "Первый абзац первой страницы."
    assert paragraphs[2]["section"] == "Раздел"
    assert paragraphs[2]["section_level"] == 2
    assert paragraphs[4]["page"] == 2
    assert paragraphs[4]["text"] == "Текст второй страницы."


def test_with_feedback_uses_recent_corrections(tmp_path, monkeypatch):
    from idp.config import settings

    corrections = tmp_path / "corrections.jsonl"
    corrections.write_text(
        '{"page_image": "x.png", "markdown": "исправленный текст", "timestamp": 1}\n',
        encoding="utf-8",
    )
    monkeypatch.setattr(settings, "operator_corrections_path", corrections)
    monkeypatch.setattr(settings, "finetune_feedback_enabled", True)

    from idp.vlm_client import _feedback_cache

    _feedback_cache._cache.clear()
    prompt = with_feedback("BASE PROMPT", force_refresh=True)
    assert "BASE PROMPT" in prompt
    assert "исправленный текст" in prompt


def test_entity_items_accepts_bare_array_and_rejects_scalar():
    entities = [{"type": "document_title", "value": "Название"}]
    assert _entity_items(entities) is entities
    assert _entity_items({"entities": entities}) is entities
    assert _entity_items({"result": entities}) is entities
    assert _entity_items("entities") == []
    assert _entity_items(None) == []


def test_ground_entity_replaces_bad_evidence_with_exact_multiline_source():
    source = "О подготовке и проведении\nежегодной итоговой проверки\nдокументооборота"
    entity = {
        "type": "document_title",
        "value": "О подготовке и проведении ежегодной итоговой проверки документооборота",
        "evidence": "О подготовке и проведении\nежегодной итоговой проверки\ndoкументооборота",
    }
    grounded = _ground_entity_in_source(entity, source)
    assert grounded["value"] == entity["value"]
    assert grounded["evidence"] == source


def test_ground_document_text_restores_omitted_headings_and_tables():
    source = (
        "1. Раздел\n\nПервый содержательный абзац документа.\n\n"
        "| Показатель | Норма |\n|---|---|\n| Время | 18 с |\n\n"
        "Заключение\n\nПоследний содержательный абзац документа."
    )
    value = "Первый содержательный абзац документа.\nПоследний содержательный абзац документа."
    entity = {"type": "document_text", "value": value, "evidence": value}
    grounded = _ground_entity_in_source(entity, source)
    assert grounded["value"] == source[source.index("Первый"):]
    assert grounded["evidence"] == grounded["value"]
    assert "| Время | 18 с |" in grounded["value"]


def test_ground_entity_does_not_invent_missing_source_text():
    entity = {"type": "document_title", "value": "Выдуманное название", "evidence": "Тоже выдумка"}
    assert _ground_entity_in_source(entity, "Настоящий текст") == entity


def test_ground_document_text_handles_literal_escaped_newlines():
    source = "Первый абзац с содержанием.\nВторой абзац с содержанием."
    value = "Первый абзац с содержанием.\\nВторой абзац с содержанием."
    entity = {"type": "document_text", "value": value, "evidence": "Неверный заголовок\\n" + value}
    grounded = _ground_entity_in_source(entity, source)
    assert grounded["value"] == source
    assert grounded["evidence"] == source


def test_ground_atomic_entity_replaces_literal_newline_in_value():
    source = "№ 24\n(27 796)"
    entity = {
        "type": "registration_number",
        "value": "№ 24\\n(27 796)",
        "evidence": "не подтверждено",
    }
    grounded = _ground_entity_in_source(entity, source)
    assert grounded["value"] == source
    assert grounded["evidence"] == source


def test_process_entity_tolerates_null_page_and_paragraph():
    entity = {
        "type": "document_title",
        "value": "Название",
        "evidence": "Название",
        "page": None,
        "paragraph": None,
    }
    processed = _process_entity(entity, "Название", page=2)
    assert processed is not None
    assert processed["page"] == 2
    assert processed["paragraph"] == 0


def test_collect_entities_splits_stitched_reference_data_by_source_lines():
    source = "УДК 004.8\nЖурнал\nISSN 1234-5678\nТекст\nISBN 978-5-00000-000-0"
    raw = [{
        "type": "reference_data",
        "value": "УДК 004.8\nISSN 1234-5678\nISBN 978-5-00000-000-0",
        "evidence": "УДК 004.8\nЖурнал\nISSN 1234-5678\nISBN 978-5-00000-000-0",
        "confidence": 1.0,
    }]
    result = VlmClient._collect_entities(raw, source, page=1)
    assert [item["value"] for item in result] == [
        "УДК 004.8", "ISSN 1234-5678", "ISBN 978-5-00000-000-0",
    ]
    assert all(item["value"] == item["evidence"] for item in result)


def test_collect_entities_drops_unverifiable_evidence():
    raw = [{
        "type": "document_title",
        "value": "Выдуманное название",
        "evidence": "Тоже выдумка",
        "confidence": 1.0,
    }]
    assert VlmClient._collect_entities(raw, "Настоящий текст", page=1) == []


def test_ground_document_reference_keeps_exact_source_grammar():
    source = "Руководствуясь Законом Российской Федерации от 21 июля 1993 г. № 5485-1 «О государственной тайне», комиссия установила порядок."
    evidence = "Законом Российской Федерации от 21 июля 1993 г. № 5485-1 «О государственной тайне»"
    entity = {
        "type": "document_reference",
        "value": "Закон Российской Федерации от 21 июля 1993 г. № 5485-1 «О государственной тайне»",
        "evidence": evidence,
    }
    grounded = _ground_entity_in_source(entity, source)
    assert grounded["value"] == evidence
    assert grounded["evidence"] == evidence


def test_ground_document_reference_does_not_substitute_another_number():
    evidence = "Законом Российской Федерации от 21 июля 1993 г. № 5485-1"
    entity = {
        "type": "document_reference",
        "value": "Закон Российской Федерации от 21 июля 1993 г. № 9999-9",
        "evidence": evidence,
    }
    grounded = _ground_entity_in_source(entity, evidence)
    assert grounded["value"] == entity["value"]


def test_ensure_document_text_entity_uses_clean_content_boundaries():
    source = (
        "УТВЕРЖДАЮ\nД.Бачурин\n\nЗАКЛЮЧЕНИЕ\n\n"
        "Первый содержательный абзац документа.\n\n"
        "Последний содержательный абзац документа.\n\n"
        "[HANDWRITTEN: signature] Руденкова Е.Г."
    )
    clean = (
        "ЗАКЛЮЧЕНИЕ\n\nПервый содержательный абзац документа.\n\n"
        "Последний содержательный абзац документа."
    )
    entities = ensure_document_text_entity([], source_text=source, clean_text=clean)
    assert len(entities) == 1
    body = entities[0]
    assert body["type"] == "document_text"
    assert body["value"] == clean
    assert body["evidence"] == clean



def test_ensure_document_text_skips_changed_title_and_falls_back_to_raw_ocr():
    source = (
        "ПЕЧАТНЫЙ ЗАГОЛОВОК\n\nПервый содержательный абзац документа.\n\n"
        "Последний содержательный абзац документа."
    )
    clean = (
        "Изменённый заголовок, которого не было в OCR\n\n"
        "Первый содержательный абзац документа.\n\n"
        "Последний содержательный абзац документа."
    )
    entities = ensure_document_text_entity([], source_text=source, clean_text=clean)
    assert entities[0]["value"] == source[source.index("Первый"):]
    assert entities[0]["evidence"] == entities[0]["value"]

    short_clean = "Короткий текст."
    fallback = ensure_document_text_entity([], source_text=source, clean_text=short_clean)
    assert fallback == []

    schematic_source = (
        "Приложение Б\n\n| Литера | Масса | Система АПЧМ СОЦ |\n"
        "| Разраб. | Иванов | Схема электрическая функциональная |"
    )
    schematic = ensure_document_text_entity(
        [], source_text=schematic_source,
        clean_text="Приложение Б\n\nСистема АПЧМ СОЦ",
    )
    assert schematic[0]["value"] == "Система АПЧМ СОЦ"
    assert schematic[0]["evidence"] == "Система АПЧМ СОЦ"

    changed = ensure_document_text_entity(
        [], source_text=source,
        clean_text="Очищенный текст документа без совпадающих длинных строк, но с достаточным числом слов.",
    )
    assert changed[0]["value"] == source
    assert changed[0]["evidence"] == source
    assert changed[0]["confidence"] == 0.5


def test_document_date_normalized_value_recomputed_or_discarded():
    corrected = normalize_entities([{
        "type": "document_date", "value": "14.12.2026", "normalized_value": "2026-12-32",
    }])
    assert corrected[0]["normalized_value"] == "2026-12-14"

    unparsed = normalize_entities([{
        "type": "document_date", "value": "декабрь 2026", "normalized_value": "31.12.2026",
    }])
    assert unparsed[0]["normalized_value"] is None


def test_document_reference_date_is_corrected_by_grounded_evidence():
    from idp.vlm_client import _ground_entity_in_source

    evidence = "Ссылка: приказ № ОП-00343 от 01.11.2026."
    entity = {
        "type": "document_reference",
        "value": "Ссылка: приказ № ОП-00343 от 01.01.2026.",
        "evidence": evidence,
    }
    grounded = _ground_entity_in_source(entity, evidence)
    assert grounded["value"] == evidence
    assert grounded["evidence"] == evidence

    other_number = _ground_entity_in_source(
        {**entity, "value": "Ссылка: приказ № ОП-99999 от 01.01.2026."}, evidence,
    )
    assert other_number["value"] == "Ссылка: приказ № ОП-99999 от 01.01.2026."
