"""Generate deterministic fake Russian PDF documents and fine-tuning targets.

The PDFs deliberately contain both administrative requisites and body text.
Only the body and its printed title belong in ``expected_text``.  The source
text, cleaned target and text/bbox entity evidence are stored independently so
model output can be compared with a known answer rather than with its own OCR.

Run inside the worker image, for example:
    python scripts/generate_synthetic_corpus.py --count 10 --seed 20261217 \
        --output data/synthetic_20261217/corpus_10
"""

from __future__ import annotations

import argparse
import hashlib
import json
import random
import re
from collections import Counter
from pathlib import Path

GENRES = ("order", "article", "letter", "report", "act", "instruction")
TOPICS = (
    "Альфа", "Бастион", "Вектор", "Гранит", "Диалог", "Единство",
    "Зарница", "Импульс", "Каскад", "Меридиан", "Набат", "Орион",
)
NAMES = ("И.И. Петров", "А.А. Смирнов", "В.В. Кузнецов", "Н.Н. Орлова")
CITIES = ("Москва", "Казань", "Самара", "Новосибирск")
ACTIVE_ENTITY_TYPES = {
    "state_coat_of_arms", "armed_forces_emblem", "federal_executive_body",
    "military_unit", "position", "reference_data", "document_type",
    "document_date", "registration_number", "incoming_document_reference",
    "document_place", "access_restriction", "addressee", "approval_stamp",
    "resolution", "document_title", "document_text", "control_mark",
    "attachment_mark", "coordination_stamp", "visa", "seal", "copy_certification",
    "executor", "execution_and_filing", "receipt_mark", "document_reference",
    "signature", "electronic_signature",
}
HYPHEN_RE = re.compile(r"[^\W\d_][-\u00ad][ \t]*\n[ \t]*[^\W\d_]")


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _line(text: str = "", entity_type: str | None = None) -> dict:
    return {"text": text, "entity_type": entity_type}


def _body(index: int, topic: str, genre: str) -> list[str]:
    subject = {
        "order": "организации комплексной проверки",
        "article": "анализа устойчивости программного комплекса",
        "letter": "согласования материалов испытаний",
        "report": "оценки результатов контрольных испытаний",
        "act": "фиксации результатов приемки",
        "instruction": "подготовки и сопровождения документов",
    }[genre]
    return [
        f"Материал посвящен {subject} в рамках проекта {topic} {index:04d}.",
        "Повышение квали-\nфикации сотрудников обеспечивает единый порядок выполнения работ.",
        f"Ответственный специалист проверяет комплектность сведений и регистрирует результат по форме {index % 17 + 1}.",
        "Итоговое заключение формируется после сопоставления исходных данных и подтверждающих материалов.",
    ]


