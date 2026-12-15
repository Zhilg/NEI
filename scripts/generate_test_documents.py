"""Generate a deterministic Russian document corpus and expected-results manifest.

Usage (inside the worker image):
    python scripts/generate_test_documents.py --output data/test_documents
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

ENTITY_TYPES = [
    "state_coat_of_arms", "armed_forces_emblem", "federal_executive_body",
    "military_unit", "position", "reference_data", "document_type",
    "document_date", "registration_number", "incoming_document_reference",
    "document_place", "access_restriction", "addressee", "approval_stamp",
    "resolution", "document_title", "document_text", "control_mark",
    "attachment_mark", "coordination_stamp", "visa", "seal", "copy_certification",
    "executor", "execution_and_filing", "receipt_mark", "document_reference",
    "signature", "electronic_signature",
]

ORDER = """[Государственный герб Российской Федерации]
[эмблема Вооруженных Сил Российской Федерации]
Министерство обороны Российской Федерации
воинская часть 12345
Начальник управления
Справочно: тел. 123-45-67
ПРИКАЗ
14.12.2026
№ 123/4
Вх. № 77 от 01.12.2026
г. Москва
Для служебного пользования
Начальнику управления
полковнику С.С. Сидорову

УТВЕРЖДАЮ
Начальник управления
И.И. Петров
14.12.2026

Начальнику отдела
Исполнить в срок до 20.12.2026
А.А. Волков

О проведении
комплексной проверки

В целях повышения качества служебной деятельности приказываю:

1. Провести комплексную проверку организации учета документов и соблюдения установленного порядка работы с ними.
2. Начальнику отдела подготовить отчет о результатах проверки и представить предложения по устранению выявленных недостатков.
3. Ответственным за координацию назначить заместителя начальника управления.

Ссылка: приказ Министра обороны № 10 от 05.11.2026.
На контроле: заместитель начальника управления.
Приложение: план проверки на 3 л. в 1 экз.
СОГЛАСОВАНО
Виза: начальник отдела, В.В. Кузнецов, 14.12.2026.
М.П.
Копия верна: делопроизводитель Н.Н. Орлова.
Исп.: А.А. Смирнов, тел. 123-45-67.
Исполнено 14.12.2026, направлено в дело № 04-12.
Поступило 14.12.2026, вх. № 901.
И.И. Петров
Документ подписан электронной подписью: сертификат № AA11, 14.12.2026 12:00.
"""

LETTER = """Федеральная служба по техническому надзору
Служебное письмо
15.12.2026
№ 18/9
г. Москва
Директору института
доктору технических наук Б.Б. Борисову

О направлении материалов
для рассмотрения

Направляем материалы проверки для рассмотрения в установленном порядке.
Просим представить мотивированное заключение в срок до 25 декабря 2026 года.
В случае необходимости уточнения сведений просим связаться с ответственным исполнителем.

Приложение: описание материалов на 2 л. в 1 экз.
Исп.: М.М. Морозова, тел. 234-56-78.
И.И. Иванов
"""

REPORT = """УДК 004.8
Научный вестник № 12/2026
ISSN 1234-5678

Методика оценки
устойчивости программных систем

Содержание
Введение ........ 3
1. Назначение методики ........ 5
2. Порядок оценки ........ 9
Заключение ........ 14

1. Назначение методики

Методика предназначена для сравнительной оценки устойчивости программных систем к отказам компонентов.
Оценка проводится по результатам контролируемых испытаний и анализа журналов работы системы.

2. Порядок оценки

Исполнитель фиксирует исходную конфигурацию, проводит серию испытаний и рассчитывает итоговые показатели.
Для каждого показателя сохраняются исходные измерения, условия эксперимента и способ расчета.

| Показатель | Норма | Результат |
|---|---|---|
| Время восстановления | до 30 с | 18 с |
| Доля успешных запросов | не менее 99 % | 99,7 % |

Заключение

Предложенная методика обеспечивает повторяемость оценки и позволяет сопоставлять результаты независимых испытаний.

Список использованных источников
1. Иванов И.И. Надежность программных систем. М., 2024. 200 с.
2. Петров П.П. Методы испытаний. СПб., 2025. 180 с.
3. Сидоров С.С. Анализ отказов. М., 2026. 240 с.
ISBN 978-5-00000-000-0
Подписано в печать 14.12.2026. Тираж 100 экз.
"""

SCAN = """Военный вестник № 11/2026

Отчет о проверке
учета документов

Проверка подтвердила ведение учета документов в соответствии с установленным порядком.
Выявленные замечания не влияют на сохранность документов и полноту регистрационных данных.
Ответственному исполнителю поручено завершить корректировку учетных форм до 20 декабря 2026 года.

