"""Приведение любого извлечённого текста к чистому plain text.

Корпус должен содержать «просто нормальные текстовые файлы»: абзацы, заголовки
строками, списки.  Никакой markdown-разметки, HTML-комментариев, сущностей,
разделителей таблиц, разметки ссылок/картинок, символов форматной подачи.

Используется в двух местах:

* worker — текст после извлечения/реконструкции нормализуется до записи
  в результаты и txt;
* scripts/fix_results.py — та же нормализация применяется к уже накопленным
  результатам.

Модуль зависит только от stdlib — его можно загрузить напрямую по пути файла,
минуя пакет idp (важно для скриптов вне контейнера).
"""

from __future__ import annotations

import html
import re

# Строка целиком — HTML/служебный комментарий (<!-- file: ... -->, <!-- page 2 -->,
# <!-- bbox ... --> и любые другие).
_COMMENT_LINE_RE = re.compile(r"^\s*<!--.*?-->\s*$")
# Строка-разделитель таблицы (| --- | :---: |) или горизонтальное правило.
_TABLE_HR_RE = re.compile(r"^[\s\-:|]+$")
# Заголовок markdown (# ... ###### ...).
_HEADER_RE = re.compile(r"^#{1,6}\s+(.*\S)\s*$")
# Цитата.
_QUOTE_RE = re.compile(r"^>\s?")
# Картинка ![alt](src) -> alt; ссылка [text](url) -> text.
_IMAGE_RE = re.compile(r"!\[([^\]]*)\]\([^)]*\)")
_LINK_RE = re.compile(r"\[([^\]]+)\]\([^)]*\)")
# Жирный/курсив/моноширинный (в том числе внутри слов не трогаем окружение).
_BOLD_RE = re.compile(r"\*\*([^*]+)\*\*|__([^_]+)__")
_MULTILINE_BOLD_RE = re.compile(r"\*\*(?=\S)(.+?)(?<=\S)\*\*", re.DOTALL)
_CODE_RE = re.compile(r"`([^`]+)`")
# Одиночные * и _ вокруг словосочетаний — самые осторожные паттерны последними.
_EM_STAR_RE = re.compile(r"(?<![\w*])\*([^*\n]+)\*(?![\w*])")
_EM_UNDER_RE = re.compile(r"(?<![\w_])_([^_\n]+)_(?![\w_])")
# Маркер нумерованного списка сохраняем, но приводим пробелы.
_NUM_LIST_RE = re.compile(r"^(\d{1,3})[.)]\s+")
# Колонтитул-номер страницы: «Страница 5 из 12», «Стр. 3», «Page 7 of 90»,
# а также виды «— 12 —» / «- 12 -».
_PAGE_MARK_RE = re.compile(
    r"^(?:страница|стр\.?|page)\s+\d{1,4}(?:\s+(?:из|of)\s+\d{1,4})?[.\s]*$",
    re.IGNORECASE,
)
_PAGE_DASH_RE = re.compile(r"^[—–―-]\s*\d{1,4}\s*[—–―-]$")
_PAGE_NUMBER_RE = re.compile(r"^\d{1,4}$")
# Повреждённые глифы газетных PDF: выкидываем только испорченные токены,
# соседние нормальные слова в той же строке сохраняем.
_BROKEN_FONT_TOKEN_RE = re.compile(r"\S*[\u0180-\u02af]\S*")
# Выходные данные газеты — не содержание публикации.
_NEWSPAPER_IMPRINT_RE = re.compile(
    r"^(?:газета\s+вооруж[её]нных\s+сил\b.*|редакция\s+газеты\b.*|"
    r"отдел\s+рекламы\b.*|типография\b.*|следующий\s+номер\b.*|"
    r"издатель\s+фгбу\b.*|красная\s+звезда|"
    r"(?:\d{1,4}\s+)?твои\s+герои,\s*россия|"
    r"\d{1,2}\s+[а-яё]+\s+\d{4}\s*№(?:\s*\d{1,4})?|"
    r"№\s*\d{1,4}|\(\d{1,3}\s?\d{3}\))$",
    re.IGNORECASE,
)
_NEWSPAPER_HEAD_FRAGMENT_RE = re.compile(
    r"^(?:январь|февраль|март|апрель|май|июнь|июль|август|сентябрь|"
    r"октябрь|ноябрь|декабрь|\d{4}\s*г\.?)$",
    re.IGNORECASE,
)
_WEEKDAY_HEADER_RE = re.compile(
    r"^(?:понедельник|вторник|среда|четверг|пятница|суббота|воскресенье)$",
    re.IGNORECASE,
)
# Заголовок оглавления.
_TOC_HEADING_RE = re.compile(r"^(?:оглавление|содержание)[:\s]*$", re.IGNORECASE)
# Строка оглавления: «Название главы ....... 12» — название, лидеры
# (точки/многоточия/тире/пробелы) и номер страницы.
_TOC_ENTRY_RE = re.compile(
    r"^.{2,100}?[.\s]*(?:\.{2,}|…+|·{2,}|‒{2,}|–{2,}|—{2,}|-{2,}| {3,})\s*\d{1,4}\s*$"
)
# Начало самостоятельного произведения — признак сборника (объединять НЕ надо).
_ARTICLE_MARKER_RE = re.compile(
    r"^(?:рассказ|повесть|новелла|очерк|статья|эссе|стихи|стихотворение|"
    r"проза|поэзия|публицистика|интервью|заметка|документ|критика|"
    r"рецензия|фельетон|корреспонденция|хроника|сказка|басня|пьеса|драма)\b",
    re.IGNORECASE,
)
# Начало главы/части — признак одной книги, разбитой на главы (объединять надо).
_CHAPTER_START_RE = re.compile(
    r"^(?:глава|часть|раздел|отдел(?:ение)?|том|книга|параграф|предисловие|"
    r"введение|заключение|послесловие|приложение|эпилог|пролог)\b"
    r"|^[IVXLC]+\.\s"
    r"|^\d{1,3}[.):]\s+\S",
    re.IGNORECASE,
)
# VLM-аннотации визуалов: «[Image: stamp: Circular blue ink stamp...]» —
# содержимого текста нет, выкидываем; «[HANDWRITTEN: 17]» — распаковываем,
# внутри текст.
_IMAGE_ANN_LINE_RE = re.compile(r"^\[Image:[^\]\n]*\]\s*$", re.IGNORECASE)
_IMAGE_ANN_INLINE_RE = re.compile(r"\[Image:[^\]\n]*(?:\]|$)", re.IGNORECASE | re.MULTILINE)
_ORPHAN_IMAGE_SUFFIX_RE = re.compile(
    r"^\s*\|\s*(?:img:\s*\d+|bbox:\s*[\d.\s]+)\s*$", re.IGNORECASE,
)
_HANDWRITTEN_RE = re.compile(
    r"\[HANDWRITTEN:\s*([^\]\n]*)(?:\]|$)", re.IGNORECASE | re.MULTILINE,
)
# Правовые БД: шапки/колонтитулы КонсультантПлюс и Гарант.
# Межстрочные ссылки КонсультантПлюс не относятся к тексту закона. Inline-
# варианты вырезаются отдельно, без удаления окружающих статей и предложений.
_LEGAL_ANNOTATION_RES = [
    re.compile(
        r"\bсм\.\s+комментарии\s+к\s+(?:стать[её]\s+\d+(?:[.-]\d+)*\s+)?"
        r"настоящ(?:ему\s+федеральному\s+закону|его\s+федерального\s+закона)",
        re.IGNORECASE,
    ),
    re.compile(r"\bсм\.\s+(?:предыдущую|будущую)\s+редакцию", re.IGNORECASE),
    re.compile(
        r"(?i:\bсм\.[ \t]+текст)[ \t]+(?:абзаца|подпункта|пункта|статьи|наименования|главы)"
        r"(?:[ \t]+(?:[а-яё]+|\d+(?:\.\d+)*|[IVXLC]+)){0,8}"
        r"(?:[ \t]+(?i:в[ \t]+предыдущей[ \t]+редакции))?"
    ),
    re.compile(
        r"\bсм\.\s+(?:также\s+)?(?:административный\s+регламент|правила|"
        r"определение|письмо|положение|условия)\b[^\n]*?\bN\s+"
        r"[A-Za-zА-Яа-яЁё0-9./-]+@?",
        re.IGNORECASE,
    ),
    re.compile(
        r"\bсм\.\s+справку\s+о\s+международных\s+договорах\b[^.\n]*\.?",
        re.IGNORECASE,
    ),
]
_LEGAL_REVISION_LINE_RE = re.compile(
    r"^(?:(?:пункт|подпункт|абзац|статья|глава)\s+\d+(?:\.\d+)*\s+"
    r"(?:измен[её]н[а-я]*|изложен[а-я]*)\b.*|"
    r"федеральным\s+законом\s+от\b.*"
    r"(?:внесены\s+изменения|изложен[а-я]*\s+в\s+новой\s+редакции|"
    r"дополнен[а-я]*|признан[а-я]*\s+утратившим\b).*|"
    r"постановлением\s+правительства\s+рф\s+от\b.*\bутвержден[а-я]*\b.*)$",
    re.IGNORECASE,
)
_LEGAL_REVISION_NUMBER_RE = re.compile(
    r"^(?=[A-Za-zА-Яа-яЁё0-9./-]*[A-Za-zА-Яа-яЁё-])"
    r"[A-Za-zА-Яа-яЁё0-9./-]*\d[A-Za-zА-Яа-яЁё0-9./-]*$"
)

