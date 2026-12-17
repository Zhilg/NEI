from __future__ import annotations

import json

import pytest

from idp.plaintext import to_plain_text
from idp.quality import validate_document_text
from scripts.generate_synthetic_corpus import (
    ACTIVE_ENTITY_TYPES,
    GENRES,
    HYPHEN_RE,
    build_corpus,
    generate_corpus,
)


@pytest.mark.parametrize("count", [10, 100, 1000])
def test_corpus_counts_are_unique_and_cover_all_genres(count: int):
    documents = build_corpus(count, seed=20261217)
    assert len(documents) == count
    assert len({item["filename"] for item in documents}) == count
    assert len({item["title"] for item in documents}) == count
    assert len({item["source_text"] for item in documents}) == count
    assert {item["genre"] for item in documents} == set(GENRES)
    assert all(HYPHEN_RE.search(item["source_text"]) for item in documents)
    assert all(not HYPHEN_RE.search(item["expected_text"]) for item in documents)
    assert all(validate_document_text(item["expected_text"]) == [] for item in documents)
    for item in documents:
        cleaned = to_plain_text(item["source_text"])
        assert all(snippet in cleaned for snippet in item["expected"]["required"])
        assert all(snippet not in cleaned for snippet in item["expected"]["forbidden"])


def test_corpus_is_reproducible_and_gold_uses_only_active_types():
    first = build_corpus(10, seed=12345)
    second = build_corpus(10, seed=12345)
    assert first == second
    assert build_corpus(10, seed=54321) != first
    order = next(item for item in first if item["genre"] == "order")
    assert {entity["type"] for entity in order["entities"]} == ACTIVE_ENTITY_TYPES
    for document in first:
        for entity in document["entities"]:
            assert entity["type"] in ACTIVE_ENTITY_TYPES
            assert entity["value"]
            assert entity["evidence"]
            assert entity["page"] == 1


def test_generator_writes_pdf_targets_and_independent_manifest(tmp_path):
    output = tmp_path / "corpus"
    report = generate_corpus(output, count=10, seed=20261217)
    assert report["status"] == "ok"
    assert report["documents"] == report["pdf_files"] == report["target_files"] == 10
    assert report["hyphenation_cases"] == 10
    assert all(report["checks"].values())
    expected = json.loads((output / "expected.json").read_text(encoding="utf-8"))
    manifest = json.loads((output / "manifest.json").read_text(encoding="utf-8"))
    assert len(expected) == len(manifest) == 10
    for item in manifest:
        pdf = output / "input" / item["file"]
        target_path = output / "targets" / f"{pdf.stem}.json"
        assert pdf.stat().st_size > 500
        target = json.loads(target_path.read_text(encoding="utf-8"))
        assert target["source_text"] != target["expected_text"]
        assert target["title"] in target["expected_text"]
        assert all("bbox" in entity for entity in target["entities"])
        assert "квалификации" in target["expected_text"]
        assert "квали-\nфикации" in target["source_text"]
        body = next(entity for entity in target["entities"] if entity["type"] == "document_text")
        assert target["title"] not in body["value"]
        assert "квалификации" in body["value"]
        assert "квали-\nфикации" in body["evidence"]
        assert body["evidence"] in target["source_text"]
