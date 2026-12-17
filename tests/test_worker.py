"""Tests for the text-only worker: TXT export, rubricators, watch mode."""

from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path

from idp.worker import Worker, _split_into_documents

import pytest

_FONT = Path(__file__).resolve().parents[1] / "src" / "idp" / "fonts" / "LiberationSerif-Regular.ttf"


@pytest.fixture()
def ocr_stub(monkeypatch):
    """Детерминированная замена OCR для всех PDF в тестах пайплайна.

    Тесты механики (архив, журнал, watch) не должны требовать живой vLLM.
    Извлечение текстового слоя здесь имитирует идеальное распознавание;
    рабочий код всегда вызывает VLM-OCR и сам текстовый слой PDF не читает.
    """
    from idp import worker as worker_mod

    async def fake(self, file_path: Path, relative: Path) -> tuple[str, int]:
        if file_path.suffix.lower() == ".pdf":
            return worker_mod._extract_text(file_path)
        return "", 0

    monkeypatch.setattr(worker_mod.Worker, "_reconstruct_with_vlm", fake)


def make_text_pdf(path: Path, heading: str, body: str, pages: int = 2) -> Path:
    """A PDF whose embedded text layer really contains Cyrillic (TTF font)."""
    import fitz

    path.parent.mkdir(parents=True, exist_ok=True)
    doc = fitz.open()
    for page_number in range(1, pages + 1):
        page = doc.new_page()
        page.insert_text((72, 72), f"{heading} (стр. {page_number})", fontsize=14,
                         fontname="lib", fontfile=str(_FONT))
        page.insert_textbox(fitz.Rect(72, 100, 523, 400), body, fontsize=11,
                            fontname="lib", fontfile=str(_FONT))
    doc.save(str(path))
    doc.close()
    return path


def make_scan_pdf(path: Path, pages: int = 2) -> Path:
    """A PDF without a text layer: pages are pure images, like a real scan."""
    import fitz

    from tests import fixtures

    path.parent.mkdir(parents=True, exist_ok=True)
    page_png = fixtures.make_png(path.parent / "_scan_page.png", 400, 300)
    doc = fitz.open()
    for _ in range(pages):
        page = doc.new_page(width=400, height=300)
        page.insert_image(page.rect, filename=str(page_png))
    doc.save(str(path))
    doc.close()
    page_png.unlink(missing_ok=True)
    return path