_LEGAL_BOILERPLATE_RES = [
    re.compile(r"^консультантплюс\s*$", re.IGNORECASE),
    re.compile(r"^документ предоставлен консультантплюс", re.IGNORECASE),
    re.compile(r"^дата сохранения:", re.IGNORECASE),
    re.compile(r"^над[её]жная правовая поддержка", re.IGNORECASE),
    re.compile(r"^www\.(consultant|garant)\.(ru|com)", re.IGNORECASE),
    re.compile(r"^гарант\s*:\s*$", re.IGNORECASE),
    re.compile(r"^см\. энциклопедии", re.IGNORECASE),
    re.compile(r"^о\s+размерах\b.*\bсм\.\s+справку\s*$", re.IGNORECASE),
    re.compile(r"^информация об изменениях\s*:\s*$", re.IGNORECASE),
    re.compile(r"^см\. текст (пункта|наименования|статьи)", re.IGNORECASE),
]
# Шапка научного документа: «УДК 338.245», «ГРНТИ 06.58.01», «ББК 22.1я7» —
# классификационные коды в первых строках, к содержанию отношения не имеют.
_UDK_HEADER_RE = re.compile(r"^(?:удк|грнти|ббк|мрти|okso)\s*[:№]?\s*\S", re.IGNORECASE)
# Заголовок списка источников (всё от него до конца документа — не основной текст).
_REFS_HEADING_RE = re.compile(
    r"^(?:список использованных (?:источников|литературы)|список литературы|"
    r"использованные источники|литература|библиограф(?:ия|ический список)|"
    r"references|bibliography)[.\s]*$",
    re.IGNORECASE,
)
# Строка, похожая на записи источников: «12. Иванов И.И. ...», «[4] ...», «— М., 1985 ...».
_REF_ENTRY_START_RE = re.compile(r"^\s*(?:\d{1,3}[.)]\s|\[\d{1,3}\]\s*|[—–-]\s+[А-ЯA-Z])")
# Встроенные картинки/вложения, снятые текстовым слоем как текст: data-URI
# целиком («data:image/bitmap;base64,Qk02...») или голый base64-блоб одной
# строкой (вложения FB2/DOCX, шрифты, картинки PDF) — содержимого текста нет.
_BASE64_DATAURI_RE = re.compile(
    r"data:image/[a-z0-9.+-]*;base64,[a-z0-9+/=\s]+", re.IGNORECASE
)
_BASE64_BLOB_LINE_RE = re.compile(r"^[a-z0-9+/]{120,}={0,3}$", re.IGNORECASE)
# Перенос слова через дефис/мягкий дефис на следующей строке («Пери-\нод»).
# OCR может добавить пробелы у перевода строки и сохранить верхний регистр.
# Ограничиваемся Unicode-буквами по обе стороны: числовые диапазоны не трогаем.
_DEHYPHEN_RE = re.compile(r"(?<=[^\W\d_])[-\u00ad][ \t]*\n[ \t]*(?=[^\W\d_])")
# Конец предложения / конструкции, после которой нужен разрыв строки.
_SENTENCE_END_RE = re.compile(r"[.!?…:;»)\]]$")
# Маркер списка — строку со списком не приклеиваем к предыдущей.
_LIST_START_RE = re.compile(r"^(?:[-*•‣]|\d{1,3}[.)])\s")
# Типовая шапка стандарта — только в начале документа. Упоминания ГОСТ внутри
# содержательного текста этот фильтр не затрагивает.
_COVER_BOILERPLATE_RE = re.compile(
    r"^(?:издание\s+официальное\b|дата\s+введения\b|"
    r"гост(?:\s+\d|\s*$)|межгосударственный\s+стандарт\b|"
    r"единая\s+система\s+конструкторской\s+документации\b|"
    r"unified\s+system\s+\w+\s+design\s+documentation\b|"
    r"группа\s+[а-яa-z]\d+\b|[мm][кk][сc]\s*\d)",
    re.IGNORECASE,
)
_STANDARD_CODE_LINE_RE = re.compile(r"^\d+(?:\.\d+)+\s*-\s*\d+$")
_ADMIN_HEADER_START_RE = re.compile(
    r"^(?:министерство\s+обороны\b|"
    r"федеральное\s+государственное\s+(?:каз[её]нное\s+)?"
    r"(?:военное\s+)?образовательное\s+учреждение\b)",
    re.IGNORECASE,
)
_ADMIN_HEADER_END_RE = re.compile(r"^(?:согласовано|утверждаю)\b", re.IGNORECASE)
_ADMIN_METADATA_RE = re.compile(
    r"^(?:согласовано|утверждаю|экз\.?\s*№|рег\.?\s*№|министерств[оа]\s+обороны\b)",
    re.IGNORECASE,
)
_PERIODICAL_HEADER_RE = re.compile(
    r"^(?:[«\"']?зарубежное\s+военное\s+обозрение[»\"']?"
    r"(?:\s*№\s*\d{1,2}/\d{4})?|issn\b.*|"
    r"[«\"']?[^\n]{0,100}(?:вестник|журнал|газета|обозрение)[»\"']?"
    r"\s*№\s*\d{1,3}/\d{4}|"
    r"арубежное|оенное|бозрение|з\s+в\s+о|\d{1,2}\.\s*\d{4})$",
    re.IGNORECASE,
)
_CONTENT_START_RE = re.compile(
    r"^(?:основные\s+сокращения(?:\s+и\s+обозначения)?|предисловие|введение|"
    r"глава\s+(?:1|первая)\b|1[.)]\s+\S|1\s+[А-ЯA-ZЁ])",
    re.IGNORECASE,
)
_TOC_LEADER_RE = re.compile(r"(?:\.{3,}|…|·{3,}|‒{3,}|–{3,}|—{3,})")

