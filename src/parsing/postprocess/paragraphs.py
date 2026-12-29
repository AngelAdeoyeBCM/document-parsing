"""Relabel the footnotes and page furniture Docling's layout model calls text, then rejoin split paragraphs.

Docling joins a paragraph split across pages or columns with one rule (``reading_order_rb.predict_merges``): a text
ending in a lowercase letter, comma or hyphen takes the next text on another page or to its right, whatever its first
letter. Chart sources, analyst contact lines and running headers labelled text are joined to body paragraphs and,
sitting between the two halves of a paragraph, stop the real join. ``ParagraphRepair`` undoes Docling's joins,
relabels those lines by their wording and joins again only when the next text starts lowercase.
"""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from dataclasses import replace

from docling_core.types.doc import (
    ContentLayer,
    DocItem,
    DocItemLabel,
    DoclingDocument,
    PictureItem,
    ProvenanceItem,
    TextItem,
)

from ..core import ParsedDocument
from .base import DocumentProcessor, ProcessResult

_SOURCE = re.compile(r'\s*(?:[*\u2020\u2021]\s*)?(?:sources?|notes?)\s*[:\uff1a.\-\u2013\u2014]', re.IGNORECASE)
_CONTACT = re.compile(r'[\w.+-]+@[\w-]+\.[\w.]+|\(\d{1,3}-\d{1,3}\)\s*\d|\+\d[\d\s().-]{7,}\d')
_DOCUMENT_ID = re.compile(r'\b[0-9a-f]{32}\b')  # e.g. the reader ID Goldman Sachs stamps on every page
_DATE = re.compile(r'\s*(?:\d{1,2}\s+[A-Z][a-z]+\s+\d{4}|[A-Z][a-z]+\s+\d{1,2},\s+\d{4})\s*')
CONTACT_MAX_WORDS = 40
REPEATED_PAGES = 3
REPEATED_MIN_LETTERS = 12  # a shorter line counts as running only when on half the pages or more
SHORT_REPEATED_MIN_LETTERS = 4
MIN_FIRST_WORDS = 4  # a chart tick or label ('25', '90d') is not the start of a paragraph
MAX_ASIDES = 4
_CLOSED = re.compile(r'[.!?:;]["\'\u201d\u2019)\]]*$')
_ABBREVIATION = re.compile(r'(?:\b(?:[A-Za-z]\.){2,}|\b(?:e\.g|i\.e|etc|vs|incl|approx|cf)\.)$')
_TOKEN_BEFORE_HYPHEN = re.compile(r'(\w+)-$')
# Read past these between two halves of a paragraph, as Docling does.
_PASSED_OVER = frozenset(
    {
        DocItemLabel.CAPTION,
        DocItemLabel.CHART,
        DocItemLabel.FOOTNOTE,
        DocItemLabel.PAGE_FOOTER,
        DocItemLabel.PAGE_HEADER,
        DocItemLabel.PICTURE,
        DocItemLabel.TABLE,
    }
)
_OPENERS = frozenset({DocItemLabel.TEXT, DocItemLabel.LIST_ITEM})


class ParagraphRepair(DocumentProcessor):
    """Splits Docling's joined paragraphs, relabels footnotes and furniture (``relabel``) and rejoins paragraphs."""

    name = 'paragraph_repair'

    def __init__(self, relabel: bool = True) -> None:
        self.relabel = relabel

    def process(self, parsed: ParsedDocument) -> ProcessResult:
        doc = parsed.document.model_copy(deep=True)
        notes: dict[str, object] = {'docling_joins_undone': _split_joined(doc)}
        if self.relabel:
            notes['relabelled'] = dict(_relabel(doc))
        notes['joined'] = dict(_join_paragraphs(doc))
        return ProcessResult(replace(parsed, document=doc), notes)


def _split_joined(doc: DoclingDocument) -> int:
    """Turn every text Docling joined back into one item per part, in place; returns the joins undone."""
    undone = 0
    for item in list(doc.texts):
        if item.label != DocItemLabel.TEXT or len(item.prov) < 2:
            continue
        parts = _parts(item)
        if parts is None:
            continue
        (first, _), *rest = parts
        item.text = item.orig = first
        item.prov = [item.prov[0].model_copy(update={'charspan': (0, len(first))})]
        previous = item
        for text, prov in rest:
            previous = doc.insert_text(
                sibling=previous,
                label=DocItemLabel.TEXT,
                text=text,
                prov=prov.model_copy(update={'charspan': (0, len(text))}),
                content_layer=item.content_layer,
                formatting=item.formatting,
            )
            undone += 1
    return undone


