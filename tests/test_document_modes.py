from __future__ import annotations

import asyncio
import hashlib
import json

from idp.config import settings
from idp.worker import Worker

SOURCE = """Министерство обороны Российской Федерации
ПРИКАЗ
14.12.2026
№ 123/4

О проведении проверки

Провести проверку учета документов и представить отчет руководителю.
Ответственному исполнителю обеспечить полноту и достоверность итоговых сведений.
"""


def _run(mode: str, *, force: bool = False):
    asyncio.run(Worker(mode=mode, force=force).run())


def _results(workspace):
    path = workspace.output / "results.jsonl"
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


def test_text_entities_and_all_are_independent(workspace, stub_server, monkeypatch):
    monkeypatch.setattr(settings, "title_vlm_enabled", True)
    source = workspace.input / "order.txt"
    source.write_text(SOURCE, encoding="utf-8")

    _run("text")
    txt = workspace.output / "txts" / "О проведении проверки.txt"
    entity_json = workspace.output / "entities" / "О проведении проверки.json"
    assert txt.is_file()
    assert not entity_json.exists()
    assert "Министерство обороны" not in txt.read_text(encoding="utf-8")
    assert "Провести проверку" in txt.read_text(encoding="utf-8")
    assert _results(workspace)[-1]["mode"] == "text"
    before_text = txt.read_text(encoding="utf-8")
    before = hashlib.sha256(txt.read_bytes()).hexdigest()

    _run("entities")
    assert entity_json.is_file()
    assert hashlib.sha256(txt.read_bytes()).hexdigest() == before, (
        f"TXT changed in entities mode:\nBEFORE={before_text!r}\nAFTER={txt.read_text(encoding='utf-8')!r}"
    )
    payload = json.loads(entity_json.read_text(encoding="utf-8"))
    assert payload["schema_version"] == "entity-v2"
    assert {item["type"] for item in payload["entities"]} >= {
        "federal_executive_body", "document_type", "document_date",
        "registration_number", "document_title",
    }
    assert _results(workspace)[-1]["mode"] == "entities"
    assert "txts" not in _results(workspace)[-1]

    _run("all", force=True)
    assert txt.is_file() and entity_json.is_file()
    record = _results(workspace)[-1]
    assert record["mode"] == "all"
    assert record["txts"] == ["О проведении проверки"]
    assert record["entity_files"] == ["О проведении проверки"]
    assert record["status"] == "ok", record.get("quality")


def test_second_identical_mode_is_idempotent(workspace, stub_server, monkeypatch):
    monkeypatch.setattr(settings, "title_vlm_enabled", True)
    (workspace.input / "order.txt").write_text(SOURCE, encoding="utf-8")
    _run("all")
    requests = len(stub_server.state.requests)
    _run("all")
    assert len(stub_server.state.requests) == requests
    assert len(_results(workspace)) == 1


def test_cli_mode_comes_from_explicit_argument(monkeypatch):
    from idp import worker

    monkeypatch.setattr(
        "sys.argv", ["idp", "--mode", "entities"],
    )
    args = worker._parse_args()
    assert args.mode == "entities"



def test_generic_vlm_section_title_uses_printed_document_heading(monkeypatch):
    from idp import worker

    async def fake_title(*, text):
        return {"title": "Across", "evidence": "Across"}

    monkeypatch.setattr(settings, "title_vlm_enabled", True)
    monkeypatch.setattr(worker, "extract_document_title", fake_title)

    info = asyncio.run(Worker(mode="text")._title_for_document(
        "Unit 6/3 Variant 2\n\nAcross\n\n4. приложение",
    ))

    assert info["title"] == "Unit 6/3 Variant 2"
    assert info["method"] == "fallback"
