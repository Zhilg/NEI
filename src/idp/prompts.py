"""Declarative prompt templates for VLM interactions.

Каждая функция возвращает готовый system-prompt строку.
Публичный API оставлен прежним:
    markdown_system_prompt(test=False)
    layout_system_prompt(test=False)
    entity_system_prompt(document_type, visual, test)
    combined_system_prompt(document_type, test)
    annotation_system_prompt()
    visio_diagram_system_prompt(test=False)
"""

from __future__ import annotations

from idp.entity_schema import build_entity_type_descriptions

# ---------------------------------------------------------------------------
# Общие фрагменты правил (используются в нескольких промптах)
# ---------------------------------------------------------------------------

_NOISE_RULES = """STRICTLY EXCLUDE the following noise elements:
- Page numbers
- Running headers and footers
- Tables of contents / оглавление / содержание: a listing of chapters
  with dot leaders and page numbers is NOT document content, drop it entirely
- Journal names, magazine titles, publication names at page bottom or top
- Watermarks
- Copyright notices
- URLs and email addresses not part of the main content area
- Any decorative or boilerplate text outside the main content area

"""

_MARKDOWN_STRUCTURE_RULES = """Preserve the actual document content in reading order.
Split text into paragraphs. Separate paragraphs with a blank line.
Mark the document title and every section/chapter heading with Markdown headings
(# for the title, ## for sections, ### for subsections) — never leave a heading as
a plain paragraph.
Keep numbered and bulleted lists as Markdown lists.
Preserve every original list item number and marker VERBATIM: never renumber,
make numbering sequential, infer missing numbers or replace crossword clue numbers.
Transcribe ALL readable printed text VERBATIM, including labels inside diagrams,
charts, figures and engineering title blocks. An [Image: ...] description is an
addition, NEVER a replacement for transcription. For a text-heavy schematic,
output its printed labels and title as text in reading order, then the annotation.
Preserve tables as Markdown tables.
When a table has many columns, read ALL columns — do not truncate to the first column.
If a horizontal table is too wide to read in full, note: 'Table too wide, truncated at <column name>'.

"""

_IMAGE_ANNOTATION_RULES = """Describe every image, chart, diagram, figure, photo, stamp or signature inline with
[Image: <kind>: <detailed description of what is shown> | bbox: <x1> <y1> <x2> <y2>], where
<kind> is one of: photo, chart, diagram, screenshot, stamp, signature, table, other.
bbox is the rectangle of that visual on the page image in a 0..1000 coordinate system with the
origin in the top-left corner of the page image.
If your request contains several page images, also append '| img: <N>', where N is the 1-based
number of the page image the visual belongs to.
If a page contains no images, do not add any image placeholder.

"""

_HANDWRITTEN_RULES = """HANDWRITING DETECTION:
If any text is handwritten (cursive, ink, marker, different from printed text), wrap it in
[HANDWRITTEN: ... | bbox: <x1> <y1> <x2> <y2>]. Give the bbox of the handwritten fragment on the
page image (0..1000, origin top-left) and, for several page images in one request, also
'| img: <N>' with the 1-based page image number.
Example: 'The price is [HANDWRITTEN: 5000 | bbox: 610 420 760 455] rubles.'

"""

_TAIL_RULES = "Output ONLY the Markdown text. No explanations. No thinking blocks. No reasoning."


def _markdown_body(test: bool) -> str:
    if test:
        return "Convert the document images to Markdown. Output only Markdown."
    return (
        "Reconstruct the document page as clean Markdown.\n\n"
        + _NOISE_RULES
        + _MARKDOWN_STRUCTURE_RULES
        + _IMAGE_ANNOTATION_RULES
        + _HANDWRITTEN_RULES
        + _TAIL_RULES
    )


# ---------------------------------------------------------------------------
# Markdown reconstruction
# ---------------------------------------------------------------------------


def markdown_system_prompt(test: bool = False) -> str:
    return _markdown_body(test)


# ---------------------------------------------------------------------------
# Layout (JSON)
# ---------------------------------------------------------------------------