def _document_spec(index: int, seed: int) -> dict:
    genre = GENRES[index % len(GENRES)]
    rng = random.Random(seed + index * 7919)
    topic = TOPICS[(index + rng.randrange(len(TOPICS))) % len(TOPICS)]
    city = CITIES[index % len(CITIES)]
    person = NAMES[index % len(NAMES)]
    number = f"СИН-{index + 1:05d}"
    date = f"{index % 28 + 1:02d}.{index % 12 + 1:02d}.2026"
    body = _body(index + 1, topic, genre)
    title = {
        "order": f"О проверке проекта {topic} {index + 1:04d}",
        "article": f"Методы анализа проекта {topic} {index + 1:04d}",
        "letter": f"О материалах проекта {topic} {index + 1:04d}",
        "report": f"Отчет об испытаниях проекта {topic} {index + 1:04d}",
        "act": f"Акт приемки проекта {topic} {index + 1:04d}",
        "instruction": f"Инструкция для проекта {topic} {index + 1:04d}",
    }[genre]
    document_type = {
        "order": "ПРИКАЗ", "article": "Научная статья", "letter": "СЛУЖЕБНОЕ ПИСЬМО",
        "report": "ОТЧЕТ", "act": "АКТ", "instruction": "ИНСТРУКЦИЯ",
    }[genre]
    layout: list[dict] = []
    if genre == "order":
        layout.extend([
            _line("[Государственный герб Российской Федерации]", "state_coat_of_arms"),
            _line("[эмблема Вооруженных Сил Российской Федерации]", "armed_forces_emblem"),
            _line("Министерство обороны Российской Федерации", "federal_executive_body"),
            _line(f"воинская часть {70000 + index}", "military_unit"),
            _line("Начальник управления", "position"),
            _line(f"Справочно: тел. 495-{index % 900 + 100:03d}-{index % 90 + 10:02d}-{index % 90 + 10:02d}", "reference_data"),
            _line(document_type, "document_type"), _line(date, "document_date"),
            _line(f"№ {number}", "registration_number"),
            _line(f"Вх. № ВХ-{index + 1:05d} от {date}", "incoming_document_reference"),
            _line(f"г. {city}", "document_place"),
            _line("Для служебного пользования", "access_restriction"),
            _line("Начальнику управления", "addressee"), _line(person, "addressee"),
            _line("УТВЕРЖДАЮ", "approval_stamp"), _line("Начальник управления", "approval_stamp"),
            _line(person, "approval_stamp"), _line(date, "approval_stamp"),
            _line("Начальнику отдела", "resolution"),
            _line(f"Исполнить в срок до 28.12.2026, {person}", "resolution"),
        ])
    elif genre == "article":
        layout.extend([
            _line(f"УДК 004.{index % 90 + 10}", "reference_data"),
            _line(f"Научный вестник № {index % 12 + 1}/2026", "reference_data"),
        ])
    elif genre == "letter":
        layout.extend([
            _line("Федеральная служба по техническому надзору", "federal_executive_body"),
            _line(document_type, "document_type"), _line(date, "document_date"),
            _line(f"№ {number}", "registration_number"), _line(f"г. {city}", "document_place"),
            _line("Директору института прикладных исследований", "addressee"),
            _line(person, "addressee"),
        ])
    elif genre in {"report", "act", "instruction"}:
        layout.extend([
            _line(document_type, "document_type"), _line(date, "document_date"),
            _line(f"№ {number}", "registration_number"), _line(f"г. {city}", "document_place"),
        ])

    layout.extend([_line(), _line(title, "document_title"), _line()])
    for paragraph in body:
        layout.extend(_line(part) for part in paragraph.split("\n"))
        layout.append(_line())

    if genre == "article":
        layout.extend([
            _line("Список использованных источников"),
            _line(f"1. Учебное пособие по проекту {topic}. М., 2025. 120 с."),
            _line("ISBN 978-5-00000-000-0"), _line("Подписано в печать 17.12.2026. Тираж 10 экз."),
        ])
        forbidden = ["УДК", "Научный вестник", "Список использованных источников", "ISBN", "Подписано в печать"]
    elif genre == "letter":
        layout.extend([
            _line(f"Приложение: описание материалов проекта {topic} на 2 л. в 1 экз.", "attachment_mark"),
            _line(f"Исп.: {person}, тел. 495-100-20-30.", "executor"),
            _line(person, "signature"),
        ])
        forbidden = ["Федеральная служба", "СЛУЖЕБНОЕ ПИСЬМО", "Приложение:", "Исп.:"]
    else:
        layout.extend([
            _line(f"Ссылка: приказ № ОП-{index + 1:05d} от 01.11.2026.", "document_reference"),
            _line("На контроле: заместитель начальника управления.", "control_mark"),
            _line(f"Приложение: план проекта {topic} на 3 л. в 1 экз.", "attachment_mark"),
            _line("СОГЛАСОВАНО", "coordination_stamp"),
            _line(f"Виза: начальник отдела, {person}, {date}.", "visa"),
            _line("М.П.", "seal"), _line(f"Копия верна: делопроизводитель {person}.", "copy_certification"),
            _line(f"Исп.: {person}, тел. 495-100-20-30.", "executor"),
            _line(f"Исполнено {date}, направлено в дело № 04-{index % 20 + 1:02d}.", "execution_and_filing"),
            _line(f"Поступило {date}, вх. № {9000 + index}.", "receipt_mark"),
            _line(person, "signature"),
            _line(f"Электронная подпись: сертификат СИН-{index + 1:05d}, {date} 12:00.", "electronic_signature"),
        ])
        forbidden = ["Министерство обороны", "СОГЛАСОВАНО", "М.П.", "Электронная подпись"]

    if genre in {"order", "report", "act", "instruction"}:
        forbidden.append(document_type)
    source_text = "\n".join(item["text"] for item in layout).strip() + "\n"
    raw_body = "\n\n".join(body)
    clean_body = "\n\n".join(part.replace("-\n", "") for part in body) + "\n"
    expected_text = title + "\n\n" + clean_body
    entities = [
        {"type": item["entity_type"], "value": item["text"], "evidence": item["text"], "page": 1}
        for item in layout if item["entity_type"]
    ]
    entities.extend([
        {"type": "document_text", "value": clean_body, "evidence": raw_body, "page": 1},
    ])
    expected_entities = sorted({entity["type"] for entity in entities})
    filename = f"{index + 1:04d}_{genre}_{topic.lower()}_{index + 1:04d}.pdf"
    return {
        "filename": filename, "genre": genre, "title": title, "source_text": source_text,
        "expected_text": expected_text, "entities": entities, "layout": layout,
        "expected": {
            "expected_title": title,
            "required": [title, body[0], body[1].replace("-\n", ""), body[2], body[-1]],
            "forbidden": forbidden,
            "expected_entities": expected_entities,
        },
    }