Страница 1 из 1
"""


def _manifest() -> dict:
    common_order = {
        "expected_title": "О проведении комплексной проверки",
        "required": ["В целях повышения качества", "Провести комплексную проверку", "Ответственным за координацию"],
        "forbidden": ["Министерство обороны", "УТВЕРЖДАЮ", "Для служебного пользования", "Документ подписан электронной подписью"],
        "expected_entities": ENTITY_TYPES,
    }
    return {
        "order_source.txt": common_order,
        "letter_source.txt": {
            "expected_title": "О направлении материалов для рассмотрения",
            "required": ["Направляем материалы проверки", "мотивированное заключение"],
            "forbidden": ["Федеральная служба", "Приложение:", "Исп.:"],
            "expected_entities": ["federal_executive_body", "document_type", "document_date", "registration_number", "addressee", "document_title"],
        },
        "report_source.txt": {
            "expected_title": "Методика оценки устойчивости программных систем",
            "required": ["Методика предназначена", "Время восстановления  до 30 с  18 с", "Предложенная методика"],
            "forbidden": ["Содержание", "Введение ........", "Список использованных источников", "Иванов И.И. Надежность", "ISBN", "Тираж"],
            "expected_entities": ["document_title", "document_text"],
        },
        "multiline_source.txt": {
            "expected_title": "О подготовке и проведении ежегодной итоговой проверки документооборота",
            "required": ["Сформировать межведомственную рабочую группу"],
            "forbidden": ["СОГЛАСОВАНО", "М.П."],
            "expected_entities": ["document_title", "document_text"],
        },
        "letter_source.docx": {
            "expected_title": "О направлении материалов для рассмотрения",
            "required": ["Направляем материалы проверки"],
            "forbidden": ["Приложение:"],
            "expected_entities": ["document_title"],
        },
        "report_source.pdf": {
            "expected_title": "Методика оценки устойчивости программных систем",
            "required": ["Методика предназначена"],
            "forbidden": ["Список использованных источников", "ISBN"],
            "expected_entities": ["document_title"],
        },
        "scan_source.png": {
            "expected_title": "Отчет о проверке учета документов",
            "required": ["Проверка подтвердила", "Выявленные замечания"],
            "forbidden": ["Военный вестник", "Страница 1 из 1"],
            "expected_entities": ["document_title", "document_text"],
        },
    }


def generate_documents(output: Path) -> dict:
    output.mkdir(parents=True, exist_ok=True)
    (output / "order_source.txt").write_text(ORDER, encoding="utf-8")
    (output / "letter_source.txt").write_text(LETTER, encoding="utf-8")
    (output / "report_source.txt").write_text(REPORT, encoding="utf-8")
    multiline = """СОГЛАСОВАНО
Начальник отдела
В.В. Васильев

О подготовке и проведении
ежегодной итоговой проверки
документооборота

1. Сформировать межведомственную рабочую группу для подготовки ежегодной итоговой проверки.
2. Утвердить план мероприятий и обеспечить участие представителей всех заинтересованных подразделений.
3. Представить итоговый аналитический материал руководителю в установленный срок.

М.П.
"""
    (output / "multiline_source.txt").write_text(multiline, encoding="utf-8")

    from docx import Document
    document = Document()
    for block in LETTER.split("\n\n"):
        document.add_paragraph(block)
    document.save(output / "letter_source.docx")

    root = Path(__file__).resolve().parents[1]
    font = root / "src" / "idp" / "fonts" / "LiberationSerif-Regular.ttf"
    import fitz
    pdf = fitz.open()
    page = pdf.new_page(width=595, height=842)
    y = 45
    for line in REPORT.splitlines():
        if y > 790:
            page = pdf.new_page(width=595, height=842)
            y = 45
        page.insert_text((45, y), line, fontsize=10, fontname="lib", fontfile=str(font))
        y += 17
    pdf.save(output / "report_source.pdf")
    pdf.close()

    from PIL import Image, ImageDraw, ImageFont
    image = Image.new("RGB", (1654, 2339), "white")
    draw = ImageDraw.Draw(image)
    loaded_font = ImageFont.truetype(str(font), 32)
    y = 100
    for line in SCAN.splitlines():
        draw.text((100, y), line, fill="black", font=loaded_font)
        y += 65
    image.save(output / "scan_source.png")

    manifest = _manifest()
    (output / "expected.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8",
    )
    return manifest


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path("data/test_documents"))
    args = parser.parse_args()
    manifest = generate_documents(args.output)
    print(f"Generated {len(manifest)} documents in {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