# Реквизиты делового документа удаляются только в шапке или концовке. В середине
# текста те же слова могут быть частью содержания и потому сохраняются.
_ACCESS_RE = re.compile(
    r"^(?:секретно|совершенно\s+секретно|для\s+служебного\s+пользования|"
    r"дсп|не\s+подлежит\s+оглашению|экз\.?\s*№\s*\S+)(?:\s.*)?$",
    re.IGNORECASE,
)
_REGISTRATION_RE = re.compile(
    r"^(?:[вх]х\.?\s*)?(?:рег\.?\s*)?№\s*[\w\-/\\]+(?:\s+от\s+.+)?$|"
    r"^(?:\d{1,2}[./-]\d{1,2}[./-]\d{2,4}|«?\d{1,2}»?\s+\S+\s+\d{4}\s*(?:г\.?|года)?)$",
    re.IGNORECASE,
)
_PLACE_RE = re.compile(r"^(?:г\.?\s+)?[А-ЯЁ][а-яё-]+(?:\s+[А-ЯЁ][а-яё-]+)?$")
_FOIV_RE = re.compile(
    r"^(?:министерство|федеральн(?:ая|ое|ый)\s+(?:служба|агентство|ведомство|надзор)|"
    r"правительство\s+российской\s+федерации|администрация\s+президента)\b.*$",
    re.IGNORECASE,
)
_ADDRESSEE_RE = re.compile(
    r"^(?:начальнику|командиру|директору|генеральному\s+директору|руководителю|"
    r"министру|заместителю|ректору|прокурору|председателю|главе)\b.*$",
    re.IGNORECASE,
)
_APPROVAL_RE = re.compile(r"^(?:утверждаю|согласовано|к\s+согласованию)\b[:\s]*$", re.IGNORECASE)
_SERVICE_TAIL_RE = re.compile(
    r"^(?:на\s+контроле\b.*|контроль\b.*|приложение\s*:\s*.*|виза\s*:\s*.*|"
    r"исп\.?\s*[:.].*|исполнитель\s*[:.].*|тел\.?\s*[:.]?\s*.*|"
    r"(?:копия\s+)?верно\b.*|копия\s+верна\b.*|м\.?\s*п\.?$|"
    r"документ\s+подписан\s+электронной\s+подписью\b.*|"
    r"электронная\s+подпись\b.*|сертификат\s*(?:электронной\s+подписи)?\s*[:.].*|"
    r"дело\s*№\s*.*|в\s+дело\s*№\s*.*|входящий\s*(?:№|номер)\s*.*|"
    r"вх\.?\s*(?:№|номер)\s*.*|исполнено\s+\d{1,2}[./-]\d{1,2}[./-]\d{2,4}.*|"
    r"зарегистрировано\s+в\s+минюсте\b.*|российской\s+федерации)$",
    re.IGNORECASE,
)
_SIGNER_POSITION_RE = re.compile(
    r"^(?:[а-яё]+\s+)?(?:начальник[а-яё]*|командир[а-яё]*|директор[а-яё]*|"
    r"руководител[ьяю]|министр[а-яё]*|заместител[ьяю]|ректор|председатель|"
    r"секретарь|специалист|ведущий\s+специалист|научный\s+сотрудник|преподаватель[а-яё]*|"
    r"доцент[а-яё]*|профессор[а-яё]*|служащ(?:ий|ая)|генерал(?:-[а-яё]+)?|"
    r"полковник|подполковник|майор|капитан|старший\s+лейтенант|лейтенант)\b.*$",
    re.IGNORECASE,
)
_SIGNATURE_LINE_RE = re.compile(
    r"^(?:[А-ЯЁ]\.\s*){1,2}[А-ЯЁ][а-яё-]+$|^[А-ЯЁ][а-яё-]+\s+(?:[А-ЯЁ]\.\s*){1,2}$"
)
_COMMITTEE_SIGNATURE_RE = re.compile(
    r"^(?:председатель|члены)\s+комиссии\b.*$", re.IGNORECASE,
)
_SIGNATURE_FORM_LINE_RE = re.compile(
    r"^(?:председатель|члены)\s+комиссии\b.*(?:подпись|подписи|фамилия).*$",
    re.IGNORECASE,
)
_FORM_SIGNATURE_RE = re.compile(
    r"^(?:с\s+началом\b.*ознакомлены:?|\(?подписи,\s*фамилии.*)$", re.IGNORECASE,
)
_BLANK_FORM_DATE_RE = re.compile(
    r"^«[\s_]*»[\s_]*(?:\d{2,4})?_*\s*г\.?$", re.IGNORECASE,
)
_UNFILLED_FORM_LINE_RE = re.compile(r"_{3,}|\\{8,}")
_FORM_FIELD_HINT_RE = re.compile(
    r"\(\s*(?:наименование\s+[^)\n]+|данные\s+об\s+объеме\s+использования)\s*\)",
    re.IGNORECASE,
)
_EMPTY_FORM_DATE_FRAGMENT_RE = re.compile(
    r"(?:\bс\s+)?«\s*»\s*\d{2,4}\s*г\.?[ \t]*", re.IGNORECASE,
)
_TECHNICAL_TITLE_INFO_RE = re.compile(r"^title\s+block\s+information\s*:?$", re.IGNORECASE)
_TECHNICAL_DOCUMENT_METADATA_RE = re.compile(
    r"^(?:[A-ZА-ЯЁ0-9 .]*\d[A-ZА-ЯЁ0-9 .-]*\s+Э\d|"
    r"(?:литера|лист|листов)\s*:.*|"
    r"литера\s+масса\s+масштаб|лист\s+листов\s+\d+|"
    r"\d+\s+(?:уч\.\s*взвод|каф\.?))$",
    re.IGNORECASE,
)
_TECHNICAL_STAMP_TABLE_RE = re.compile(
    r"^\s*\|?\s*(?:литера(?:\s*\|\s*|\s+)масса|изм\s*\|.*\|?\s*литера\s*\|)",
    re.IGNORECASE | re.MULTILINE,
)
_TECHNICAL_TITLE_STAMP_RE = re.compile(
    r"^(?:изм\s+лист\s+№\s*докум\.?\s+подп\.?\s+дата.*|"
    r"(?:разраб\.?|пров\.?|утв\.?)\s+\S+.*)$",
    re.IGNORECASE,
)
_MAIN_TITLE_BLOCK_RE = re.compile(r"^main\s+title\s*:", re.IGNORECASE)
_TITLE_BLOCK_FIELD_RES = {
    name: re.compile(
        rf"\b{label}\s*:\s*(.*?)(?=\s+(?:main\s+title|subtitle|document\s+number|department|sheet\s+info)\s*:|$)",
        re.IGNORECASE,
    )
    for name, label in {
        "title": r"main\s+title",
        "subtitle": r"subtitle",
    }.items()
}
_FORM_IMPRINT_RE = re.compile(r"^приложение\s+№\s*\d+\s+к\s+инструкции\b.*$", re.IGNORECASE)
_SIGNATURE_DETAILS_RE = re.compile(
    r"^.*\((?:воинское\s+звание,\s*)?подпис[ьи]\b[^)]*\)\s*$", re.IGNORECASE,
)
_EXPERT_POSITION_FRAGMENT_RE = re.compile(
    r"^(?:по\s+учебной\s+)?и\s+научной\s+работе\b.*\(руководитель-эксперт\)\s*$",
    re.IGNORECASE,
)
_HANDWRITTEN_SIGNATURE_LINE_RE = re.compile(
    r"^(?:\[HANDWRITTEN:\s*signature(?:\|[^\]]*)?\]|\[signatures?\]|signature\b|кэр\b)\s*.*$",
    re.IGNORECASE,
)
_APPROVAL_ORG_RE = re.compile(
    r"^(?:министерств[оа]|минобороны|федеральн(?:ая|ое|ый)\b).*$", re.IGNORECASE,
)
_APPROVAL_DATE_RE = re.compile(
    r"^(?:м\.?\s*п\.?\s*)?(?:«\s*\d{1,2}\s*»|\d{1,2})\s+(?:\d{1,2}|[а-яё]+)\s+\d{4}\s*г\.?$",
    re.IGNORECASE,
)
_IMPRINT_RE = re.compile(
    r"^(?:isbn\b.*|издательство\b.*|изд\.?\s+.*|подписано\s+в\s+печать\b.*|"
    r"формат\s+\d.*|тираж\s+\d.*|отпечатано\s+.*|"
    r"©\s+.*|учебно-издательский\s+центр\b.*|редакционно-издательский\s+отдел\b.*)$",
    re.IGNORECASE,
)