def build_corpus(count: int, seed: int) -> list[dict]:
    if count < 1:
        raise ValueError("count must be positive")
    documents = [_document_spec(index, seed) for index in range(count)]
    filenames = [item["filename"] for item in documents]
    titles = [item["title"] for item in documents]
    sources = [item["source_text"] for item in documents]
    assert len(set(filenames)) == count
    assert len(set(titles)) == count
    assert len(set(sources)) == count
    assert all(HYPHEN_RE.search(item["source_text"]) for item in documents)
    assert all(not HYPHEN_RE.search(item["expected_text"]) for item in documents)
    for item in documents:
        assert all(entity["type"] in ACTIVE_ENTITY_TYPES for entity in item["entities"])
        assert all(entity["evidence"] in item["source_text"] for entity in item["entities"])
    return documents


def _write_pdf(path: Path, document: dict, font_path: Path) -> None:
    import fitz

    pdf = fitz.open()
    page = pdf.new_page(width=595, height=842)
    fontsize = 11.0
    leading = 15.0
    y = 30.0
    line_positions: list[tuple[float, float, float, float]] = []
    for item in document["layout"]:
        text = item["text"]
        if text:
            page.insert_text((35, y), text, fontsize=fontsize, fontname="lib", fontfile=str(font_path))
            line_positions.append((35.0, y - fontsize, 560.0, y + 2.5))
        else:
            line_positions.append((0.0, 0.0, 0.0, 0.0))
        y += leading
    if y > 835:
        pdf.close()
        raise ValueError(f"Layout exceeds one page: {document['filename']} ({y})")
    pdf.save(path, deflate=True, garbage=4)
    pdf.close()
    for item, bbox in zip(document["layout"], line_positions, strict=True):
        if not item["entity_type"]:
            continue
        for entity in document["entities"]:
            if entity["type"] == item["entity_type"] and entity["evidence"] == item["text"] and "bbox" not in entity:
                entity["bbox"] = [round(value, 2) for value in bbox]
                entity["bbox_units"] = "pdf_points"
                break
    for entity in document["entities"]:
        if entity["type"] == "document_text":
            entity["bbox"] = [35.0, 0.0, 560.0, round(y, 2)]
            entity["bbox_units"] = "pdf_points"


def generate_corpus(output: Path, count: int, seed: int) -> dict:
    documents = build_corpus(count, seed)
    input_dir = output / "input"
    target_dir = output / "targets"
    input_dir.mkdir(parents=True, exist_ok=True)
    target_dir.mkdir(parents=True, exist_ok=True)
    if any(input_dir.iterdir()) or any(target_dir.iterdir()):
        raise FileExistsError("input and targets must be empty; use a new corpus directory")
    font_path = Path(__file__).resolve().parents[1] / "src" / "idp" / "fonts" / "LiberationSerif-Regular.ttf"
    filenames = [item["filename"] for item in documents]
    titles = [item["title"] for item in documents]
    sources = [item["source_text"] for item in documents]
    expected: dict[str, dict] = {}
    manifest: list[dict] = []
    for document in documents:
        filename = document["filename"]
        pdf_path = input_dir / filename
        _write_pdf(pdf_path, document, font_path)
        target = {key: value for key, value in document.items() if key not in {"layout", "expected"}}
        target["seed"] = seed
        (target_dir / f"{Path(filename).stem}.json").write_text(
            json.dumps(target, ensure_ascii=False, indent=2) + "\n", encoding="utf-8",
        )
        expected[filename] = document["expected"]
        manifest.append({
            "file": filename, "genre": document["genre"], "title": document["title"],
            "source_sha256": _sha(document["source_text"]),
            "expected_sha256": _sha(document["expected_text"]),
            "pdf_bytes": pdf_path.stat().st_size,
            "entities": len(document["entities"]),
        })
    (output / "expected.json").write_text(json.dumps(expected, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (output / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    report = {
        "status": "ok", "seed": seed, "documents": len(documents),
        "pdf_files": len(list(input_dir.glob("*.pdf"))), "target_files": len(list(target_dir.glob("*.json"))),
        "unique_filenames": len(set(filenames)), "unique_titles": len(set(titles)),
        "unique_sources": len(set(sources)), "genres": dict(Counter(item["genre"] for item in documents)),
        "hyphenation_cases": sum(bool(HYPHEN_RE.search(item["source_text"])) for item in documents),
        "active_entity_types": len(ACTIVE_ENTITY_TYPES),
        "gold_entities": sum(len(item["entities"]) for item in documents),
        "checks": {
            "count_matches": len(documents) == count,
            "names_unique": len(set(filenames)) == count,
            "titles_unique": len(set(titles)) == count,
            "sources_unique": len(set(sources)) == count,
            "targets_match": len(list(target_dir.glob("*.json"))) == count,
            "all_entity_types_active": True,
            "hyphenation_removed_in_targets": True,
        },
    }
    assert report["pdf_files"] == report["target_files"] == count
    assert all(report["checks"].values())
    (output / "generation_report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--count", type=int, required=True)
    parser.add_argument("--seed", type=int, default=20261217)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    report = generate_corpus(args.output, args.count, args.seed)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
