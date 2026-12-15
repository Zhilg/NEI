"""Canonical closed schema for the 29 document requisite entities.

The package template is the source of truth. Legacy writable schemas are not
loaded: they could silently reintroduce ``person``, ``other`` or arbitrary types.
"""

from __future__ import annotations

import json
import logging
from functools import lru_cache
from pathlib import Path

logger = logging.getLogger(__name__)

_PACKAGED_SCHEMA_PATH = Path(__file__).parent / "entity_schema.json"


def _fallback_schema() -> dict:
    # Used only if the packaged JSON is damaged. It intentionally contains no
    # catch-all type: an unknown value must be rejected, not relabelled.
    return {"version": "entity-v2", "allow_new_types": False, "entity_types": []}


def _read_schema_file(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict) or data.get("version") != "entity-v2":
        return {}
    if data.get("allow_new_types") is not False:
        return {}
    types = data.get("entity_types")
    if not isinstance(types, list) or len(types) != 29:
        return {}
    names = [str(item.get("name", "")) for item in types if isinstance(item, dict)]
    if len(names) != 29 or len(set(names)) != 29 or any(not name for name in names):
        return {}
    return data


@lru_cache(maxsize=1)
def load_entity_schema() -> dict:
    """Load the canonical entity-v2 schema shipped with the application."""
    return _read_schema_file(_PACKAGED_SCHEMA_PATH) or _fallback_schema()


def entity_type_names() -> frozenset[str]:
    return frozenset(
        str(item["name"])
        for item in load_entity_schema().get("entity_types", [])
        if isinstance(item, dict) and item.get("name")
    )


def build_entity_type_descriptions() -> str:
    lines: list[str] = []
    for item in load_entity_schema().get("entity_types", []):
        name = str(item.get("name", "")).strip()
        if not name:
            continue
        label = str(item.get("label", "")).strip()
        description = str(item.get("description", "")).strip()
        russian = f"{label} — {description}" if label else description
        lines.append(f"- {name}: {russian}" if russian else f"- {name}")
    return "\n".join(lines)


def update_entity_schema(new_types: list[dict]) -> None:
    """Compatibility shim: entity-v2 is closed and is never updated at runtime."""
    if new_types:
        logger.warning("Новые типы сущностей отклонены: схема entity-v2 закрыта")