def _strip_repeated_running_headers(text: str) -> str:
    """Remove first/last lines repeated on at least two pages of a PDF layer."""
    if "\f" not in text:
        return text
    pages = text.split("\f")

    def edges(page: str) -> tuple[str, str]:
        lines = [line.strip() for line in page.splitlines() if line.strip()]
        if not lines:
            return "", ""
        return lines[0], lines[-1] if len(lines) > 1 else ""

    pairs = [edges(page) for page in pages]
    for position in (0, 1):
        counts: dict[str, int] = {}
        for pair in pairs:
            line = pair[position]
            if 2 <= len(line) <= 160:
                counts[line] = counts.get(line, 0) + 1
        repeated = {line for line, count in counts.items() if count >= 2}
        if not repeated:
            continue
        cleaned_pages: list[str] = []
        for page in pages:
            lines = page.splitlines()
            indexes = [i for i, line in enumerate(lines) if line.strip()]
            if indexes:
                targets = [indexes[0]] if position == 0 else [indexes[-1]]
                for index in targets:
                    if lines[index].strip() in repeated:
                        lines[index] = ""
            cleaned_pages.append("\n".join(lines))
        pages = cleaned_pages
    return "\f".join(pages)


def _strip_admin_header_blocks(text: str) -> str:
    """Удалить ведомственную шапку целиком до подписи согласования."""
    lines = text.split("\n")
    out: list[str] = []
    i = 0
    while i < len(lines):
        if i < 40 and _ADMIN_HEADER_START_RE.match(lines[i].strip()):
            end = None
            for j in range(i + 1, min(i + 31, len(lines))):
                if _ADMIN_HEADER_END_RE.match(lines[j].strip()):
                    end = j
                    break
            if end is not None:
                i = end + 1
                continue
        out.append(lines[i])
        i += 1
    return "\n".join(out)


def _strip_legal_signature_block(text: str) -> str:
    """Remove a law's final signing block, never similarly named body prose.

    The complete signature + place + date + registration-number sequence must be
    present in the last twelve non-empty lines. This keeps substantive mentions
    of the President and dates elsewhere in the document.
    """
    lines = text.split("\n")
    nonempty = [i for i, line in enumerate(lines) if line.strip()]
    candidates = [i for i in nonempty[-12:] if re.match(
        r"^президент\s+российской\s+федерации(?:\s+[А-ЯЁ]\.\s*[А-ЯЁ][а-яё-]+)?$",
        lines[i].strip(), re.IGNORECASE,
    )]
    for start in candidates:
        tail = "\n".join(lines[start:])
        if (
            re.search(r"^москва\s*,\s*кремль$", tail, re.IGNORECASE | re.MULTILINE)
            and re.search(r"^\d{1,2}\s+[а-яё]+\s+\d{4}\s*(?:г\.?|года)$", tail, re.IGNORECASE | re.MULTILINE)
            and re.search(r"^(?:N|№)\s*[\w./-]*\d[\w./-]*$", tail, re.IGNORECASE | re.MULTILINE)
        ):
            return "\n".join(lines[:start]).rstrip()
    return text