def layout_system_prompt(test: bool = False) -> str:
    if test:
        return "Convert the document images to a JSON layout. Output only JSON."
    return """Analyze the document image and return a structured JSON layout of its content.

Identify every block of the document in reading order: headings, paragraphs,
lists, tables and images. For each block output an object with a 'type' field.

Block types:
- {"type": "heading", "level": 1..6, "text": "..."}
- {"type": "paragraph", "text": "..."}
- {"type": "list", "items": ["...", "..."]}
- {"type": "table", "rows": [["cell", "cell"], ["cell", "cell"]]}
- {"type": "image", "caption": "..."}

Rules:
- Preserve the reading order of the blocks.
- Mark titles and section headings as headings (level 1 for the title, 2 for sections, 3 for subsections).
- Keep numbered and bulleted lists as lists.
- Preserve tables as rows of cells — read ALL columns.
- Describe every image, chart, diagram or figure as an image block with a caption.
- Exclude page numbers, headers, footers, watermarks, copyright notices.

Return a single JSON object: {"blocks": [ ... ]}
No explanations, no code fences, no extra text, no thinking blocks, no reasoning."""


# ---------------------------------------------------------------------------
# Confidence guidance (shared by entity prompts)
# ---------------------------------------------------------------------------


def _confidence_guidance() -> str:
    return """CONFIDENCE ESTIMATION (CRITICAL): Estimate confidence (0.0-1.0) based on the actual visual quality
of the source: handwriting legibility, blur, contrast, character ambiguity, and stroke clarity.
Do NOT default to 1.0 for handwriting.
Use 0.9-1.0 only for perfectly crisp printed text that you can read with zero doubt.
Use 0.5-0.8 for clearly readable handwriting.
Use 0.3-0.5 for blurred, low-contrast, or ambiguous handwriting.
Use 0.0-0.3 for illegible handwriting or characters you had to guess.
Digits vs letters and Cyrillic vs Latin confusions in handwriting must lower confidence."""


# ---------------------------------------------------------------------------
# Entity extraction
# ---------------------------------------------------------------------------


def _entity_common_rules() -> str:
    return """TASK: Extract the 29 official document requisites listed in the schema.
Use ONLY the listed type identifiers. There is no 'other' type. Never invent, translate,
rename or merge types. If no listed requisite is present, return an empty array.

GENERAL RULES:
- Copy values verbatim from the source; do not summarize, complete or correct them.
- document_type is REQUIRED when a printed document kind is visible (for example,
  'ПРИКАЗ' or 'Служебное письмо'), even without a number or date.
- document_title is the printed heading to the content, not a generated topic.
- addressee is REQUIRED when the document has an addressed recipient before its title.
  Copy the contiguous addressee block (position/organization and name when present).
  Do not confuse it with a resolution or control officer placed after the body.
- Distinguish signature (initials/surname) from position (job title).
- Distinguish registration_number from incoming_document_reference and receipt_mark.
- incoming_document_reference is REQUIRED for a header line such as
  'Вх. № 123 от 01.12.2026'. Copy that entire line as value and evidence.
- visa is REQUIRED for every visible visa line (often starting with 'Виза:').
  coordination_stamp contains only the coordination stamp itself: never absorb a
  following visa line into it, and never omit visa because coordination is present.
- document_text is REQUIRED whenever a substantive body is present, even for a
  short one-paragraph document. It contains the COMPLETE body in reading order:
  every section heading, paragraph, list item and table row. Do not keep only
  narrative paragraphs and do not omit tables. Exclude departmental/periodical headers,
  requisites, running headers/footers, TOC, bibliography and imprints.
- evidence must be an exact CONTIGUOUS source span covering the whole value.
  Never stitch separate excerpts together. If substantive headings or tables lie
  between paragraphs, include them in both document_text and its evidence.
- document_reference is an explicit reference to another document (often starting
  with 'Ссылка:' or naming its kind, number and date), including references after
  the main text. Scan the entire source, including lines after document_text.
  If a line starts with 'Ссылка:', document_reference is REQUIRED: copy that
  entire line as both value and evidence and never omit it.
- reference_data, approval_stamp, resolution, document_text, visas and execution
  marks may contain multiple lines. document_text may be arbitrarily long.
- For visual requisites (coat of arms, emblem, seal, handwritten signature), return
  the visible label or a concise factual identification as value.
- Do not output the same requisite twice with different type identifiers.

For each entity provide:
- type: exactly one identifier from the schema below
- value: exact text or factual visual identification
- normalized_value: ISO YYYY-MM-DD for document_date when known, otherwise omit
- page: 1-based page number
- paragraph: 1-based paragraph number within the page
- evidence: exact contiguous source snippet containing the value
- confidence: float 0.0-1.0
- handwritten: true if handwritten, false otherwise"""


