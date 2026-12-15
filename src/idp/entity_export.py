"""Atomic per-document entity JSON export, separate from plain-text output."""

from __future__ import annotations

import json
import re
import threading
from pathlib import Path

from idp.config import settings

_UNSAFE_NAME_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]+')
_MAX_FILENAME_BYTES = 255
_MAX_FILENAME_UTF16_UNITS = 255


def _truncate_stem(name: str, suffix: str) -> str:
    """Уместить stem и suffix в общий лимит ext4/NTFS, не разрывая слово."""
    byte_budget = _MAX_FILENAME_BYTES - len(suffix.encode("utf-8"))
    unit_budget = _MAX_FILENAME_UTF16_UNITS - len(suffix.encode("utf-16-le")) // 2
    end = len(name)
    while end and (
        len(name[:end].encode("utf-8")) > byte_budget
        or len(name[:end].encode("utf-16-le")) // 2 > unit_budget
    ):
        end -= 1
    candidate = name[:end].rstrip(" .")
    if end < len(name):
        at_word_boundary = re.sub(r"\s+\S*$", "", candidate).rstrip(" .")
        if at_word_boundary:
            candidate = at_word_boundary
    return candidate


def sanitize_stem(name: str, *, suffix: str = ".json.tmp") -> str:
    cleaned = _UNSAFE_NAME_RE.sub("_", " ".join(name.split())).strip().strip(".")
    return _truncate_stem(cleaned, suffix) or "unnamed"


def with_filename_suffix(base: str, extra: str, *, suffix: str) -> str:
    """Добавить суффикс коллизии, сохранив место и для atomic-расширения."""
    return f"{_truncate_stem(base, f'{extra}{suffix}')}{extra}" or "unnamed"


class EntityExporter:
    def __init__(self, output_root: Path | None = None) -> None:
        self.root = (output_root or settings.output_root) / "entities"
        self.root.mkdir(parents=True, exist_ok=True)
        self._used = {path.stem.casefold() for path in self.root.glob("*.json")}
        self._lock = threading.Lock()

    def export(self, payload: dict, *, name: str, reuse: str | None = None) -> Path:
        base = sanitize_stem(name, suffix=".json.tmp")
        with self._lock:
            candidate = sanitize_stem(reuse, suffix=".json.tmp") if reuse else base
            if candidate.casefold() != base.casefold():
                candidate = base
            counter = 2
            while candidate.casefold() in self._used and candidate.casefold() != (reuse or "").casefold():
                candidate = with_filename_suffix(base, f"_{counter}", suffix=".json.tmp")
                counter += 1
            self._used.add(candidate.casefold())
        path = self.root / f"{candidate}.json"
        temporary = path.with_suffix(".json.tmp")
        temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        temporary.replace(path)
        return path

    def remove(self, stem: str) -> None:
        candidate = sanitize_stem(stem)
        with self._lock:
            self._used.discard(candidate.casefold())
        (self.root / f"{candidate}.json").unlink(missing_ok=True)
