"""Client for local vLLM VL model."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import logging
import re
import time
from datetime import date
from pathlib import Path

import httpx

from idp.config import settings
from idp.entity_schema import entity_type_names
from idp.feedback_store import FeedbackStore
from idp.prompts import (
    annotation_system_prompt,
    entity_system_prompt,
    layout_system_prompt,
    markdown_system_prompt,
    title_system_prompt,
    visio_diagram_system_prompt,
)

logger = logging.getLogger(__name__)

def _encode_image(image_path: Path) -> str:
    return base64.b64encode(image_path.read_bytes()).decode("utf-8")


def _encode_image_safe(image_path: Path) -> str:
    """base64 PNG в гарантированно-безопасном для Qwen3VLProcessor формате.

    Деградационный путь: processor отклонил исходные картинки чанка — любую
    картинку кладём на белый квадратный канвас (сторона кратна 64), что
    проходит его проверки в независимости от того, какое именно ограничение
    (размер/aspect/чётность) сработало в этой версии vllm/transformers.
    """
    import io  # noqa: PLC0415

    from PIL import Image  # noqa: PLC0415

    from idp.renderer import ensure_vlm_safe_image  # noqa: PLC0415

    with Image.open(image_path) as im:
        safe = ensure_vlm_safe_image(im.convert("RGB"), force=True)
        buf = io.BytesIO()
        safe.save(buf, "PNG")
    return base64.b64encode(buf.getvalue()).decode("utf-8")


async def _post_reconstruct(http, payload: dict, make_safe_payload) -> "httpx.Response":
    """POST с одним деградационным retry на processor-400.

    Qwen3VLProcessor может отклонить размеры/форму картинок чанка (400 «Failed
    to apply ...Processor»).  Это не сетевая ошибка и не перегрузка — ретрай
    as-is бесполезен, поэтому повторяем один раз с безопасным форматом
    картинок, а не гоняем штатные попытки.
    """
    try:
        return await http.post(f"{http.selector.next()}/chat/completions", payload)
    except RuntimeError as exc:
        if "Failed to apply" not in str(exc):
            raise
        logger.warning(
            "VLM-OCR: processor отклонил чанк (%s ...) — повтор с безопасным форматом картинок",
            str(exc)[:160],
        )
        return await http.post(f"{http.selector.next()}/chat/completions", make_safe_payload())


def _chunked(images: list[Path], size: int) -> list[list[Path]]:
    return [images[i : i + size] for i in range(0, len(images), size)]


class FeedbackCache:
    def __init__(self) -> None:
        self._store = FeedbackStore()
        self._cache: dict[str, str] = {}

    def get_block(self, force_refresh: bool = False) -> str:
        if not settings.finetune_feedback_enabled:
            return ""
        limit = settings.finetune_max_feedback_examples
        if limit <= 0:
            return ""
        path = Path(settings.operator_corrections_path)
        try:
            stat = path.stat()
            token = f"{stat.st_mtime_ns}:{stat.st_size}"
        except OSError:
            token = "empty"
        if not force_refresh and self._cache.get(token):
            return self._cache[token]
        block = self._store.build_feedback_block(limit=limit)
        self._cache.clear()
        self._cache[token] = block
        return block


_feedback_cache = FeedbackCache()


_BBOX_SUFFIX_RE = re.compile(
    r"\s*(?:\|\s*(?:bbox:\s*[\d.\s]+?|img:\s*\d+)\s*)+(?=\]|$)",
    re.IGNORECASE,
)

_OCR_ARTIFACT_PATTERNS = [
    re.compile(r"\b8OO(\s*мм|\s*mm)\b", re.IGNORECASE),
    re.compile(r"\bO0(\s*мм|\s*mm)\b", re.IGNORECASE),
    re.compile(r"(?<=\d)\s*-\s*(?=\d)"),
    re.compile(r"\b0+([1-9]\d*)\b"),
    re.compile(r"\b([1-9]\d*)0{3,}\b"),
]


def strip_bbox_annotations(text: str) -> str:
    """Remove region annotations (bbox/img) that the VLM adds for image extraction.

    Keeps markdown clean for paragraphs, entities and the .md artifact while the
    annotated version is used to cut image regions out of page renders.
    """
    return _BBOX_SUFFIX_RE.sub("", text)


def with_feedback(system_prompt: str, force_refresh: bool = False) -> str:
    block = _feedback_cache.get_block(force_refresh=force_refresh)
    if not block:
        return system_prompt
    return f"{system_prompt}\n\n{block}"


def get_vl_endpoints() -> list[str]:
    """VL endpoints to talk to: explicit list, single endpoint, or empty."""
    if settings.vl_endpoints:
        raw = settings.vl_endpoints
        if isinstance(raw, str):
            # Из переменной окружения приходит строка "url1,url2" — без split
            # list(str) разрезал бы её на отдельные символы.
            return [endpoint.strip() for endpoint in raw.split(",") if endpoint.strip()]
        return list(raw)
    if settings.vl_endpoint:
        return [settings.vl_endpoint]
    return []


class RoundRobinEndpointSelector:
    """Round-robin over the configured VL endpoints (fallback: vl_endpoint)."""

    def __init__(self, endpoints: list[str] | None = None) -> None:
        self._endpoints = list(endpoints) if endpoints else get_vl_endpoints()
        self._index = 0

    def next(self) -> str:
        if not self._endpoints:
            return settings.vl_endpoint
        endpoint = self._endpoints[self._index % len(self._endpoints)]
        self._index += 1
        return endpoint


class _HttpClient:
    """POST helper with retries, backoff and endpoint rotation for VL calls."""

    _MAX_ATTEMPTS = 6
    _BACKOFF_SECONDS = (1.0, 2.0, 4.0, 8.0, 16.0, 32.0)

    def __init__(self, selector: RoundRobinEndpointSelector) -> None:
        self.selector = selector
        self._client: httpx.AsyncClient | None = None
        self._cache: dict[str, httpx.Response] = {}

    async def __aenter__(self) -> "_HttpClient":
        self._client = httpx.AsyncClient(
            timeout=settings.vl_timeout_seconds,
            limits=httpx.Limits(max_connections=64, max_keepalive_connections=32),
        )
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    def _is_dns_error(self, exc: Exception) -> bool:
        error_msg = str(exc).lower()
        return any(keyword in error_msg for keyword in (
            "name resolution",
            "nodename nor servname",
            "getaddrinfo",
            "eai_again",
            "temporary failure",
        ))

    @staticmethod
    def _is_context_length_error(response: httpx.Response) -> bool:
        body = response.text.lower()
        return any(keyword in body for keyword in (
            "context length",
            "maximum context",
            "context_window",
            "exceeds the maximum",
            "maximum sequence length",
            "too many tokens",
        ))

    async def post(self, url: str, payload: dict) -> httpx.Response:
        if self._client is None:
            raise RuntimeError("_HttpClient must be used as async context manager")
        cache_key = _cache_key(url, payload)
        if cache_key in self._cache:
            return self._cache[cache_key]
        last_error: Exception | None = None
        endpoints_tried_this_cycle: set[str] = set()
        num_endpoints = len(self.selector._endpoints)

        for attempt in range(self._MAX_ATTEMPTS):
            endpoint_host = url.split("/")[2] if "/" in url else url
            endpoints_tried_this_cycle.add(endpoint_host)

            try:
                response = await self._client.post(url, json=payload)
            except (httpx.NetworkError, httpx.TimeoutException) as exc:
                last_error = exc
                is_dns = self._is_dns_error(exc)
                if is_dns:
                    logger.error("VLM DNS resolution failed for %s: %s", url, exc)
                    if len(endpoints_tried_this_cycle) >= num_endpoints:
                        endpoints_tried_this_cycle.clear()
                        if attempt < self._MAX_ATTEMPTS - 1:
                            logger.warning("All %d endpoints failed DNS, waiting %.1fs before retry cycle", num_endpoints, self._BACKOFF_SECONDS[attempt])
                            await asyncio.sleep(self._BACKOFF_SECONDS[attempt])
                            continue
                    else:
                        if attempt < self._MAX_ATTEMPTS - 1:
                            url = f"{self.selector.next()}/chat/completions"
                            continue
                logger.warning(
                    "VLM network error (attempt %d/%d) [%s] %s: %s",
                    attempt + 1,
                    self._MAX_ATTEMPTS,
                    url.split("/")[2] if "/" in url else url,
                    type(exc).__name__,
                    exc,
                )
            else:
                if response.status_code == 200:
                    self._cache[cache_key] = response
                    return response
                message = f"VLM request failed: {response.status_code} {response.text[:500]}"
                last_error = RuntimeError(message)
                if response.status_code == 429 or 500 <= response.status_code < 600:
                    logger.warning("%s (attempt %d/%d)", message, attempt + 1, self._MAX_ATTEMPTS)
                elif self._is_context_length_error(response):
                    logger.error("Qwen context window overflow: %s", message)
                    raise RuntimeError(message)
                else:
                    raise RuntimeError(message)
            if attempt < self._MAX_ATTEMPTS - 1:
                url = f"{self.selector.next()}/chat/completions"
                await asyncio.sleep(self._BACKOFF_SECONDS[attempt])
        raise RuntimeError(f"VLM request failed after {self._MAX_ATTEMPTS} retries: {type(last_error).__name__}: {last_error}")


def _cache_key(url: str, payload: dict) -> str:
    h = hashlib.sha256()
    h.update(url.encode("utf-8"))
    h.update(json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8"))
    return h.hexdigest()


def _repair_json(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    lines = text.split("\n")
    repaired = []
    for line in lines:
        stripped = line.strip()
        if not stripped:
            repaired.append(line)
            continue
        if repaired:
            prev = repaired[-1].rstrip()
            if prev and not prev.endswith((',', '{', '[', ':', '}', ']')) and re.match(r'^\s*"(?:\w|[-_])+"\s*:', stripped):
                repaired[-1] = prev + ','
        repaired.append(line)
    return "\n".join(repaired)


def _truncate_to_balanced(text: str) -> str:
    start = text.find("{")
    if start == -1:
        return text
    depth = 0
    in_string = False
    escape = False
    best_end = len(text)
    for i in range(start, len(text)):
        ch = text[i]
        if escape:
            escape = False
            continue
        if ch == "\\" and in_string:
            escape = True
            continue
        if ch == '"':
            in_string = not in_string
            continue
        if not in_string:
            if ch in "{[":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    best_end = i + 1
                    break
            elif ch == "]":
                depth -= 1
    return text[:best_end]


_ENTITY_RE = re.compile(
    r'\{\s*"type"\s*:\s*"([^"]+)"\s*,\s*"value"\s*:\s*"((?:[^"\\]|\\.)*)"',
    re.DOTALL,
)


def _extract_entities_regex(text: str) -> list[dict]:
    entities = []
    for match in _ENTITY_RE.finditer(text):
        entities.append({"type": match.group(1), "value": match.group(2)})
    return entities


def _extract_entities_fallback(text: str) -> list[dict]:
    entities: list[dict] = []
    for match in re.finditer(r'"type"\s*:\s*"([^"]+)"', text):
        etype = match.group(1)
        after = text[match.end():match.end() + 300]
        value_match = re.search(r'"value"\s*:\s*"((?:[^"\\]|\\.)*)"', after)
        if not value_match:
            value_match = re.search(r'"value"\s*:\s*\'((?:[^\'\\]|\\.)*)\'', after)
        if not value_match:
            value_match = re.search(r'"value"\s*:\s*([^,\}\n\r]+)', after)
        if value_match:
            value = value_match.group(1).strip().strip('"').strip("'")
            if value:
                entities.append({"type": etype, "value": value})
    return entities


# Multiline requisites are explicitly allowed by ГОСТ Р 7.0.97. The main text
# has no practical character cap; other long fields remain bounded so a model
# cannot silently replace structured extraction with whole-document dumping.
_MULTILINE_VALUE_TYPES = {
    "reference_data", "approval_stamp", "resolution", "document_text",
    "control_mark", "attachment_mark", "coordination_stamp", "visa",
    "copy_certification", "executor", "execution_and_filing",
    "receipt_mark", "electronic_signature",
}
_LONG_VALUE_TYPES = _MULTILINE_VALUE_TYPES | {"addressee", "document_reference"}
_SHORT_VALUE_TYPES = {"seal", "signature", "state_coat_of_arms", "armed_forces_emblem"}


def _validate_entity(entity: dict) -> dict | None:
    etype = str(entity.get("type", "")).strip().lower()
    if etype not in entity_type_names():
        return None
    value = str(entity.get("value", "")).strip()
    if not value:
        return None
    if "\n" in value and etype not in _LONG_VALUE_TYPES:
        return None
    if etype == "document_text":
        max_len = 1_000_000
    elif etype in _LONG_VALUE_TYPES:
        max_len = 10_000
    else:
        max_len = 500
    if len(value) > max_len:
        return None
    entity = dict(entity)
    entity["type"] = etype
    entity["value"] = value
    return entity


_LOW_CONFIDENCE_COMMENTS = (
    (0.3, "Рукопись плохо читается, требуется проверка оператором"),
    (0.5, "Рукопись частично нечёткая, рекомендуется проверить"),
    (0.7, "Рукопись допускает неточности, рекомендуется уточнить"),
)
_DEFAULT_LOW_CONFIDENCE_COMMENT = "Низкая уверенность, требуется проверка оператором"


def _low_confidence_comment(confidence: float, handwritten: bool) -> str:
    if not handwritten:
        return _DEFAULT_LOW_CONFIDENCE_COMMENT
    for threshold, comment in _LOW_CONFIDENCE_COMMENTS:
        if confidence < threshold:
            return comment
    return _DEFAULT_LOW_CONFIDENCE_COMMENT


def _normalized_with_mapping(text: str) -> tuple[str, list[int]]:
    """Collapse whitespace like the quality gate and retain source offsets."""
    chars: list[str] = []
    offsets: list[int] = []
    pending_space: int | None = None
    line_start = 0
    for line in text.splitlines(keepends=True):
        content = line.rstrip("\r\n")
        heading = re.match(r"^\s*(?:#{1,6}\s+)?", content)
        content_start = heading.end() if heading else 0
        for index in range(content_start, len(content)):
            char = content[index]
            absolute = line_start + index
            if char.isspace():
                if chars:
                    pending_space = absolute
                continue
            if pending_space is not None and chars and chars[-1] != " ":
                chars.append(" ")
                offsets.append(pending_space)
            pending_space = None
            chars.append(char)
            offsets.append(absolute)
        if chars:
            pending_space = line_start + len(content)
        line_start += len(line)
    return "".join(chars), offsets


def _source_span(source_text: str, fragment: str) -> str | None:
    """Return the exact contiguous source span for a whitespace-normalized fragment."""
    if not source_text or not fragment.strip():
        return None
    normalized_source, offsets = _normalized_with_mapping(source_text)
    normalized_fragment, _ = _normalized_with_mapping(fragment)
    if not normalized_fragment:
        return None
    position = normalized_source.find(normalized_fragment)
    if position < 0:
        return None
    start = offsets[position]
    end = offsets[position + len(normalized_fragment) - 1] + 1
    return source_text[start:end]


def _document_text_source_span(source_text: str, value: str) -> str | None:
    """Ground a model body that omitted headings between its first/last paragraphs."""
    direct = _source_span(source_text, value)
    if direct is not None:
        return direct
    fragments = [
        line.strip() for line in value.splitlines()
        if len(_normalized_with_mapping(line)[0]) >= 20
    ]
    if len(fragments) < 2:
        grounded = [
            span for line in value.splitlines()
            if len(line.strip()) >= 3
            and (span := _source_span(source_text, line.strip())) is not None
        ]
        # Короткая схема может состоять из заголовка и меток, каждая из которых
        # встречается в отдельной таблице OCR. Выбираем самый содержательный
        # точный фрагмент, а не выдумываем непрерывную цитату из разных мест.
        return max(grounded, key=len) if grounded else None
    normalized_source, offsets = _normalized_with_mapping(source_text)
    normalized_fragments = [_normalized_with_mapping(line)[0] for line in fragments]
    first_match = next(
        ((position, fragment) for fragment in normalized_fragments
         if (position := normalized_source.find(fragment)) >= 0),
        None,
    )
    last_match = next(
        ((position, fragment) for fragment in reversed(normalized_fragments)
         if (position := normalized_source.rfind(fragment)) >= 0),
        None,
    )
    if first_match is None or last_match is None:
        return None
    first_pos, _ = first_match
    last_pos, last = last_match
    if last_pos <= first_pos:
        return None
    start = offsets[first_pos]
    end = offsets[last_pos + len(last) - 1] + 1
    return source_text[start:end]


def _ground_entity_in_source(entity: dict, source_text: str) -> dict:
    """Replace model evidence by exact source text; never accept stitched citations."""
    if not source_text:
        return entity
    grounded = dict(entity)
    evidence = str(grounded.get("evidence", "")).strip()
    # Some small models emit a literal "\\n" inside an already decoded JSON
    # string. Use real newlines only for source matching; the saved value is
    # always the exact source span, not a blind unescape of arbitrary text.
    evidence_candidate = evidence.replace("\\n", "\n").replace("\\r", "\r")
    evidence_span = _source_span(source_text, evidence_candidate)
    if evidence_span is not None:
        grounded["evidence"] = evidence_span
        if grounded.get("type") == "document_reference":
            value = str(grounded.get("value", "")).strip()
            normalized_value = _normalize_title_match(value)
            normalized_evidence = _normalize_title_match(evidence_span)
            value_numbers = re.findall(r"\d+(?:[.-]\d+)*", value)
            evidence_numbers = re.findall(r"\d+(?:[.-]\d+)*", evidence_span)
            value_id = re.search(r"№\s*([A-Za-zА-Яа-яЁё0-9./-]+)", value)
            evidence_id = re.search(r"№\s*([A-Za-zА-Яа-яЁё0-9./-]+)", evidence_span)
            same_identifier = bool(
                value_id and evidence_id and value_id.group(1) == evidence_id.group(1)
            )
            if (
                normalized_value not in normalized_evidence
                and ((value_numbers and value_numbers == evidence_numbers) or same_identifier)
            ):
                # Падеж и грамматическая форма ссылки могут отличаться. Если
                # вид документа, даты и номера совпадают, сохраняем только
                # точную формулировку источника, не выдумывая нормализацию.
                grounded["value"] = evidence_span
        return grounded
    value = str(grounded.get("value", "")).strip()
    value_candidate = value.replace("\\n", "\n").replace("\\r", "\r")
    value_span = _source_span(source_text, value_candidate)
    if value_span is not None:
        # Сохраняем точный источник, включая реальные переводы строк вместо
        # literal "\\n". Иначе value не совпадёт с собственным evidence.
        if "\\n" in value or "\\r" in value or grounded.get("type") == "document_text":
            grounded["value"] = value_span
        grounded["evidence"] = value_span
        return grounded
    if grounded.get("type") == "document_text":
        body_span = _document_text_source_span(source_text, value_candidate)
        if body_span is not None:
            # The model identified the body boundaries; the source supplies the
            # omitted headings/table rows and the exact contiguous citation.
            grounded["value"] = body_span
            grounded["evidence"] = body_span
    return grounded


def ensure_document_text_entity(
    entities: list[dict],
    *,
    source_text: str,
    clean_text: str,
    page: int = 1,
) -> list[dict]:
    """Восстановить обязательный document_text точными границами источника."""
    if any(entity.get("type") == "document_text" for entity in entities):
        return entities
    body_span = _document_text_source_span(source_text, clean_text)
    confidence = 0.8
    if body_span is None and source_text.strip() and len(re.findall(r"[A-Za-zА-Яа-яЁё]{2,}", clean_text)) >= 8:
        # Длинный OCR может настолько изменить переносы и таблицы после очистки,
        # что даже граничные строки не совпадают. Не выдумываем содержание:
        # сохраняем весь уже полученный исходный OCR как точное evidence.
        # Это касается только entity-ветки; TXT остаётся очищенным отдельно.
        body_span = source_text.strip()
        confidence = 0.5
    if body_span is None:
        return entities
    entities.append({
        "type": "document_text",
        "value": body_span,
        "normalized_value": None,
        "page": max(1, page),
        "paragraph": 0,
        "evidence": body_span,
        "confidence": confidence,
        "handwritten": "[HANDWRITTEN:" in body_span,
    })
    return entities


def ensure_document_title_entity(
    entities: list[dict],
    *,
    title: str,
    evidence: str,
    source_text: str,
    page: int = 1,
) -> list[dict]:
    """Сохранить независимо подтверждённый печатный заголовок в списке сущностей."""
    if not title.strip():
        return entities
    source_span = _source_span(source_text, evidence) or _source_span(source_text, title)
    if source_span is None:
        return entities
    wanted = _normalize_title_match(title)
    if any(
        entity.get("type") == "document_title"
        and _normalize_title_match(str(entity.get("value") or "")) == wanted
        for entity in entities
    ):
        return entities
    # Независимый title-запрос точнее общего entity-запроса: убрать ошибочно
    # выбранное название журнала/шапку, а не оставлять два конфликтующих title.
    entities[:] = [entity for entity in entities if entity.get("type") != "document_title"]
    entities.append({
        "type": "document_title",
        "value": title.strip(),
        "normalized_value": None,
        "page": max(1, page),
        "paragraph": 0,
        "evidence": source_span,
        "confidence": 0.98,
        "handwritten": "[HANDWRITTEN:" in source_span,
    })
    return entities


def _process_entity(entity: dict, source_text: str, page: int, test_mode: bool = False) -> dict | None:
    """Normalize one raw VLM entity; ``page`` is the 1-based page the source chunk starts at."""
    validated = _validate_entity(entity)
    if validated is None:
        return None
    grounded = _ground_entity_in_source(validated, source_text)
    adjusted = _adjust_confidence(grounded, source_text)
    confidence = float(adjusted.get("confidence", 0.0))
    handwritten = adjusted.get("handwritten")
    if handwritten is None:
        evidence_str = str(adjusted.get("evidence", ""))
        value_str = str(adjusted.get("value", ""))
        handwritten = "[HANDWRITTEN:" in evidence_str or "[HANDWRITTEN:" in value_str
    try:
        entity_page = int(adjusted.get("page") or 0) or max(1, page)
    except (TypeError, ValueError):
        entity_page = max(1, page)
    try:
        entity_paragraph = max(0, int(adjusted.get("paragraph") or 0))
    except (TypeError, ValueError):
        entity_paragraph = 0
    result = {
        "type": str(adjusted.get("type", "")),
        "value": str(adjusted.get("value", "")),
        "normalized_value": adjusted.get("normalized_value"),
        "page": entity_page,
        "paragraph": entity_paragraph,
        "evidence": str(adjusted.get("evidence", "")),
        "confidence": confidence,
        "handwritten": bool(handwritten),
    }
    if test_mode and confidence < 0.5:
        result["comment"] = _low_confidence_comment(confidence, bool(handwritten))
    return result


_HANDWRITTEN_DEFAULT_LOW = 0.35
_HANDWRITTEN_DEFAULT_HIGH = 0.70
_HANDWRITTEN_MAX_EVIDENCE_LEN = 60
_CONFUSABLE_CHARS = frozenset("0OoДЗ8BВ5Sбь9гqяРрPpCсТтАаЕеКкМмНнУуХх")
_TOKEN_RE = re.compile(r"\w+", re.UNICODE)
_HANDWRITTEN_MARKER_RE = re.compile(r"\[HANDWRITTEN:\s*([^\]]*)\]", re.IGNORECASE)


def _strip_handwritten_marker(snippet: str) -> str:
    return _HANDWRITTEN_MARKER_RE.sub(r"\1", snippet)


def _ambiguity_factor(snippet: str) -> float:
    ambiguous = 0
    for token in _TOKEN_RE.findall(_strip_handwritten_marker(snippet)):
        has_digit = any(ch.isdigit() for ch in token)
        has_alpha = any(ch.isalpha() for ch in token)
        if has_digit and has_alpha:
            ambiguous += 1
            continue
        if has_alpha and len(token) >= 3:
            confusables = sum(1 for ch in token if ch in _CONFUSABLE_CHARS)
            if confusables / len(token) >= 0.6:
                ambiguous += 1
    return max(0.8, 1.0 - 0.08 * ambiguous)


def _handwriting_penalty(value: str, evidence: str, source_text: str) -> float:
    penalty = 1.0
    snippet = _strip_handwritten_marker(evidence.strip() or value.strip())
    if snippet:
        length = len(snippet)
        if length <= 4:
            penalty *= 0.75
        elif length <= 10:
            penalty *= 0.85
        elif length > _HANDWRITTEN_MAX_EVIDENCE_LEN:
            penalty *= 0.9
        penalty *= _ambiguity_factor(snippet)
    if source_text:
        marker_count = source_text.count("[HANDWRITTEN:")
        if marker_count >= 2:
            penalty *= 1.0 - min(0.15, 0.03 * (marker_count - 1))
    return penalty


def _adjust_confidence(entity: dict, source_text: str = "") -> dict:
    entity = dict(entity)
    raw_confidence = entity.get("confidence")
    confidence = float(raw_confidence) if raw_confidence is not None else 0.5
    value = str(entity.get("value", "")).strip()
    evidence = str(entity.get("evidence", "")).strip()
    handwritten = bool(entity.get("handwritten", False))
    if not handwritten and "[HANDWRITTEN:" in f"{value} {evidence}":
        handwritten = True

    if handwritten:
        uncalibrated = raw_confidence is None or confidence >= 1.0
        if uncalibrated:
            penalty = _handwriting_penalty(value, evidence, source_text)
            confidence = (
                _HANDWRITTEN_DEFAULT_HIGH
                - (_HANDWRITTEN_DEFAULT_HIGH - _HANDWRITTEN_DEFAULT_LOW) * (1.0 - penalty)
            )
        confidence *= 0.85

    if source_text and evidence and len(evidence) >= 3:
        normalized_source = " ".join(source_text.lower().split())
        normalized_evidence = " ".join(evidence.lower().split())
        if normalized_evidence not in normalized_source:
            confidence *= 0.7

    if not value:
        confidence = 0.0

    entity["confidence"] = max(0.0, min(1.0, round(confidence, 4)))
    return entity


_PAGE_MARKER_RE = re.compile(r"<!--\s*page\s+(\d+)\s*-->")
_HEADING_RE = re.compile(r"^(#{1,6})\s+(.+)$")


def _detect_heading(text: str) -> tuple[str, int] | None:
    match = _HEADING_RE.match(text.strip())
    if match:
        level = len(match.group(1))
        return match.group(2).strip(), level
    return None


def extract_paragraphs(markdown: str) -> list[dict]:
    result: list[dict] = []
    page = 1
    para_num = 0
    current_lines: list[str] = []
    current_section: str | None = None
    current_section_level: int = 0

    def _flush() -> None:
        nonlocal para_num
        if current_lines:
            para_num += 1
            text = "\n".join(current_lines).strip()
            item: dict = {
                "page": page,
                "paragraph": para_num,
                "text": text,
            }
            if current_section:
                item["section"] = current_section
                item["section_level"] = current_section_level
            result.append(item)
            current_lines.clear()

    for line in markdown.splitlines():
        stripped = line.strip()
        match = _PAGE_MARKER_RE.match(stripped)
        if match is not None:
            _flush()
            page = int(match.group(1))
            para_num = 0
            continue
        heading = _detect_heading(stripped)
        if heading:
            _flush()
            current_section, current_section_level = heading
            current_lines.append(stripped)
            continue
        if stripped:
            current_lines.append(stripped)
        else:
            _flush()

    _flush()
    return result


def _chunk_text(text: str, max_chars: int) -> list[tuple[str, int]]:
    """Split text into chunks; each chunk is paired with its start offset in ``text``."""
    if len(text) <= max_chars:
        return [(text, 0)]
    paragraphs = text.split("\n\n")
    chunks: list[tuple[str, int]] = []
    current: list[str] = []
    current_len = 0
    current_start = 0
    cursor = 0

    def offset_of(paragraph: str) -> int:
        """Offset of the next occurrence of ``paragraph`` at or after the cursor."""
        nonlocal cursor
        position = text.find(paragraph, cursor)
        if position < 0:
            position = cursor
        cursor = position + len(paragraph)
        return position

    for para in paragraphs:
        para_offset = offset_of(para)
        para_len = len(para)
        if para_len > max_chars:
            if current:
                chunks.append(("\n\n".join(current), current_start))
                current = []
                current_len = 0
            words = para.split()
            sub_chunk: list[str] = []
            sub_len = 0
            for word in words:
                if sub_len + len(word) + 1 > max_chars and sub_chunk:
                    chunks.append((" ".join(sub_chunk), para_offset))
                    sub_chunk = []
                    sub_len = 0
                sub_chunk.append(word)
                sub_len += len(word) + 1
            if sub_chunk:
                chunks.append((" ".join(sub_chunk), para_offset))
            continue
        if current_len + para_len + 2 > max_chars and current:
            chunks.append(("\n\n".join(current), current_start))
            current = []
            current_len = 0
        if not current:
            current_start = para_offset
        current.append(para)
        current_len += para_len + 2
    if current:
        chunks.append(("\n\n".join(current), current_start))
    return chunks


def _page_markers(text: str) -> list[tuple[int, int]]:
    """(offset, page number) of every ``<!-- page N -->`` marker in document order."""
    markers: list[tuple[int, int]] = []
    position = 0
    while True:
        match = _PAGE_MARKER_RE.search(text, position)
        if match is None:
            break
        markers.append((match.start(), int(match.group(1))))
        position = match.end()
    return markers


def _page_at_offset(markers: list[tuple[int, int]], offset: int) -> int:
    """1-based page a chunk starting at ``offset`` belongs to (default 1)."""
    page = 1
    for marker_offset, marker_page in markers:
        if marker_offset <= offset:
            page = marker_page
        else:
            break
    return max(1, page)


def _deduplicate_entities(entities: list[dict]) -> list[dict]:
    seen: set[tuple] = set()
    result: list[dict] = []
    for entity in entities:
        key = (
            str(entity.get("type", "")),
            str(entity.get("value", "")).strip().lower(),
        )
        if key in seen:
            continue
        seen.add(key)
        result.append(entity)
    return result


def _strip_code_fences(content: str) -> str:
    cleaned = content.strip()
    if cleaned.startswith("```"):
        lines = cleaned.splitlines()
        if len(lines) > 1:
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        cleaned = "\n".join(lines).strip()
    return cleaned


def _strip_thinking_blocks(content: str) -> str:
    patterns = [
        re.compile(r'<thinking>\s*.*?\s*</thinking>\s*', re.DOTALL | re.IGNORECASE),
        re.compile(r'\[THINKING\][^\[]*\[/THINKING\]', re.DOTALL | re.IGNORECASE),
        re.compile(r'<thought>\s*.*?\s*</thought>\s*', re.DOTALL | re.IGNORECASE),
        re.compile(r'<reasoning>\s*.*?\s*</reasoning>\s*', re.DOTALL | re.IGNORECASE),
        re.compile(r'<arg_value>[^\n]*</arg_value>', re.DOTALL | re.IGNORECASE),
    ]
    result = content
    for pattern in patterns:
        result = pattern.sub('', result)
    result = re.sub(r'</thinking>\s*$', '', result, flags=re.DOTALL | re.IGNORECASE).strip()
    result = re.sub(r'\[/THINKING\]\s*$', '', result, flags=re.DOTALL | re.IGNORECASE).strip()
    return result.strip()


def clean_ocr_artifacts(text: str) -> str:
    cleaned = text
    for pattern in _OCR_ARTIFACT_PATTERNS:
        cleaned = pattern.sub(lambda m: _fix_ocr_match(m), cleaned)
    return cleaned


def _fix_ocr_match(m: re.Match) -> str:
    full = m.group(0)
    if full.startswith("8OO"):
        return "800" + full[3:]
    if full.startswith("O0"):
        return "00" + full[2:]
    return full.replace("-", " ")


def _parse_vlm_json_response(content: str, context: str) -> dict:
    cleaned = _strip_code_fences(content)
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        pass
    repaired = _repair_json(cleaned)
    try:
        return json.loads(repaired)
    except json.JSONDecodeError:
        pass
    truncated = _truncate_to_balanced(repaired)
    try:
        return json.loads(truncated)
    except json.JSONDecodeError:
        pass
    entities = _extract_entities_regex(cleaned)
    if entities:
        return {"entities": entities}
    fallback = _extract_entities_fallback(cleaned)
    if fallback:
        return {"entities": fallback}
    _write_trash(context, content)
    logger.warning("VLM %s JSON parse error", context)
    logger.debug("  Raw response: %s", content[:300])
    return {}


def _entity_items(parsed: object) -> list:
    """Accept both the requested object and a bare entity array from a small VLM."""
    if isinstance(parsed, list):
        return parsed
    if isinstance(parsed, dict):
        return parsed.get("entities", parsed.get("result", []))
    return []


def _write_trash(context: str, content: str) -> None:
    trash_path = settings.trash_path
    if not trash_path:
        return
    try:
        path = Path(trash_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps({
                "timestamp": time.time(),
                "context": context,
                "raw": content,
            }, ensure_ascii=False) + "\n")
    except Exception as exc:
        logger.warning("Failed to write trash for %s: %s", context, exc)


def normalize_entities(entities: list[dict], document_type: str = "other") -> list[dict]:
    """Normalize values without inventing types outside the closed schema."""
    del document_type  # retained for API compatibility
    normalized: list[dict] = []
    for original in entities:
        if not isinstance(original, dict):
            continue
        entity = dict(original)
        value = str(entity.get("value", "")).strip()
        if not value:
            continue
        etype = str(entity.get("type", "")).lower()
        if etype not in entity_type_names():
            continue
        norm_value = entity.get("normalized_value")
        if etype == "document_date":
            match = re.search(r"\b(\d{2})\.(\d{2})\.(\d{4})\b", value)
            if match:
                day, month, year = map(int, match.groups())
                try:
                    norm_value = date(year, month, day).isoformat()
                except ValueError:
                    # Несуществующую дату в value отдельно отловит quality.
                    norm_value = None
            elif norm_value:
                try:
                    norm_value = date.fromisoformat(str(norm_value)).isoformat()
                except ValueError:
                    # normalized_value — производное необязательное поле. Не
                    # выбрасываем подтверждённую источником дату из-за ошибки
                    # модели в нормализации; исходные value/evidence сохраняем.
                    norm_value = None
        if norm_value:
            entity["normalized_value"] = norm_value
        else:
            entity["normalized_value"] = None
        normalized.append(entity)
    return normalized


def _normalize_title_match(text: str) -> str:
    lines = [re.sub(r"^\s*#{1,6}\s+", "", line).strip() for line in text.splitlines()]
    return " ".join(" ".join(lines).split())


class VlmClient:
    def _http(self, endpoints: list[str] | None = None) -> _HttpClient:
        # Endpoints are resolved per call so runtime config changes (tests, UI) apply.
        selector = RoundRobinEndpointSelector(endpoints if endpoints is not None else get_vl_endpoints())
        return _HttpClient(selector)

    def _semaphore(self) -> asyncio.Semaphore:
        return asyncio.Semaphore(settings.vl_concurrency)

    def _chunked(self, images: list[Path]) -> list[list[Path]]:
        return _chunked(images, settings.vl_max_images)

    def _test_max_tokens(self) -> int:
        return 256 if settings.test_mode else settings.vl_max_tokens

    def _model(self, override: str | None = None) -> str:
        return override or settings.vl_model

    def _prompt_kwargs(self) -> dict:
        return {"test": settings.test_mode}

    @staticmethod
    def _collect_entities(
        raw_entities: object,
        source_text: str,
        page: int,
    ) -> list[dict]:
        result: list[dict] = []
        if not isinstance(raw_entities, list):
            return result
        for entity in raw_entities:
            if not isinstance(entity, dict):
                continue
            candidates = [entity]
            probe = _process_entity(entity, source_text, page, test_mode=settings.test_mode)
            if (
                probe is not None
                and source_text
                and probe.get("type") not in {"state_coat_of_arms", "armed_forces_emblem", "seal", "signature"}
                and _source_span(source_text, str(probe.get("evidence", ""))) is None
            ):
                # A small model sometimes joins distant reference lines with
                # newlines and presents the stitch as one citation. Split only
                # when every value line is independently present in the source.
                lines = [line.strip() for line in str(probe.get("value", "")).splitlines() if line.strip()]
                split_candidates: list[dict] = []
                if probe.get("type") in _MULTILINE_VALUE_TYPES - {"document_text"} and len(lines) > 1:
                    for line in lines:
                        span = _source_span(source_text, line)
                        if span is None:
                            split_candidates = []
                            break
                        item = dict(entity)
                        item.update({"value": span, "evidence": span, "normalized_value": None})
                        split_candidates.append(item)
                if not split_candidates:
                    logger.warning("Отклонена сущность %s без точного evidence в источнике", probe.get("type"))
                    continue
                candidates = split_candidates
            for candidate in candidates:
                processed = _process_entity(candidate, source_text, page, test_mode=settings.test_mode)
                if processed is None:
                    continue
                confidence = float(processed.get("confidence", 0.0))
                if not settings.test_mode and confidence < settings.min_entity_confidence:
                    continue
                result.append(processed)
        return result

    async def extract_document_title(
        self,
        text: str | None = None,
        images: list[Path] | None = None,
        endpoint: str | None = None,
        model: str | None = None,
    ) -> dict | None:
        """Return an evidence-backed exact title, or ``None`` when unverified.

        A plausible-looking answer is not enough: both the title and its evidence
        must be contiguous fragments of the source after whitespace/Markdown-heading
        normalization. This prevents the model from turning a topic summary into
        a filename.
        """
        if not text and not images:
            return None
        source = (text or "")[: settings.vl_max_context_chars]
        user_content: list[dict] = [{
            "type": "text",
            "text": f"Source text:\n{source}\n\nExtract the exact printed title.",
        }]
        for image in (images or [])[:2]:
            user_content.append({
                "type": "image_url",
                "image_url": {"url": f"data:image/png;base64,{_encode_image(image)}"},
            })
        payload = {
            "model": self._model(model),
            "messages": [
                {"role": "system", "content": title_system_prompt(**self._prompt_kwargs())},
                {"role": "user", "content": user_content},
            ],
            "temperature": 0.0,
            "max_tokens": 512,
        }
        async with self._http([endpoint] if endpoint else None) as http:
            async with self._semaphore():
                response = await http.post(f"{http.selector.next()}/chat/completions", payload)
        if response.status_code != 200:
            raise RuntimeError(f"vLLM {response.status_code}: {response.text[:1000]}")
        content = response.json()["choices"][0]["message"]["content"]
        parsed = _parse_vlm_json_response(_strip_thinking_blocks(content), "document title")
        title = str(parsed.get("title", "")).strip()
        evidence = str(parsed.get("evidence", "")).strip()
        if not title or not evidence or len(title) > 500:
            return None
        normalized_title = _normalize_title_match(title)
        if source:
            # Ground the citation in the source just like entity evidence. This
            # repairs whitespace/newline errors but rejects an invented title.
            evidence_span = _source_span(source, evidence)
            if evidence_span is None:
                evidence_span = _source_span(source, title)
            if evidence_span is None:
                return None
            evidence = evidence_span
        normalized_evidence = _normalize_title_match(evidence)
        normalized_source = _normalize_title_match(source)
        if not normalized_title or normalized_title not in normalized_evidence:
            return None
        if source and normalized_evidence not in normalized_source:
            return None
        return {"title": title, "evidence": evidence, "method": "vlm"}

    async def generate_document_annotation(
        self,
        images: list[Path] | None = None,
        text: str | None = None,
        endpoint: str | None = None,
        model: str | None = None,
    ) -> str:
        if not images and not text:
            return ""
        model = self._model(model)

        if text is not None and len(text) > settings.vl_max_context_chars:
            logger.warning(
                "Annotation text truncated: %d chars -> %d chars (Qwen context window)",
                len(text), settings.vl_max_context_chars,
            )
            head = text[: settings.vl_max_context_chars // 2]
            tail = text[-(settings.vl_max_context_chars // 2):]
            text = head + "\n...\n[текст обрезан для контекста]\n...\n" + tail

        async with self._http([endpoint] if endpoint else None) as http:
            async with self._semaphore():
                if text:
                    user_content = [
                        {"type": "text", "text": f"Document text:\n{text}\n\nGenerate a brief annotation (1-2 sentences)."},
                    ]
                else:
                    user_content = [
                        {"type": "text", "text": "Generate a brief annotation (1-2 sentences) for this document page."},
                    ]
                    for img in (images or [])[:2]:
                        user_content.append({
                            "type": "image_url",
                            "image_url": {"url": f"data:image/png;base64,{_encode_image(img)}"},
                        })
                payload = {
                    "model": model,
                    "messages": [
                        {"role": "system", "content": annotation_system_prompt()},
                        {"role": "user", "content": user_content},
                    ],
                    "temperature": 0.1,
                    "max_tokens": 200,
                }
                response = await http.post(f"{http.selector.next()}/chat/completions", payload)
                if response.status_code != 200:
                    raise RuntimeError(f"vLLM {response.status_code}: {response.text[:1000]}")
                data = response.json()
                content = data["choices"][0]["message"]["content"]
                return _strip_code_fences(_strip_thinking_blocks(content)).strip()

    async def reconstruct_markdown(self, images: list[Path]) -> str:
        if not images:
            return ""
        sys_prompt = with_feedback(markdown_system_prompt(**self._prompt_kwargs()))
        chunks = self._chunked(images)
        max_tokens = self._test_max_tokens()
        sem = self._semaphore()

        async def _process_chunk(chunk: list[Path], http: _HttpClient, token_budget: int) -> str:
            async with sem:
                def _make_payload(safe_images: bool = False) -> dict:
                    user_content = [
                        {"type": "text", "text": "Reconstruct as Markdown."},
                    ]
                    encode = _encode_image_safe if safe_images else _encode_image
                    for img in chunk:
                        user_content.append({
                            "type": "image_url",
                            "image_url": {"url": f"data:image/png;base64,{encode(img)}"},
                        })
                    return {
                        "model": settings.vl_model,
                        "messages": [
                            {"role": "system", "content": sys_prompt},
                            {"role": "user", "content": user_content},
                        ],
                        "temperature": 0.0,
                        "max_tokens": token_budget,
                    }

                response = await _post_reconstruct(
                    http, _make_payload(), lambda: _make_payload(safe_images=True)
                )
                if response.status_code != 200:
                    raise RuntimeError(f"vLLM {response.status_code}: {response.text[:1000]}")
                data = response.json()
                choice = data["choices"][0]
                content = choice["message"]["content"]
                text = _strip_code_fences(_strip_thinking_blocks(content))

            if choice.get("finish_reason") != "length":
                return text
            # Обрезано по лимиту токенов — молча сохранять обрыв нельзя:
            # 1) чанк из нескольких страниц разбиваем на одиночные (меньше
            #    объём на изображение);  2) одиночную страницу переспрашиваем
            #    с двойным бюджетом;  3) если и это обрезалось — предупреждаем,
            #    но текст сохраняем (лучше обрыв, чем потеря файла).
            if len(chunk) > 1:
                logger.warning(
                    "VLM-OCR: чанк из %d стр. обрезан по токенам — разбиваю на одиночные",
                    len(chunk),
                )
                singles = await asyncio.gather(*[_process_chunk([img], http, max_tokens) for img in chunk])
                return "\n\n".join(singles)
            if token_budget < 16384:
                logger.warning(
                    "VLM-OCR: страница обрезана по токенам (%d) — повтор с бюджетом %d",
                    token_budget, min(token_budget * 2, 16384),
                )
                return await _process_chunk(chunk, http, min(token_budget * 2, 16384))
            logger.warning("VLM-OCR: страница обрезана даже с бюджетом %d токенов", token_budget)
            return text

        async with self._http() as http:
            tasks = [_process_chunk(chunk, http, max_tokens) for chunk in chunks]
            parts = await asyncio.gather(*tasks)

        # Без маркеров: в txt должен лежать только чистый текст документа
        # (требование к корпусу — никаких служебных вставок).
        return "\n\n".join(parts)

    async def reconstruct_layout(self, images: list[Path]) -> dict:
        if not images:
            return {"blocks": []}
        sys_prompt = layout_system_prompt()
        sem = self._semaphore()
        max_tokens = self._test_max_tokens()

        async def _process_chunk(chunk: list[Path], http: _HttpClient) -> dict:
            async with sem:
                user_content = [
                    {"type": "text", "text": "Reconstruct the document layout as JSON."},
                ]
                for img in chunk:
                    user_content.append({
                        "type": "image_url",
                        "image_url": {"url": f"data:image/png;base64,{_encode_image(img)}"},
                    })
                payload = {
                    "model": settings.vl_model,
                    "messages": [
                        {"role": "system", "content": sys_prompt},
                        {"role": "user", "content": user_content},
                    ],
                    "temperature": 0.1,
                    "max_tokens": max_tokens,
                }
                response = await http.post(f"{http.selector.next()}/chat/completions", payload)
                if response.status_code != 200:
                    raise RuntimeError(f"vLLM {response.status_code}: {response.text[:1000]}")
                data = response.json()
                content = data["choices"][0]["message"]["content"]
                content = _strip_code_fences(_strip_thinking_blocks(content))
                try:
                    parsed = _parse_vlm_json_response(content, "layout")
                    if isinstance(parsed, dict) and isinstance(parsed.get("blocks"), list):
                        return parsed
                except Exception:
                    pass
                return {"blocks": []}

        async with self._http() as http:
            tasks = [_process_chunk(chunk, http) for chunk in self._chunked(images)]
            parts = await asyncio.gather(*tasks)
        blocks: list[dict] = []
        for part in parts:
            blocks.extend(part.get("blocks", []))
        return {"blocks": blocks}

    async def reconstruct_visio_diagram(self, images: list[Path]) -> dict:
        """Analyze Visio diagram images and return structured shape data."""
        if not images:
            return {"page": {"width": 1000, "height": 1000}, "shapes": []}
        sys_prompt = visio_diagram_system_prompt(test=settings.test_mode)
        sem = self._semaphore()
        max_tokens = self._test_max_tokens()

        async def _process_chunk(chunk: list[Path], http: _HttpClient) -> dict:
            async with sem:
                user_content = [
                    {"type": "text", "text": "Analyze this Visio diagram and extract all shapes and connectors as JSON."},
                ]
                for img in chunk:
                    user_content.append({
                        "type": "image_url",
                        "image_url": {"url": f"data:image/png;base64,{_encode_image(img)}"},
                    })
                payload = {
                    "model": settings.vl_model,
                    "messages": [
                        {"role": "system", "content": sys_prompt},
                        {"role": "user", "content": user_content},
                    ],
                    "temperature": 0.1,
                    "max_tokens": max_tokens,
                }
                response = await http.post(f"{http.selector.next()}/chat/completions", payload)
                if response.status_code != 200:
                    raise RuntimeError(f"vLLM {response.status_code}: {response.text[:1000]}")
                data = response.json()
                content = data["choices"][0]["message"]["content"]
                content = _strip_code_fences(_strip_thinking_blocks(content))
                try:
                    parsed = _parse_vlm_json_response(content, "visio_diagram")
                    if isinstance(parsed, dict) and "shapes" in parsed:
                        return parsed
                except Exception:
                    pass
                return {"page": {"width": 1000, "height": 1000}, "shapes": []}

        async with self._http() as http:
            tasks = [_process_chunk(chunk, http) for chunk in self._chunked(images)]
            parts = await asyncio.gather(*tasks)
        all_shapes: list[dict] = []
        page_width = 1000
        page_height = 1000
        for part in parts:
            if "page" in part:
                page_width = part["page"].get("width", page_width)
                page_height = part["page"].get("height", page_height)
            all_shapes.extend(part.get("shapes", []))
        return {"page": {"width": page_width, "height": page_height}, "shapes": all_shapes}

    async def extract_entities_from_text(
        self,
        text: str,
        endpoint: str | None = None,
        model: str | None = None,
        document_type: str = "other",
    ) -> list[dict]:
        model = self._model(model)
        sys_prompt = with_feedback(entity_system_prompt(document_type=document_type, visual=False, **self._prompt_kwargs()))
        max_tokens = self._test_max_tokens()
        max_chars = settings.vl_max_context_chars
        chunks = _chunk_text(text, max_chars)
        markers = _page_markers(text)
        sem = self._semaphore()

        async def _process_chunk(index: int, chunk: str, page: int, http: _HttpClient) -> list[dict]:
            async with sem:
                if len(chunk) > settings.vl_max_context_chars:
                    logger.warning(
                        "Chunk still too large: %d chars -> %d chars (forcing truncate)",
                        len(chunk), settings.vl_max_context_chars,
                    )
                    chunk = chunk[: settings.vl_max_context_chars]
                prompt = f"Text:\n{chunk}\n\nExtract entities and return JSON only."
                payload = {
                    "model": model,
                    "messages": [
                        {"role": "system", "content": sys_prompt},
                        {"role": "user", "content": prompt},
                    ],
                    "temperature": 0.0,
                    "max_tokens": max_tokens,
                }
                url = f"{http.selector.next()}/chat/completions"
                response = await http.post(url, payload)
                if response.status_code != 200:
                    raise RuntimeError(f"vLLM {response.status_code}: {response.text[:1000]}")
                data = response.json()
                content = data["choices"][0]["message"]["content"]
                content = _strip_thinking_blocks(content)
                parsed = _parse_vlm_json_response(content, f"entities chunk {index + 1}")
                if not parsed:
                    return []
                return self._collect_entities(_entity_items(parsed), chunk, page)

        async with self._http([endpoint] if endpoint else None) as http:
            tasks = [
                _process_chunk(i, chunk, _page_at_offset(markers, offset), http)
                for i, (chunk, offset) in enumerate(chunks)
            ]
            chunk_results = await asyncio.gather(*tasks)

        all_entities: list[dict] = []
        for entities in chunk_results:
            all_entities.extend(entities)
        final = _deduplicate_entities(all_entities)
        return normalize_entities(final, document_type=document_type)

    async def extract_entities_from_images(self, images: list[Path], document_type: str = "other") -> list[dict]:
        if not images:
            return []
        test_kwargs = self._prompt_kwargs()
        if document_type != "other" and not settings.test_mode:
            test_kwargs = {"test": False}
        sys_prompt = with_feedback(entity_system_prompt(document_type=document_type, visual=True, **test_kwargs))
        max_tokens = self._test_max_tokens()
        chunks = self._chunked(images)
        sem = self._semaphore()

        async def _process_chunk(index: int, chunk: list[Path], page: int, http: _HttpClient) -> list[dict]:
            async with sem:
                user_content = [
                    {"type": "text", "text": "Extract all entities from this document page image."},
                ]
                for img in chunk:
                    user_content.append({
                        "type": "image_url",
                        "image_url": {"url": f"data:image/png;base64,{_encode_image(img)}"},
                    })
                payload = {
                    "model": settings.vl_model,
                    "messages": [
                        {"role": "system", "content": sys_prompt},
                        {"role": "user", "content": user_content},
                    ],
                    "temperature": 0.0,
                    "max_tokens": max_tokens,
                }
                response = await http.post(f"{http.selector.next()}/chat/completions", payload)
                if response.status_code != 200:
                    raise RuntimeError(f"vLLM {response.status_code}: {response.text[:1000]}")
                data = response.json()
                content = data["choices"][0]["message"]["content"]
                content = _strip_thinking_blocks(content)
                parsed = _parse_vlm_json_response(content, f"entities visual page {index + 1}")
                if not parsed:
                    return []
                return self._collect_entities(_entity_items(parsed), content, page)

        async with self._http() as http:
            tasks = [
                _process_chunk(i, chunk, i * settings.vl_max_images + 1, http)
                for i, chunk in enumerate(chunks)
            ]
            chunk_results = await asyncio.gather(*tasks)

        all_entities: list[dict] = []
        for entities in chunk_results:
            all_entities.extend(entities)
        return _deduplicate_entities(normalize_entities(all_entities, document_type=document_type))


_shared_httpx_client: httpx.AsyncClient | None = None


def _shared_client() -> httpx.AsyncClient:
    """Create a new connection pool for each request to avoid event loop issues."""
    return httpx.AsyncClient(
        timeout=settings.vl_timeout_seconds,
        limits=httpx.Limits(max_connections=64, max_keepalive_connections=32),
    )


async def close_vlm_client() -> None:
    """No-op: clients are now per-request."""
    global _shared_httpx_client
    if _shared_httpx_client is not None and not _shared_httpx_client.is_closed:
        await _shared_httpx_client.aclose()
    _shared_httpx_client = None


_default_vlm_client = VlmClient()


async def extract_document_title(
    text: str | None = None,
    images: list[Path] | None = None,
    endpoint: str | None = None,
    model: str | None = None,
) -> dict | None:
    return await _default_vlm_client.extract_document_title(
        text=text, images=images, endpoint=endpoint, model=model,
    )


async def generate_document_annotation(
    images: list[Path] | None = None,
    text: str | None = None,
    endpoint: str | None = None,
    model: str | None = None,
) -> str:
    return await _default_vlm_client.generate_document_annotation(images=images, text=text, endpoint=endpoint, model=model)


async def reconstruct_markdown(images: list[Path]) -> str:
    return await _default_vlm_client.reconstruct_markdown(images)


async def reconstruct_layout(images: list[Path]) -> dict:
    return await _default_vlm_client.reconstruct_layout(images)


async def reconstruct_visio_diagram(images: list[Path]) -> dict:
    return await _default_vlm_client.reconstruct_visio_diagram(images)


async def extract_entities_from_text(
    text: str,
    endpoint: str | None = None,
    model: str | None = None,
    document_type: str = "other",
) -> list[dict]:
    return await _default_vlm_client.extract_entities_from_text(text=text, endpoint=endpoint, model=model, document_type=document_type)


async def extract_entities_from_images(images: list[Path], document_type: str = "other") -> list[dict]:
    return await _default_vlm_client.extract_entities_from_images(images=images, document_type=document_type)