def _parts(item: TextItem) -> list[tuple[str, ProvenanceItem]] | None:
    """The texts Docling joined, with their provenance; None if the charspans do not fit the text.

    Docling records a part's charspan before joining it, one past the space it adds. A hyphenated word it rejoins
    drops the hyphen, so the part starts two characters earlier; a hyphen kept in the word ('COVID-' 'related'), one.
    """
    text, start, bounds = item.text, 0, []
    for prov in item.prov[1:]:
        following = prov.charspan[0]
        if not 2 <= following <= len(text):
            return None
        if text[following - 1] == ' ':
            end, hyphen = following - 1, False
        elif text[following - 2] == '-':
            following -= 1
            end, hyphen = following, False
        else:
            following -= 2
            end, hyphen = following, True
        bounds.append((start, end, hyphen))
        start = following
    bounds.append((start, len(text), False))
    parts = [
        (text[start:end] + ('-' if hyphen else ''), prov)
        for (start, end, hyphen), prov in zip(bounds, item.prov, strict=True)
    ]
    return parts if all(part.strip() for part, _ in parts) else None


def _relabel(doc: DoclingDocument) -> Counter[str]:
    """Label chart sources and notes as footnotes, and contact lines, reader IDs, dates and running lines as furniture.

    Contact lines and dates on the first page stay text: there they are the authors and the publication date, which
    the gold keeps in the body.
    """
    first = min(doc.pages, default=1)
    half = len(doc.pages) / 2
    texts = [
        item
        for item in doc.texts
        if item.label == DocItemLabel.TEXT
        and item.content_layer == ContentLayer.BODY
        and item.prov
        and not _in_picture(doc, item)
    ]
    pages: dict[str, set[int]] = defaultdict(set)
    for item in texts:
        if len(key := _letters(item.text)) >= SHORT_REPEATED_MIN_LETTERS:
            pages[key].add(item.prov[0].page_no)
    counts: Counter[str] = Counter()
    for item in texts:
        page = item.prov[0].page_no
        if _SOURCE.match(item.text):
            item.label = DocItemLabel.FOOTNOTE
            counts['footnote: source or note'] += 1
            continue
        if _DOCUMENT_ID.search(item.text):
            reason = 'document id'
        elif page == first:
            continue
        elif len(item.text.split()) <= CONTACT_MAX_WORDS and _CONTACT.search(item.text):
            reason = 'contact'
        elif _DATE.fullmatch(item.text):
            reason = 'date'
        elif _running(key := _letters(item.text), len(pages.get(key, ())), half):
            reason = 'repeated'
        else:
            continue
        item.label = _furniture_label(doc, item)
        item.content_layer = ContentLayer.FURNITURE
        counts[f'furniture: {reason}'] += 1
    return counts


def _running(key: str, pages: int, half: float) -> bool:
    """Whether a line whose letters are ``key``, found on ``pages`` pages, is a running header or footer."""
    if pages < REPEATED_PAGES or len(key) < SHORT_REPEATED_MIN_LETTERS:
        return False
    return len(key) >= REPEATED_MIN_LETTERS or pages >= half


def _join_paragraphs(doc: DoclingDocument) -> Counter[str]:
    """Join each text to the text that continues it on the next page, in the next column or past a figure."""
    items = [
        item
        for item, _ in doc.iterate_items(included_content_layers={ContentLayer.BODY}, traverse_pictures=False)
        if isinstance(item, DocItem) and item.prov
    ]
    counts: Counter[str] = Counter()
    absorbed: set[int] = set()
    for start, first in enumerate(items):
        if start in absorbed or first.label not in _OPENERS or not isinstance(first, TextItem):
            continue
        position = start
        while (found := _next_part(items, position, first, absorbed)) is not None:
            position, kind = found
            _append(first, items[position])  # type: ignore[arg-type]
            absorbed.add(position)
            counts[kind] += 1
    if absorbed:
        doc.delete_items(node_items=[items[index] for index in sorted(absorbed)])
    return counts


