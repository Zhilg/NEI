from __future__ import annotations

from pathlib import Path

from idp.entity_export import EntityExporter, sanitize_stem
from idp.quality import validate_title
from idp.txt_export import TxtExporter


LONG_RUSSIAN_TITLE = (
    "РЕШЕНИЕ о размещении научно-информационных материалов в информационном "
    "ресурсе Системы военно-научной информации Вооружённых Сил Российской Федерации"
)


def _assert_portable_filename(path: Path) -> None:
    assert path.is_file()
    assert len(path.name.encode("utf-8")) <= 255
    assert len(path.name.encode("utf-16-le")) // 2 <= 255


def test_long_cyrillic_title_fits_atomic_txt_and_json_names(tmp_path: Path):
    txt_exporter = TxtExporter(tmp_path)
    entity_exporter = EntityExporter(tmp_path)

    txt = txt_exporter.export("Содержание документа.", name=LONG_RUSSIAN_TITLE)
    txt_collision = txt_exporter.export("Другой документ.", name=LONG_RUSSIAN_TITLE)
    entity = entity_exporter.export({"entities": []}, name=LONG_RUSSIAN_TITLE)
    entity_collision = entity_exporter.export({"entities": []}, name=LONG_RUSSIAN_TITLE)

    for path in (txt, txt_collision, entity, entity_collision):
        _assert_portable_filename(path)
    assert txt_collision.stem.endswith("_2")
    assert entity_collision.stem.endswith("_2")
    assert not txt.stem.endswith("Вооруж")


def test_filename_truncation_does_not_cut_last_word():
    stem = sanitize_stem("А" * 100 + " " + "Б" * 200, suffix=".txt.tmp")
    assert stem == "А" * 100


def test_title_validation_uses_the_same_portable_name(tmp_path: Path):
    txt = TxtExporter(tmp_path).export("Текст документа.", name=LONG_RUSSIAN_TITLE)
    issues = validate_title(
        LONG_RUSSIAN_TITLE,
        source_text=LONG_RUSSIAN_TITLE,
        evidence=LONG_RUSSIAN_TITLE,
        method="vlm",
        filename_stem=txt.stem,
    )
    assert issues == []