def _entity_output_instruction() -> str:
    return (
        f"Schema:\n{build_entity_type_descriptions()}\n\n"
        'Return ONLY valid JSON: {"entities": [...]}\n'
        "No explanations, no code fences, no thinking blocks, no reasoning."
    )


def _document_type_focus(document_type: str) -> str | None:
    focus_map = {
        "directive": """Extract atomic metadata entities from this directive document (order/instruction/recommendation).

Focus on:
- Directive type and number
- Date
- Addressee (whom it is addressed to: subdivision, position, name)
- Signer (who signed: position, name)
- Basis/reference document
- Item numbers and task descriptions
- Deadlines/dates
- Control officer""",
        "certificate": """Extract atomic metadata entities from this certificate/statement document.

Focus on:
- Certificate type, number, issue date
- To whom issued (ФИО, status)
- Issuer (organization, position, name)
- Basis document
- Status facts (has/does not have, working/studying, etc.)
- Periods and dates (pay attention to AS_OF vs FOR_PERIOD)
- Amounts, rates, codes""",
        "ttkh": """Extract atomic metadata entities from this tactical-technical characteristics (ТТХ) document.

Focus on:
- Object/equipment name and model
- Mass, dimensions
- Crew/size
- Armament/equipment
- Range, speed, endurance
- Engine/powerplant
- Armor/protection
- Electronics/systems
- Dates and versions

Preserve units and measurements exactly as written.
Do NOT normalize technical parameters to generic placeholders.

FORBIDDEN:
- Full sentences or clauses
- Generic words like 'характеристики' without value
- Values longer than 150 characters""",
        "ttz": """Extract atomic metadata entities from this technical specification (ТТЗ) document.

Focus on:
- Requirement numbers (e.g., 3.2.1)
- Requirement text (functional, non-functional, constraints)
- Quantitative norms: time, temperature, ranges, probabilities
- Standards (ГОСТ, ISO, IEEE, ТУ)
- Deadline/dates
- Executors/responsible persons""",
        "summary": """Extract atomic metadata entities from this operational/financial/epidemiological summary.

Focus on:
- Summary type and period
- Dates and times
- Locations/regions/objects
- Statuses and categories
- Quantities, counts, amounts
- Identifiers and codes
- Responsible persons/units

Preserve exact status wording (e.g., 'ликвидировано', 'в работе').
Do NOT lemmatize or normalize statuses.

FORBIDDEN:
- Full sentences or clauses
- Generic words like 'сводка' without specifics
- Values longer than 150 characters""",
    }
    return focus_map.get(document_type)


def entity_system_prompt(
    document_type: str = "other",
    visual: bool = False,
    test: bool = False,
) -> str:
    if test:
        return (
            "Extract entities from the text. Return only JSON with an 'entities' array. "
            "For each entity, also include a 'comment' field with a brief explanation in Russian when confidence is below 0.5.\n\n"
            + _confidence_guidance()
        )

    intro = (
        "Extract atomic metadata entities from this document page image.\n\n"
        if visual
        else "Extract atomic metadata entities from the provided text.\n\n"
    )
    del document_type  # the closed requisite schema is the same for every kind
    return intro + _entity_common_rules() + "\n\n" + _entity_output_instruction()


# ---------------------------------------------------------------------------
# Combined (markdown + entities)
# ---------------------------------------------------------------------------


def combined_system_prompt(document_type: str = "other", test: bool = False) -> str:
    if test:
        return (
            "Process the document images. Reconstruct as Markdown and extract entities. "
            "Return a single JSON object with 'markdown' and 'entities' keys. "
            "For entities with confidence below 0.5, include a 'comment' field with a brief explanation in Russian. No extra text.\n\n"
            + _confidence_guidance()
        )

    return f"""You are a document analysis assistant. Process the document images and do BOTH tasks:

1. Reconstruct the document page as clean Markdown.
2. Extract all entities from the document.

For task 1, follow these rules:
- {_NOISE_RULES.strip()}
- Preserve tables as Markdown tables
- Read ALL columns of every table — never truncate to only the first column
- Mark titles and section headings with Markdown headings (# for the title, ## for sections, ### for subsections)
- Keep numbered and bulleted lists as Markdown lists
- Describe every image, chart, diagram, figure, photo, stamp or signature inline with
  [Image: <kind>: <detailed description> | bbox: <x1> <y1> <x2> <y2>] using a 0..1000 page
  coordinate system with the origin in the top-left corner, plus '| img: <N>' with the 1-based
  page image number when several page images are sent
- Wrap handwritten text in [HANDWRITTEN: ... | bbox: <x1> <y1> <x2> <y2>] (0..1000, origin top-left)
- Output ONLY the Markdown text

For task 2, extract the 29 official document requisites using this exact schema:
{build_entity_type_descriptions()}
Use ONLY these type identifiers. No 'other' and no invented types. Copy values verbatim.
document_type and document_title are required when printed. document_text contains only
substantive content and may be long/multiline; resolution, visas and other official marks
may also be multiline. Do not treat a person name or amount as a separate entity type.

For each entity provide: type, value, normalized_value (if applicable), page, paragraph,
evidence (an exact contiguous source snippet), confidence (0.0-1.0), handwritten (true/false).

Return a single JSON object with TWO keys:
{{"markdown": "<reconstructed markdown>", "entities": [<entity objects>]}}
No explanations, no code fences, no extra text, no thinking blocks, no reasoning."""