def _strip_service_requisites(text: str) -> str:
    """Drop administrative headers, signatures and filing marks, not body prose."""
    text = _strip_legal_signature_block(text)
    lines = text.split("\n")
    nonempty = [index for index, line in enumerate(lines) if line.strip()]
    if not nonempty:
        return text
    head_limit = nonempty[min(len(nonempty) - 1, 39)]
    tail_start = nonempty[max(0, len(nonempty) - 30)]
    tail_start = max(tail_start, (len(lines) * 3) // 5)
    remove: set[int] = set()

    for index, raw in enumerate(lines):
        stripped = re.sub(r"^#{1,6}\s+", "", raw.strip())
        if not stripped:
            continue
        is_head = index <= head_limit
        is_tail = index >= tail_start
        if _IMPRINT_RE.match(stripped) and (is_head or is_tail):
            remove.add(index)
        if _SIGNATURE_FORM_LINE_RE.match(stripped) or _SIGNATURE_DETAILS_RE.match(stripped):
            remove.add(index)
        if not is_head:
            continue
        if (
            _ACCESS_RE.match(stripped)
            or _REGISTRATION_RE.match(stripped)
            or _FOIV_RE.match(stripped)
            or re.match(r"^(?:воинская\s+часть|в/ч)\b.*$", stripped, re.IGNORECASE)
            or re.match(r"^(?:справочно\s*:|ссылка\s*:|поступило\s+|виза\s*:)", stripped, re.IGNORECASE)
            or re.match(r"^\[(?:государственный\s+герб|эмблема|печать|подпись)\b.*\]$", stripped, re.IGNORECASE)
            or re.match(r"^м\.?\s*п\.?$", stripped, re.IGNORECASE)
            or re.match(r"^(?:ПРИКАЗ|РАСПОРЯЖЕНИЕ|СЛУЖЕБНОЕ\s+ПИСЬМО|ОТЧЕТ|АКТ|ИНСТРУКЦИЯ)$", stripped)
            or _APPROVAL_DATE_RE.match(stripped)
            or (index < 10 and _SIGNER_POSITION_RE.match(stripped)
                and (not stripped.endswith((".", "!", "?", "…")) or re.search(r"(?:^|\s)(?:[A-ZА-ЯЁ]\.){1,2}$", stripped)))
            or (index < 10 and _SIGNATURE_LINE_RE.match(stripped))
        ):
            remove.add(index)
        elif _PLACE_RE.match(stripped.strip("()")) and index < 25 and (
            stripped.strip("()").lower().startswith("г.")
            or stripped.strip("()").casefold() in {
                "москва", "санкт-петербург", "новосибирск", "екатеринбург",
                "нижний новгород", "казань", "самара", "ростов-на-дону",
            }
        ):
            remove.add(index)
        elif _APPROVAL_RE.match(stripped):
            remove.add(index)
            position_continuation = False
            for follower in range(index + 1, min(index + 12, len(lines))):
                candidate = re.sub(r"^#{1,6}\s+", "", lines[follower].strip())
                if not candidate:
                    continue
                continuation = (
                    position_continuation
                    and len(candidate) <= 100
                    and candidate[:1].islower()
                )
                # После грифа могут идти многострочная должность, ведомство,
                # подпись и дата. Перенос должности отличаем от начала заголовка.
                if not (
                    _SIGNER_POSITION_RE.match(candidate)
                    or _SIGNATURE_LINE_RE.match(candidate)
                    or _REGISTRATION_RE.match(candidate)
                    or _APPROVAL_ORG_RE.match(candidate)
                    or _APPROVAL_DATE_RE.match(candidate)
                    or continuation
                ):
                    break
                remove.add(follower)
                position_continuation = bool(
                    _SIGNER_POSITION_RE.match(candidate) or continuation
                )
        elif _ADDRESSEE_RE.match(stripped):
            remove.add(index)
            for follower in range(index + 1, min(index + 4, len(lines))):
                candidate = lines[follower].strip()
                if not candidate:
                    break
                if len(candidate) <= 100:
                    remove.add(follower)
                    continue
                break

    # Signatures and execution/filing marks form a tail block. Do not apply
    # these patterns in the body, where positions and names may be content.
    for index in range(tail_start, len(lines)):
        stripped = re.sub(r"^#{1,6}\s+", "", lines[index].strip())
        if not stripped:
            continue
        if (
            _SERVICE_TAIL_RE.match(stripped)
            or _SIGNATURE_LINE_RE.match(stripped)
            or _COMMITTEE_SIGNATURE_RE.match(stripped)
            or _HANDWRITTEN_SIGNATURE_LINE_RE.match(stripped)
            or _APPROVAL_DATE_RE.match(stripped)
            or re.fullmatch(r"г\.?\s*п\.?", stripped, re.IGNORECASE)
            or _FORM_SIGNATURE_RE.match(stripped)
            or _BLANK_FORM_DATE_RE.match(stripped)
            or _FORM_IMPRINT_RE.match(stripped)
            or re.fullmatch(r"подпись\s*:?", stripped, re.IGNORECASE)
            or _EXPERT_POSITION_FRAGMENT_RE.match(stripped)
        ):
            remove.add(index)
        elif (_SIGNER_POSITION_RE.match(stripped) and len(stripped) <= 140
              and (not stripped.endswith((".", "!", "?", "…")) or re.search(r"(?:^|\s)(?:[A-ZА-ЯЁ]\.){1,2}$", stripped))):
            remove.add(index)
        elif _APPROVAL_RE.match(stripped):
            remove.add(index)

    return "\n".join(line for index, line in enumerate(lines) if index not in remove)


def _strip_front_matter(text: str) -> str:
    """Отбросить титул, аннотацию и оглавление только при явном начале текста.

    Без повторного содержательного заголовка после оглавления ничего не режем:
    лучше оставить шапку, чем удалить начало документа по неуверенной эвристике.
    """
    lines = text.split("\n")
    for i, line in enumerate(lines[:250]):
        if not _TOC_HEADING_RE.match(line.strip()):
            continue
        toc_entries = 0
        for j in range(i + 1, min(i + 251, len(lines))):
            s = lines[j].strip()
            if not s or _PAGE_MARK_RE.match(s) or _PAGE_DASH_RE.match(s):
                continue
            if _TOC_ENTRY_RE.match(s) or _TOC_LEADER_RE.search(s):
                toc_entries += 1
                continue
            if toc_entries < 1 or not _CONTENT_START_RE.match(s):
                continue
            next_content = next(
                (lines[k].strip() for k in range(j + 1, min(j + 8, len(lines))) if lines[k].strip()),
                "",
            )
            if _TOC_ENTRY_RE.match(next_content) or _TOC_LEADER_RE.search(next_content):
                continue  # это ещё пункт оглавления, а не повторный заголовок в тексте
            return "\n".join(lines[j:])
    return text


def _reflow(lines: list[str]) -> list[str]:
    """Склеить разорванные строки за линейное время.

    Признаки уже собранного абзаца хранятся в счётчиках, а части — в списке.
    Ни поиск по всему буферу, ни повторное копирование строки на каждой новой
    строке не выполняются: на TXT в сотни мегабайт старый вариант был O(n²).
    """
    out: list[str] = []
    buf_lines: list[str] = []
    buf_len = 0
    buf_ends_sentence = False
    buf_has_double_space = False
    buf_is_list = False
    buf_has_lower = False
    buf_has_cased = False

    def flush() -> None:
        nonlocal buf_lines, buf_len, buf_ends_sentence, buf_has_double_space
        nonlocal buf_is_list, buf_has_lower, buf_has_cased
        if buf_lines:
            out.append(" ".join(buf_lines))
            buf_lines = []
        buf_len = 0
        buf_ends_sentence = False
        buf_has_double_space = False
        buf_is_list = False
        buf_has_lower = False
        buf_has_cased = False

    for ln in lines:
        s = ln.strip()
        if not s:
            flush()
            if out and out[-1] != "":
                out.append("")
            continue
        if not buf_lines:
            buf_lines = [s]
            buf_len = len(s)
            buf_ends_sentence = bool(_SENTENCE_END_RE.search(s))
            buf_has_double_space = "  " in s
            buf_is_list = bool(_LIST_START_RE.match(s))
            buf_has_lower = s.upper() != s
            buf_has_cased = buf_has_lower or s.lower() != s
            continue
        buf_is_upper = buf_has_cased and not buf_has_lower
        if (
            buf_ends_sentence
            or buf_has_double_space
            or "  " in s
            or _CHAPTER_START_RE.match(s)
            or _ARTICLE_MARKER_RE.match(s)
            or _LIST_START_RE.match(s)
            or (buf_is_list and s[:1].isupper())
            or (len(s) >= 4 and s.isupper())
            or (buf_len >= 4 and buf_is_upper)
        ):
            flush()
            buf_lines = [s]
            buf_len = len(s)
            buf_ends_sentence = bool(_SENTENCE_END_RE.search(s))
            buf_has_double_space = "  " in s
            buf_is_list = bool(_LIST_START_RE.match(s))
            buf_has_lower = s.upper() != s
            buf_has_cased = buf_has_lower or s.lower() != s
            continue
        buf_lines.append(s)
        buf_len += len(s) + 1
        buf_ends_sentence = bool(_SENTENCE_END_RE.search(s))
        buf_has_double_space = buf_has_double_space or "  " in s
        s_has_lower = s.upper() != s
        buf_has_lower = buf_has_lower or s_has_lower
        buf_has_cased = buf_has_cased or s_has_lower or s.lower() != s
    flush()
    return out
# Заголовок оглавления и строка оглавления определены выше
# (_TOC_HEADING_RE / _TOC_ENTRY_RE).


def strip_toc(text: str) -> str:
    """Вырезать блоки оглавления («Оглавление»/«Содержание» + строки глав с
    номерами страниц).  Срабатывает только когда после заголовка идут минимум
    две похожие на пункты оглавления строки — чтобы не съесть обычный текст,
    где слово «содержание» стоит отдельной строкой."""
    lines = text.split("\n")
    out: list[str] = []
    i = 0
    n = len(lines)
    while i < n:
        if _TOC_HEADING_RE.match(lines[i].strip()):
            j = i + 1
            entries = 0
            while j < n:
                s = lines[j].strip()
                if not s:
                    j += 1
                    continue
                if _TOC_ENTRY_RE.match(s):
                    entries += 1
                    j += 1
                    continue
                break
            if entries >= 2:
                i = j  # заголовок + пункты выкидываем целиком
                continue
        out.append(lines[i])
        i += 1
    return "\n".join(out)


def strip_references(text: str) -> str:
    """Вырезать список литературы/источников — всё от заголовка до конца
    документа.

    Заголовок («Список использованных источников», «Литература» ...)
    считаем списком только если он стоит в последней трети документа
    ИЛИ после него идут минимум три строки, похожие на записи источников
    («12. Иванов И.И. ...», «[4] ...», «— М., 1985 ...») — чтобы не съесть
    обычный абзац, где слово «литература» стоит отдельной строкой."""
    lines = text.split("\n")
    n = len(lines)
    for i, ln in enumerate(lines):
        if not _REFS_HEADING_RE.match(ln.strip()):
            continue
        tail = lines[i + 1 :]
        entries = sum(1 for s in tail if _REF_ENTRY_START_RE.match(s.strip()))
        # 3+ записей-источников — точно список; в последней трети документа
        # хватает и одной записи.  Просто слово «литература» посреди текста
        # (без записей) не трогаем.
        if entries >= 3 or (i >= (2 * n) // 3 and entries >= 1):
            return "\n".join(lines[:i]).strip("\n")
    return text


# Строка, похожая на обрыв предложения, а не на заголовок (заканчивается
# знаком препинания) — такую первую строку в заголовок документа не берём.
_TITLE_BAD_END_RE = re.compile(r"[:;,.!?…]$")
# Строка из одних цифр/разделителей — не заголовок.
_TITLE_NUMERIC_RE = re.compile(r"^[\d\s.,:;()\-–—]+$")
# Хвост-ссылка на страницу в конце заголовка: «(стр. 1)», «— страница 3».
_TITLE_PAGE_TAIL_RE = re.compile(
    r"(?:\s*[([]\s*(?:стр\.?|страница|страницы|page|с\.)\s*\d+.*?[)\]]"
    r"|\s*[—–-]\s*(?:стр\.?|страница|page)\s*\d+.*)$",
    re.IGNORECASE,
)
# Зарезервированные имена Windows (CON, PRN, AUX, NUL, COM1-9, LPT1-9).
_RESERVED_NAME_RE = re.compile(
    r"^(con|prn|aux|nul|com[1-9]|lpt[1-9])$", re.IGNORECASE
)
_INVALID_FILENAME_CHARS_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_TITLE_WORD_RE = re.compile(r"[^\W\d_]+(?:[-’'][^\W\d_]+)*|\d+(?:[.-]\d+)*")
_TITLE_SENTENCE_START_RE = re.compile(
    r"^(?:мы|вы|они|он|она|это|этот|эта|в\s+том\s+числе|также|кроме\s+того)\b",
    re.IGNORECASE,
)
_TITLE_VERB_END_RE = re.compile(r"(?:ать|ять|еть|ить|аем|яем|уем|или|ели)$", re.IGNORECASE)
_TITLE_VOWELS = frozenset("аеёиоуыэюяaeiouy")
_TITLE_ALLOWED_PUNCT = frozenset(".,:;!?…—–-/()[]«»\"'")
_TITLE_BOILERPLATE = frozenset({
    "утверждаю", "согласовано", "приложение", "содержание", "оглавление",
    "межгосударственный стандарт", "стандарт", "издание официальное", "текст",
})


def is_generic_section_heading(value: str) -> bool:
    """Метка раздела внутри документа, а не печатное название документа."""
    normalized = " ".join(value.strip().strip(".:").casefold().split())
    return normalized in {"across", "down", "по горизонтали", "по вертикали"}


def is_probable_title(s: str) -> bool:
    """Консервативно отличить заголовок от OCR-абракадабры и предложения."""
    s = s.strip()
    if not 3 <= len(s) <= 120:
        return False
    if _TITLE_BAD_END_RE.search(s) or _TITLE_NUMERIC_RE.match(s) or s.isdigit():
        return False
    if s.strip(" .—–-").casefold() in _TITLE_BOILERPLATE:
        return False
    if _SIGNER_POSITION_RE.match(s):
        return False
    if (
        _TITLE_SENTENCE_START_RE.match(s)
        or "," in s
        or ";" in s
        or re.search(r"[.!?…]\s+\S", s)
    ):
        return False  # два предложения или новостной обрывок — не название
    if any(not (c.isalnum() or c.isspace() or c in _TITLE_ALLOWED_PUNCT) for c in s):
        return False
    words = _TITLE_WORD_RE.findall(s)
    alpha_words = [w for w in words if any(c.isalpha() for c in w)]
    if len(words) > 12 or not any(len(w) >= 3 for w in alpha_words):
        return False
    first_alpha = next((c for c in s if c.isalpha()), "")
    if first_alpha and first_alpha.islower():
        return False
    for word in alpha_words:
        if len(word) > 40:
            return False
        if len(word) > 6 and _TITLE_VERB_END_RE.search(word):
            return False
        for part in re.split(r"[-’']", word):
            if len(part) >= 4 and not part.isupper():
                if any(c.isupper() for c in part[1:]):
                    return False  # SlliSiiaSSSP, ITvr — случайный регистр OCR
                if not any(c.casefold() in _TITLE_VOWELS for c in part):
                    return False  # длинные бессмысленные согласные
    return True


def extract_title(text: str, max_scan: int = 12) -> str | None:
    """Первая похожая на заголовок строка документа (тема).

    Смотрим первые непустые строки: заголовок — короткая строка без маркеров
    страниц/колонтитулов/кодировок, не оглавление, не жанровый маркер, не
    обрыв предложения.  None — уверенного заголовка не нашлось, имя не меняем.
    """
    scanned = 0
    for ln in text.split("\n"):
        s = ln.strip()
        if not s:
            continue
        scanned += 1
        if scanned > max_scan:
            break
        if _MAIN_TITLE_BLOCK_RE.match(s):
            match = _TITLE_BLOCK_FIELD_RES["title"].search(s)
            if match and is_probable_title(match.group(1).strip()):
                return match.group(1).strip()
        if not 3 <= len(s) <= 120:
            continue
        if re.search(r"\b(?=[0-9a-f]*\d)(?=[0-9a-f]*[a-f])[0-9a-f]{8,}\b", s, re.IGNORECASE):
            continue  # технический хеш OCR/страницы — не печатное название
        if (
            _PAGE_MARK_RE.match(s)
            or _PAGE_DASH_RE.match(s)
            or re.match(r"^(?:страница|page)\s+[0-9a-f]{6,}$", s, re.IGNORECASE)
        ):
            continue
        if _UDK_HEADER_RE.match(s):
            continue
        if any(r.match(s) for r in _LEGAL_BOILERPLATE_RES):
            continue
        if _TOC_HEADING_RE.match(s) or _TOC_ENTRY_RE.match(s):
            continue
        if _ARTICLE_MARKER_RE.match(s) or _REFS_HEADING_RE.match(s):
            continue
        if _CHAPTER_START_RE.match(s) and len(_CHAPTER_START_RE.sub("", s).strip()) < 3:
            continue  # «Глава 1» без текста — не заголовок документа
        # «Название (стр. 1)», «Название — страница 3» — хвосты-ссылки на
        # страницы в заголовок не включаем.
        s = _TITLE_PAGE_TAIL_RE.sub("", s).strip(" .")
        if is_probable_title(s):
            return s
    return None


def sanitize_filename(title: str, limit: int = 120) -> str:
    """Заголовок -> безопасное имя файла без расширения."""
    name = _INVALID_FILENAME_CHARS_RE.sub("", title)
    name = re.sub(r"\s+", " ", name).strip(" .")
    if len(name) > limit:
        name = name[:limit].rstrip(" .")
    if _RESERVED_NAME_RE.match(name):
        name = f"_{name}"
    return name


def _flatten_line(s: str) -> str:
    s = _BASE64_DATAURI_RE.sub(" ", s).strip()  # встроенная картинка — не текст
    # Таблица: | a | b | -> "a  b". OCR часто ставит вертикальные
    # разделители только между ячейками, без внешних границ строки.
    if re.search(r"(?:^|\s)\|(?:\s|$)", s):
        cells = [c.strip() for c in s.strip("|").split("|")]
        cells = [c for c in cells if c and not re.fullmatch(r":?-+:?", c)]
        if cells:
            s = "  ".join(cells)
        else:
            return ""
    s = _HEADER_RE.sub(r"\1", s) if _HEADER_RE.match(s) else s
    s = _QUOTE_RE.sub("", s)
    s = re.sub(r"^\*\s+", "- ", s)
    s = _IMAGE_RE.sub(r"\1", s)
    s = _LINK_RE.sub(r"\1", s)
    s = _BOLD_RE.sub(lambda m: m.group(1) or m.group(2), s)
    s = _CODE_RE.sub(r"\1", s)
    s = _EM_STAR_RE.sub(r"\1", s)
    s = _EM_UNDER_RE.sub(r"\1", s)
    s = _NUM_LIST_RE.sub(r"\1. ", s)
    return html.unescape(s).strip()


def _looks_like_spaced_ocr_garbage(s: str) -> bool:
    """Строка преимущественно из одиночных букв/цифр: «М Е Ж...», «2 .1 0 9»."""
    if _LIST_START_RE.match(s):
        return False  # короткий нумерованный пункт — содержание, не OCR-мусор
    if len(s) < 7 or " " not in s:
        return False
    tokens = [t.strip(".,:;—–-_*()[]") for t in s.split()]
    tokens = [t for t in tokens if t]
    if len(tokens) < 4:
        return False
    singles = sum(len(t) == 1 and t.isalnum() for t in tokens)
    return singles >= 4 and singles / len(tokens) >= 0.45


def _strip_repeated_trailing_parentheticals(text: str) -> str:
    """Удалить повторённый обрывок подписи в самом конце документа.

    OCR иногда оставляет название кафедры из нескольких подписей отдельными
    одинаковыми абзацами после основного заключения. Одиночные скобки и
    повторы внутри содержания не трогаем.
    """
    paragraphs = [part.strip() for part in re.split(r"\n\s*\n", text.strip())]
    if len(paragraphs) < 3:
        return text
    tail = paragraphs[-1]
    if not (3 <= len(tail) <= 200 and tail.startswith("(") and tail.endswith(")") and "\n" not in tail):
        return text
    count = 0
    for part in reversed(paragraphs):
        if part != tail:
            break
        count += 1
    if count < 2 or count >= len(paragraphs):
        return text
    return "\n\n".join(paragraphs[:-count]).strip()


_THESIS_KIND_RE = re.compile(
    r"^(?:магистерская\s+диссертация|докторская\s+диссертация|"
    r"кандидатская\s+диссертация|научно-квалификационная\s+работа)$",
    re.IGNORECASE,
)


def reduce_standalone_title_page(text: str, title: str) -> str:
    """Оставить на отдельном титульном листе только вид работы и её название.

    Полные диссертации и документы без подтверждённого VLM названия не режем.
    Ограничение по размеру отличает один скан титула от начала большой книги.
    """
    if len(text) > 5000 or not title.strip():
        return text
    paragraphs = [part.strip() for part in re.split(r"\n\s*\n", text.strip()) if part.strip()]
    kinds = [
        line.strip() for part in paragraphs for line in part.splitlines()
        if _THESIS_KIND_RE.fullmatch(line.strip())
    ]
    if not kinds:
        return text
    normalize = lambda value: " ".join(value.split()).casefold()
    normalized_title = normalize(title)
    title_parts = [
        "\n".join(
            line for line in part.splitlines()
            if not _THESIS_KIND_RE.fullmatch(line.strip())
        ).strip()
        for part in paragraphs if normalized_title in normalize(part)
    ]
    if not title_parts:
        return text
    # OCR часто не ставит пустую строку между видом работы и её названием.
    # Поэтому вид ищем по отдельной строке, а печатное название — по абзацу.
    return "\n\n".join([kinds[0], title_parts[0]])


def ensure_title_in_text(text: str, title: str) -> str:
    """Keep a source-grounded printed title in the content-only TXT."""
    clean_title = to_plain_text(title).strip()
    if not clean_title:
        return text
    normalize = lambda value: " ".join(value.split()).casefold()
    if normalize(clean_title) in normalize(text):
        return text
    return f"{clean_title}\n\n{text}".strip()


def _to_plain_text_once(text: str) -> str:
    """Один проход приведения markdown/HTML-мусора к plain text."""
    if not text:
        return ""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"<br\s*/?>", "\n", text, flags=re.IGNORECASE)
    text = re.sub(r"</?(?:u|b|i|strong|em)(?:\s[^>]*)?>", "", text, flags=re.IGNORECASE)
    # Подсказки незаполненного бланка и пустые даты не являются содержанием.
    text = _FORM_FIELD_HINT_RE.sub("", text)
    text = _EMPTY_FORM_DATE_FRAGMENT_RE.sub("", text)
    text = _strip_repeated_running_headers(text)
    text = text.replace("\f", "\n")
    # Склейка перенесённых слов («Пери-\нод» -> «Период») — до построчной
    # обработки, иначе части слова пойдут разными строками.
    text = text.replace("\u00ad", "")
    text = _DEHYPHEN_RE.sub("", text)
    # VLM иногда заключает в **…** несколько строк; маркеры убираем до
    # построчной обработки, содержимое и переносы строк сохраняем.
    text = _MULTILINE_BOLD_RE.sub(r"\1", text)
    # HANDWRITTEN-обёртки: внутри текст, наружу его и выпускаем.
    text = _HANDWRITTEN_RE.sub(r"\1", text)
    # Image-аннотации и их оторванные технические суффиксы — без содержимого.
    text = _IMAGE_ANN_INLINE_RE.sub("", text)
    text = "\n".join(
        "" if _ORPHAN_IMAGE_SUFFIX_RE.match(line) else line
        for line in text.split("\n")
    )
    text = _BROKEN_FONT_TOKEN_RE.sub(" ", text)
    for pattern in _LEGAL_ANNOTATION_RES:
        text = pattern.sub(" ", text)
    text = _strip_service_requisites(text)
    text = _strip_admin_header_blocks(text)
    text = _strip_front_matter(text)
    # Removing a long header/front matter can move a signature block into the
    # real tail of the document, so repeat the same conservative tail pass.
    text = _strip_service_requisites(text)
    out: list[str] = []
    in_code_fence = False
    skip_revision_number = False
    head_lines = 0  # содержательные строки сверху (УДК и титульная шапка)
    has_technical_stamp = bool(_TECHNICAL_STAMP_TABLE_RE.search(text))
    for raw in text.split("\n"):
        s = raw.strip()
        if skip_revision_number:
            if not s:
                continue
            if _LEGAL_REVISION_NUMBER_RE.fullmatch(_flatten_line(s)):
                skip_revision_number = False
                continue  # перенесённый на новую строку номер редакционного акта
            skip_revision_number = False
        if s.startswith("```"):
            in_code_fence = not in_code_fence
            continue  # сами ограждения кода выбрасываем, содержимое оставляем
        if not s:
            out.append("")
            continue
        if _UNFILLED_FORM_LINE_RE.search(s):
            continue  # незаполненное поле бланка, а не содержание документа
        if _COMMENT_LINE_RE.match(s):
            continue
        if _IMAGE_ANN_LINE_RE.match(s):
            continue
        semantic = _flatten_line(s)
        if not in_code_fence and head_lines < 30 and _TECHNICAL_TITLE_INFO_RE.match(semantic):
            continue
        if not in_code_fence and (head_lines < 30 or has_technical_stamp) and _TECHNICAL_DOCUMENT_METADATA_RE.match(semantic):
            continue
        if has_technical_stamp and head_lines < 30 and re.fullmatch(r"[A-ZА-ЯЁ]", semantic):
            continue  # значение «Литера» из разобранной таблицы технического штампа
        if not in_code_fence and (head_lines < 30 or has_technical_stamp) and _TECHNICAL_TITLE_STAMP_RE.match(semantic):
            continue
        if not in_code_fence and head_lines < 30 and _MAIN_TITLE_BLOCK_RE.match(semantic):
            title_parts = [
                match.group(1).strip()
                for pattern in _TITLE_BLOCK_FIELD_RES.values()
                if (match := pattern.search(semantic)) and match.group(1).strip()
            ]
            if title_parts:
                out.append(title_parts[0])
                if len(title_parts) > 1:
                    out.extend(["", title_parts[1]])
                head_lines += len(title_parts)
                continue
        if not in_code_fence and _looks_like_spaced_ocr_garbage(semantic):
            continue  # «ГО СТ 2 .1 0 9», «М Е Ж Г О С У Д...»
        if not in_code_fence and head_lines < 30 and (
            _COVER_BOILERPLATE_RE.match(semantic)
            or _STANDARD_CODE_LINE_RE.fullmatch(semantic)
            or _ADMIN_METADATA_RE.match(semantic)
            or _PERIODICAL_HEADER_RE.match(semantic)
        ):
            continue  # реквизиты стандарта, ведомства или журнала в шапке
        if not in_code_fence and head_lines < 15 and _UDK_HEADER_RE.match(semantic):
            continue  # «УДК 338.245», «ГРНТИ ...», «ББК ...» — только в шапке
        if not in_code_fence and head_lines < 15 and _NEWSPAPER_HEAD_FRAGMENT_RE.fullmatch(semantic):
            continue  # разорванные месяц и год в газетной шапке
        if not in_code_fence and _PAGE_MARK_RE.match(semantic):
            continue  # «Страница 5 из 12», «Стр. 3»
        if not in_code_fence and _BASE64_BLOB_LINE_RE.match(semantic):
            continue  # base64-вложение (картинка/шрифт), снятое слоем как текст
        if not in_code_fence and _PAGE_DASH_RE.match(semantic):
            continue  # «— 12 —»
        if not in_code_fence and _PAGE_NUMBER_RE.fullmatch(semantic):
            continue  # отдельная цифра в колонтитуле — номер страницы
        if not in_code_fence and _NEWSPAPER_IMPRINT_RE.match(semantic):
            continue  # газетный колонтитул, контакты и выходные данные
        if not in_code_fence and head_lines < 30 and _WEEKDAY_HEADER_RE.fullmatch(semantic):
            continue  # день недели в газетной шапке, не заголовок публикации
        if not in_code_fence and _TABLE_HR_RE.match(s) and "-" in s:
            continue
        if in_code_fence:
            out.append(html.unescape(raw.rstrip()))
            continue
        flat = semantic
        # Правовые пометки нередко выделены *курсивом*. Сначала снимаем
        # разметку, затем распознаём и удаляем служебную строку целиком.
        if _LEGAL_REVISION_LINE_RE.match(flat):
            skip_revision_number = True
            continue  # редакционная пометка правовой БД, не текст закона
        if any(r.match(flat) for r in _LEGAL_BOILERPLATE_RES):
            continue  # шапки КонсультантПлюс/Гарант
        if re.fullmatch(r"[*_`]+", flat):
            continue  # orphaned emphasis left after removing a service link
        out.append(flat if flat else "")
        head_lines += 1
    # Схлопываем серии пустых строк до одной, режем края.
    collapsed: list[str] = []
    blank = False
    for ln in out:
        if ln:
            collapsed.append(ln)
            blank = False
        elif not blank:
            collapsed.append("")
            blank = True
    text = "\n".join(collapsed).strip("\n")
    # Оглавления — не содержание, вырезаем блоки целиком.
    text = strip_toc(text)
    # Список литературы/источников в конце — тоже не основной текст.
    text = strip_references(text)
    # Склейка разорванных колонкой строк в абзацы.
    reflowed = _reflow(text.split("\n"))
    # OCR may split a signature role and its parenthetical across lines; the
    # pieces become recognizable only after paragraph reflow.
    reflowed = _strip_service_requisites("\n".join(reflowed)).split("\n")
    # Схлопываем серии пустых строк до одной, режем края.
    final: list[str] = []
    blank = False
    for ln in reflowed:
        if ln:
            final.append(ln)
            blank = False
        elif not blank:
            final.append("")
            blank = True
    return _strip_repeated_trailing_parentheticals("\n".join(final).strip("\n"))


def to_plain_text(text: str) -> str:
    """Нормализовать текст повторно, пока не проявятся скрытые OCR-формы.

    Первый reflow может склеить разрозненные символы в длинное пустое поле
    либо обнажить подписную строку. Второй проход удаляет такой результат;
    ограничение двумя проходами исключает рекурсию и нестабильные циклы.
    """
    return _to_plain_text_once(_to_plain_text_once(text))


def _first_nonempty_line(text: str) -> str:
    for ln in text.split("\n"):
        if ln.strip():
            return ln.strip()
    return ""


def plan_merge(parts: list[str]) -> bool:
    """Решить, нужно ли объединять части разбитого документа в один файл.

    Разбивка на ``_2``, ``_3`` ... правильна только для газет и сборников
    статей/рассказов.  Книга, расколотая на главы (из-за эвристики
    коллекций), должна лежать одним файлом.

    Правила:
    * у двух и более частей первая строка — маркер жанра (Рассказ, Статья,
      Очерк...) -> это сборник, НЕ объединяем;
    * 4+ частей подряд без единого жанрового маркера -> книга, расколотая
      на куски (практикумы/учебники «..._1»-«..._N»), объединяем ВСЕ;
    * большинство частей начинается с «Глава/Часть/...» -> это одна книга,
      объединяем;
    * иначе: длинные сплошные тексты -> книга (объединяем), короткие
      самостоятельные куски -> оставляем как есть.
    """
    texts = [p.strip() for p in parts if p and p.strip()]
    if len(texts) < 2:
        return False
    starts = [_first_nonempty_line(t) for t in texts[1:]]
    starts = [s for s in starts if s]
    if not starts:
        return True
    genre = sum(1 for s in starts if _ARTICLE_MARKER_RE.match(s))
    if genre >= 2:
        return False  # сборник статей/рассказов
    if len(texts) >= 4 and genre == 0:
        return True  # _1.._N без маркеров жанра — одна книга, склеить все
    chapter = sum(1 for s in starts if _CHAPTER_START_RE.match(s))
    if chapter >= max(1, round(0.5 * len(starts))):
        return True  # книга с главами
    avg = sum(len(t) for t in texts) // len(texts)
    return avg > 1500


def merge_parts(parts: list[str]) -> str:
    """Склеить части в один текст (части уже в порядке следования)."""
    texts = [p.strip() for p in parts if p and p.strip()]
    return "\n\n".join(texts)