def _next_part(items: list[DocItem], after: int, first: TextItem, absorbed: set[int]) -> tuple[int, str] | None:
    """The index of the item after ``after`` that continues ``first``, and how; None if there is none.

    Reads past figures, tables, captions, footnotes and furniture, and, for a part on a later page, past up to
    ``MAX_ASIDES`` finished texts or headings left on the page of ``first`` (a sidebar read after the main column).
    """
    gap, asides = False, 0
    for index in range(after + 1, len(items)):
        if index in absorbed:
            continue
        item = items[index]
        if item.label in _PASSED_OVER:
            gap = True
            continue
        kind = _continuation(first, item, gap)
        if kind is not None and (not asides or kind == 'page'):
            return index, kind
        if asides < MAX_ASIDES and _aside(first, item):
            asides += 1
            continue
        return None
    return None


def _aside(first: TextItem, item: DocItem) -> bool:
    """Whether ``item`` is a heading or a finished text on the page where ``first`` breaks off."""
    if item.prov[0].page_no != first.prov[-1].page_no:
        return False
    if item.label == DocItemLabel.SECTION_HEADER:
        return True
    return item.label in _OPENERS and isinstance(item, TextItem) and _finished(item.text.rstrip())


def _finished(text: str) -> bool:
    return bool(_CLOSED.search(text)) and not _ABBREVIATION.search(text)


def _continuation(first: TextItem, second: DocItem, gap: bool) -> str | None:
    """How ``second`` continues ``first`` ('page', 'column' or 'past figure'), or None if it does not."""
    if second.label != DocItemLabel.TEXT or not isinstance(second, TextItem):
        return None
    left, right = first.text.rstrip(), second.text.lstrip()
    if not left or not right or len(first.text.split()) < MIN_FIRST_WORDS:
        return None
    if _finished(left):
        return None
    if not (right[0].islower() or (left.endswith(',') and right[0].isalpha())):
        return None
    above, below = first.prov[-1], second.prov[0]
    if below.page_no > above.page_no:
        return 'page'
    if below.page_no < above.page_no:
        return None
    if below.bbox.l >= above.bbox.r - 1:
        return 'column'
    return 'past figure' if gap else None


def _append(first: TextItem, second: TextItem) -> None:
    """Append ``second`` to ``first``, rejoining a word hyphenated across the break as Docling does."""
    right = second.text.lstrip()
    first.text, start = _joined(first.text.rstrip(), right)
    first.orig = _joined(first.orig.rstrip(), second.orig.lstrip())[0]
    last = first.prov[-1]
    first.prov[-1] = last.model_copy(update={'charspan': (last.charspan[0], min(last.charspan[1], start))})
    first.prov.append(second.prov[0].model_copy(update={'charspan': (start, start + len(right))}))
    if first.hyperlink != second.hyperlink:
        first.hyperlink = None


def _joined(left: str, right: str) -> tuple[str, int]:
    """``left`` followed by ``right`` and where ``right`` starts in it."""
    token = _TOKEN_BEFORE_HYPHEN.search(left)
    in_word = token is not None and (
        len(token[1]) == 1 or right[:1].isdigit() or (token[1][-1].isupper() and right[:1].islower())
    )
    if left.endswith('\u00ad') or (left.endswith('-') and not in_word and right[:1].islower()):
        left = left[:-1]
    elif not in_word:
        left += ' '
    return left + right, len(left)


def _furniture_label(doc: DoclingDocument, item: TextItem) -> DocItemLabel:
    """Page header in the top half of the page, page footer in the bottom half."""
    prov = item.prov[0]
    height = doc.pages[prov.page_no].size.height
    box = prov.bbox.to_top_left_origin(height)
    return DocItemLabel.PAGE_HEADER if (box.t + box.b) / 2 < height / 2 else DocItemLabel.PAGE_FOOTER


def _in_picture(doc: DoclingDocument, item: DocItem) -> bool:
    parent = item.parent
    while parent is not None:
        node = parent.resolve(doc)
        if isinstance(node, PictureItem):
            return True
        parent = node.parent
    return False


def _letters(text: str) -> str:
    """Letters only, lower-cased: a running line matches across pages whose dates and page numbers differ."""
    return re.sub(r'[^a-z]', '', text.lower())
