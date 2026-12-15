from __future__ import annotations

import asyncio

from idp.config import settings
from idp.vlm_client import extract_document_title
from tests import vlm_stub
from tests.vlm_stub import StubServer


def test_vlm_title_preserves_multiline_source_title(stub_server):
    source = "Министерство обороны Российской Федерации\nПРИКАЗ\n\nО подготовке и проведении\nежегодной итоговой проверки\nдокументооборота\n\nОсновной текст документа."
    result = asyncio.run(extract_document_title(text=source))
    assert result is not None
    assert result["title"] == "О подготовке и проведении\nежегодной итоговой проверки\nдокументооборота"
    assert result["evidence"] in source


def test_vlm_title_rejects_invented_topic(stub_server, monkeypatch):
    monkeypatch.setattr(
        vlm_stub, "title_for_request",
        lambda _text: '{"title": "Краткий пересказ темы", "evidence": "Краткий пересказ темы"}',
    )
    result = asyncio.run(extract_document_title(text="Настоящий заголовок\n\nТекст документа."))
    assert result is None


def test_vlm_title_rejects_title_outside_evidence(stub_server, monkeypatch):
    monkeypatch.setattr(
        vlm_stub, "title_for_request",
        lambda _text: '{"title": "Другой заголовок", "evidence": "Настоящий заголовок"}',
    )
    result = asyncio.run(extract_document_title(text="Настоящий заголовок\n\nТекст документа."))
    assert result is None


def test_vlm_title_grounds_bad_evidence_by_exact_title(stub_server, monkeypatch):
    source = "О подготовке и проведении\nежегодной итоговой проверки\nдокументооборота\n\nТекст."
    monkeypatch.setattr(
        vlm_stub, "title_for_request",
        lambda _text: (
            '{"title": "О подготовке и проведении ежегодной итоговой проверки документооборота", '
            '"evidence": "О подготовке и проведении\\nежегодной итоговой проверки\\ndoкументооборота"}'
        ),
    )
    result = asyncio.run(extract_document_title(text=source))
    assert result is not None
    assert result["method"] == "vlm"
    assert result["evidence"] == source[:source.index("\n\nТекст.")]