# ---------------------------------------------------------------------------
# Exact document title
# ---------------------------------------------------------------------------


def title_system_prompt(test: bool = False) -> str:
    if test:
        return "Extract the exact printed document title as JSON with title and evidence."
    return """Find the document's own printed title (заголовок к тексту). Do not invent a topic.

RULES:
- Copy the title exactly, preserving every word, number, punctuation mark and line order.
- If the title occupies several consecutive lines, include ALL of them in title.
- Exclude department/periodical headers, addressee, dates, registration numbers,
  approval stamps, page numbers and running headers/footers.
- The document kind (ПРИКАЗ, АКТ, ОТЧЕТ) is not a generated title. Include it only
  when it is visibly part of the title block; never replace a real title by the kind.
- Do not shorten, paraphrase, translate, correct spelling or add a final full stop.
- evidence must be an exact contiguous source fragment containing the full title.
- If no printed title is visible, return empty strings. Never guess.

Return ONLY valid JSON: {"title": "exact title", "evidence": "exact source fragment"}.
No Markdown, no explanations, no thinking blocks."""


# ---------------------------------------------------------------------------
# Annotation
# ---------------------------------------------------------------------------


def annotation_system_prompt() -> str:
    return (
        "Create a brief annotation (1-2 sentences) for this document. "
        "Identify the document type, main topic, and key entities. "
        "Output only the annotation text in Russian. No markdown, no quotes, no explanations."
    )


# ---------------------------------------------------------------------------
# Visio diagram
# ---------------------------------------------------------------------------


def visio_diagram_system_prompt(test: bool = False) -> str:
    if test:
        return "Analyze the Visio diagram image and return JSON with shapes. Output only JSON."
    return """Analyze this Visio diagram image and extract all shapes and connectors as structured JSON.

The diagram contains Visio shapes: rectangles, ellipses, diamonds, lines, connectors,
text boxes, and groups. Identify each shape and its properties.

Coordinate system: 0..1000, origin at TOP-LEFT of the image.

Return a single JSON object with this structure:
{
  "page": {"width": 1000, "height": 1000},
  "shapes": [
    {
      "id": "shape_1",
      "type": "rectangle|ellipse|diamond|line|connector|text|image|group",
      "x": 100,
      "y": 100,
      "width": 200,
      "height": 100,
      "text": "Shape text content",
      "font_size": 12,
      "bold": false,
      "italic": false,
      "fill": "#ffffff",
      "line_color": "#000000",
      "line_width": 1,
      "line_style": "solid|dashed|dotted",
      "rotation": 0
    },
    {
      "id": "shape_2",
      "type": "connector",
      "from": "shape_1",
      "to": "shape_3",
      "from_side": "right",
      "to_side": "left",
      "text": "Label",
      "line_style": "solid|dashed",
      "line_width": 1,
      "line_color": "#000000",
      "start_arrow": "none|arrow|open_arrow|dot",
      "end_arrow": "arrow|open_arrow|dot|none"
    }
  ]
}

Rules:
- Detect ALL shapes: rectangles, rounded rectangles, ellipses, diamonds (decision), triangles, hexagons, text boxes, images.
- Detect connectors/lines between shapes with arrow directions.
- Extract text inside each shape (including multi-line).
- For groups, either flatten or include as a group with child shape IDs.
- Preserve fill color, line color, line width, line style, font properties.
- Coordinates are in 0..1000 space (top-left origin).
- If text is rotated, include rotation in degrees.
- Output ONLY valid JSON. No explanations, no code fences, no extra text."""
