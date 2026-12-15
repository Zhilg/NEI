"""Atomic per-document entity JSON export, separate from plain-text output."""

from __future__ import annotations

import json
import re
import threading
from pathlib import Path

from idp.config import settings

_UNSAFE_NAME_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]+')


def sanitize_stem(name: str) -> str:
    cleaned = _UNSAFE_NAME_RE.sub("_", " ".join(name.split())).strip().strip(".")
    if len(cleaned) > 240:
        cleaned = cleaned[:240].rstrip(" .")
    return cleaned or "unnamed"


class EntityExporter:
    def __init__(self, output_root: Path | None = None) -> None:
        self.root = (output_root or settings.output_root) / "entities"
        self.root.mkdir(parents=True, exist_ok=True)
        self._used = {path.stem.casefold() for path in self.root.glob("*.json")}
        self._lock = threading.Lock()

    def export(self, payload: dict, *, name: str, reuse: str | None = None) -> Path:
        base = sanitize_stem(name)
        with self._lock:
            candidate = sanitize_stem(reuse) if reuse else base
            if candidate.casefold() != base.casefold():
                candidate = base
            counter = 2
            while candidate.casefold() in self._used and candidate.casefold() != (reuse or "").casefold():
                candidate = f"{base}_{counter}"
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
