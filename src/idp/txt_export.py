"""Export plain-text files for processed documents.

Every processed document gets its own flat text file in ``<output_root>/txts/``,
named after the original file:

    txts/<original name>.txt   plain document content

For sources that split into several documents (collections, journals, almanacs),
each article gets ``<original name>_2.txt``, ``<original name>_3.txt`` and so on.

There are no subfolders and no sidecar metadata files — only the ``.txt`` file
with the document text. Rubricator codes and document metadata remain in
``results.jsonl`` / ``results_readable.json``.
"""

from __future__ import annotations

import logging
import re
import threading
from pathlib import Path

from idp.config import settings

logger = logging.getLogger(__name__)

_UNSAFE_NAME_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]+')


def _sanitize_name(name: str) -> str:
    cleaned = _UNSAFE_NAME_RE.sub("_", " ".join(name.split())).strip().strip(".")
    if len(cleaned) > 240:
        cleaned = cleaned[:240].rstrip(" .")
    return cleaned or "unnamed"


class TxtExporter:
    """Writes one flat ``txts/<original name>.txt`` per document."""

    def __init__(self, output_root: Path | None = None) -> None:
        self.root = (output_root or settings.output_root) / "txts"
        self.root.mkdir(parents=True, exist_ok=True)
        # Занятые имена предзагружаем с диска: экспортер создаётся заново
        # при каждом запуске воркера, и без этого одноимённый файл из другой
        # папки (API/a.pdf и API/API/a.pdf — в корпусе часто) после рестарта
        # перезаписал бы чужой txt.
        self._used: set[str] = {p.stem.casefold() for p in self.root.glob("*.txt")}
        self._used.discard("")
        # export вызывается из потоков (asyncio.to_thread) параллельно —
        # выбор свободного имени должен быть атомарным.
        self._lock = threading.Lock()

    def export(self, text: str, *, name: str, reuse: str | None = None) -> Path:
        """Write ``text`` to ``txts/<name>.txt``.

        ``name`` is the original file stem.  Name collisions (the same stem in
        different folders, or several documents from one collection) get a
        ``_2``, ``_3`` ... suffix so nothing is overwritten.

        ``reuse`` — прежнее имя этого же файла (из журнала): перезаписываем
        его на месте, не плодя ``_2`` рядом со старой версией.
        """
        base = _sanitize_name(name)
        previous = _sanitize_name(reuse) if reuse is not None else None
        with self._lock:
            candidate = previous if previous == base else base
            counter = 2
            while candidate.casefold() in self._used and candidate != previous:
                candidate = f"{base}_{counter}"
                counter += 1
            self._used.add(candidate.casefold())
        out_path = self.root / f"{candidate}.txt"
        temporary = out_path.with_suffix(".txt.tmp")
        temporary.write_text((text or "").strip() + "\n", encoding="utf-8")
        temporary.replace(out_path)
        return out_path

    def remove(self, stem: str) -> None:
        """Remove an owned previous result after its replacement was written."""
        candidate = _sanitize_name(stem)
        with self._lock:
            self._used.discard(candidate.casefold())
        (self.root / f"{candidate}.txt").unlink(missing_ok=True)