def _read_results(output_root: Path) -> list[dict]:
    results_path = output_root / "results.jsonl"
    if not results_path.exists():
        return []
    return [
        json.loads(line)
        for line in results_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def _run(worker: Worker, **kwargs) -> None:
    asyncio.run(worker.run(**kwargs))


BODY = (
    "УДК 51.78\n"
    "ГРНТИ 12.34.56\n"
    "Отчёт описывает выполненные работы за отчётный период и приводит "
    "сводные показатели по объекту. Значения параметров уточняются вручную "
    "и согласуются с заказчиком перед подписанием акта сдачи-приёмки."
)


def test_pdf_to_txt_rubricators(workspace, ocr_stub):
    make_text_pdf(workspace.input / "report.pdf", "Отчёт о работах", BODY)
    _run(Worker())

    txt = workspace.output / "txts" / "Отчёт о работах.txt"
    assert txt.is_file(), "flat txts/<name>.txt must be written"
    content = txt.read_text(encoding="utf-8")
    assert "Отчёт о работах" in content

    results = _read_results(workspace.output)
    assert len(results) == 1
    record = results[0]
    assert record["status"] == "ok"
    codes = {
        (rubric["type"], rubric["number"])
        for doc in record["documents"]
        for rubric in doc["rubricators"]
    }
    assert ("УДК", "51.78") in codes
    assert ("ГРНТИ", "12.34.56") in codes



def test_rerun_skips_processed(workspace, ocr_stub):
    make_text_pdf(workspace.input / "report.pdf", "Отчёт о работах", BODY)
    _run(Worker())
    _run(Worker())

    assert len(_read_results(workspace.output)) == 1, "second run must skip the file"


def test_new_file_processed_in_second_run(workspace, ocr_stub):
    make_text_pdf(workspace.input / "first.pdf", "Первый отчёт", BODY)
    _run(Worker())

    make_text_pdf(workspace.input / "second.pdf", "Второй отчёт", BODY)
    _run(Worker())

    assert (workspace.output / "txts" / "Второй отчёт.txt").is_file()
    assert len(_read_results(workspace.output)) == 2


def test_watch_processes_file_appearing_later(workspace, ocr_stub):
    async def scenario() -> None:
        worker = Worker()
        task = asyncio.create_task(worker.run(watch=True, interval=0.1, settle=0))
        await asyncio.sleep(0.3)
        make_text_pdf(workspace.input / "late.pdf", "Поздний отчёт", BODY)
        txt = workspace.output / "txts" / "Поздний отчёт.txt"
        for _ in range(100):
            if txt.exists():
                break
            await asyncio.sleep(0.1)
        task.cancel()
        await asyncio.wait_for(task, timeout=5)

    asyncio.run(asyncio.wait_for(scenario(), timeout=30))

    assert (workspace.output / "txts" / "Поздний отчёт.txt").is_file()
    results = _read_results(workspace.output)
    assert len(results) == 1 and results[0]["file"] == "late.pdf"


def test_watch_settle_delays_fresh_files(workspace):
    """A file that is still being copied (fresh mtime) is not picked up yet."""
    make_text_pdf(workspace.input / "copying.pdf", "Отчёт о работах", BODY)

    async def scenario() -> None:
        worker = Worker()
        task = asyncio.create_task(worker.run(watch=True, interval=0.1, settle=3600))
        await asyncio.sleep(0.5)
        task.cancel()
        await asyncio.wait_for(task, timeout=5)

    asyncio.run(asyncio.wait_for(scenario(), timeout=30))

    assert not _read_results(workspace.output), "fresh file must wait for the settle window"
    assert not (workspace.output / "txts" / "copying.pdf").exists()


def test_scan_pdf_without_text_layer_goes_through_vlm(workspace, stub_server):
    """Скан без текстового слоя обязан обрабатываться, а не скипаться."""
    make_scan_pdf(workspace.input / "scan.pdf")
    _run(Worker())

    results = _read_results(workspace.output)
    assert len(results) == 1
    record = results[0]
    assert record["status"] == "ok", record.get("error")
    assert record["pages"] == 2

    txt = workspace.output / "txts" / "scan.txt"
    assert txt.is_file()
    assert txt.read_text(encoding="utf-8").strip(), "VLM must return some text"
    # Рендеры страниц — временные, на диске не остаются
    assert not (workspace.output / "rendered").exists()


def test_png_scan_goes_through_vlm(workspace, stub_server):
    """PNG/JPEG — это скан по определению: всегда через VLM."""
    from tests import fixtures

    fixtures.make_png(workspace.input / "photo.png", 600, 400)
    _run(Worker())

    results = _read_results(workspace.output)
    assert len(results) == 1
    assert results[0]["status"] == "ok", results[0].get("error")
    assert results[0]["pages"] == 1
    assert (workspace.output / "txts" / "photo.txt").is_file()


def test_many_files_processed_in_parallel(workspace, ocr_stub):
    """Пачка файлов проходит быстро: очередь воркеров, а не файл за файлом."""
    for i in range(24):
        make_text_pdf(workspace.input / f"doc_{i:02d}.pdf", f"Отчёт {i}", BODY)

    start = time.perf_counter()
    _run(Worker())
    elapsed = time.perf_counter() - start

    results = _read_results(workspace.output)
    assert len(results) == 24
    assert all(r["status"] == "ok" for r in results)
    assert len(list((workspace.output / "txts").glob("*.txt"))) == 24
    assert elapsed < 30, f"24 files took {elapsed:.1f}s — parallelism regressed"


def test_html_folder_and_docx(workspace, stub_server):
    # stub_server нужен: make_docx кладёт figure.png рядом в input,
    # а картинки теперь идут через VLM.
    from tests import fixtures

    fixtures.make_docx(workspace.input / "spec.docx")
    _run(Worker())

    txt = workspace.output / "txts" / "Техническое задание.txt"
    assert txt.is_file()
    assert "Назначение" in txt.read_text(encoding="utf-8")
    # make_docx кладёт figure.png рядом в input — он тоже обрабатывается (skip),
    # поэтому ищем именно запись про DOCX.
    results = _read_results(workspace.output)
    docx_records = [r for r in results if r["type"] == "docx"]
    assert docx_records and docx_records[0]["status"] == "ok"


def test_order_electronic_signature_does_not_split_document(tmp_path: Path):
    source = (
        "Министерство обороны Российской Федерации\nПРИКАЗ\n№ 123/4\n\n"
        "О проведении проверки\n\nОсновной текст приказа с достаточным содержанием.\n\n"
        "Документ подписан электронной подписью: сертификат № AA11."
    )
    documents = _split_into_documents(source, tmp_path / "order.txt")
    assert len(documents) == 1
    assert documents[0]["text"] == source


def test_material_sentence_does_not_split_article(tmp_path: Path):
    source = (
        "Научный вестник № 1/2026\nМетоды анализа устойчивости\n\n"
        "Материал посвящен анализу устойчивости программного комплекса.\n"
        "Повышение квалификации сотрудников обеспечивает единый порядок работы."
    )
    documents = _split_into_documents(source, tmp_path / "article.pdf")
    assert len(documents) == 1
    assert "Материал посвящен" in documents[0]["text"]


def test_explicit_material_marker_still_splits_collection(tmp_path: Path):
    source = (
        "Сборник материалов\nМатериал\nПервая самостоятельная статья.\n\n"
        "Материал\nВторая самостоятельная статья."
    )
    documents = _split_into_documents(source, tmp_path / "collection.pdf")
    assert len(documents) == 3
    assert documents[1]["text"].startswith("Материал\nПервая")
    assert documents[2]["text"].startswith("Материал\nВторая")


def test_vlm_title_is_restored_as_grounded_entity():
    from idp.vlm_client import ensure_document_title_entity

    source = "УДК 004.17\n\nМетоды анализа проекта Меридиан 0008\n\nОсновной текст."
    entities = ensure_document_title_entity(
        [], title="Методы анализа проекта Меридиан 0008",
        evidence="Методы анализа проекта Меридиан 0008", source_text=source,
    )
    assert len(entities) == 1
    assert entities[0]["type"] == "document_title"
    assert entities[0]["value"] == "Методы анализа проекта Меридиан 0008"
    assert entities[0]["evidence"] in source

    unchanged = ensure_document_title_entity(
        entities, title="Другой заголовок", evidence="Другой заголовок", source_text=source,
    )
    assert unchanged == entities

    ungrounded = ensure_document_title_entity(
        [], title="Выдуманный заголовок", evidence="Выдуманный заголовок", source_text=source,
    )
    assert ungrounded == []

    wrong = [{
        "type": "document_title", "value": "Научный вестник № 2/2026",
        "evidence": "Научный вестник № 2/2026",
    }]
    fixed = ensure_document_title_entity(
        wrong, title="Методы анализа проекта Меридиан 0008",
        evidence="Методы анализа проекта Меридиан 0008", source_text=source,
    )
    assert len(fixed) == 1
    assert fixed[0]["value"] == "Методы анализа проекта Меридиан 0008"
