"""The spec's strata file (``doc_id,page,tags``): a few tags per document and per gold page, from data at hand.

Document tags (blank page: every page of the document):
- ``density_<band>``, ``imagery_<band>``: the dataset's sampling strata (``documents.json``).
- ``garbled_text``: documents a scored run (the pypdf reference, B0) flags as garbled (``extracted.garbled_doc_pages``);
  ``clean_text``: the rest, so every comparison is also shown without the documents whose text a parser breaks.
Page tags, on gold pages, from the gold labels:
- ``tables``, ``footnotes``: the page holds at least one such box.
- ``chart_text``: pictures on the page hold ``CHART_WORDS`` words or more (axis labels, legends, data labels), the
  text pypdf reads into the body; most pages have some picture, often a logo, so a picture alone says little.
- ``multi_column``: two text boxes side by side (columns, or a sidebar beside the body) sharing at least
  ``COLUMN_OVERLAP`` of the page height, where reading order can go wrong.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from itertools import combinations
from pathlib import Path
from typing import Any

from docling_core.types.doc import BoundingBox, ContentLayer, DocItem, DoclingDocument

from evaluation.metrics import words
from evaluation.score import as_number
from parsing.core import PICTURE_TEXT, serialize_elements

from .results import CLEAN_STRATUM

PAGE_TAGS = {'table': 'tables', 'footnote': 'footnotes'}
COLUMN_LABELS = {'text', 'list_item', 'section_header'}
CHART_WORDS = 20
COLUMN_OVERLAP = 0.05


def strata_rows(
    documents: Mapping[str, Mapping[str, Any]],
    gold: Mapping[str, DoclingDocument],
    run_pages: Iterable[Iterable[Mapping[str, str]]],
) -> list[dict[str, object]]:
    """``documents`` and ``gold`` keyed by hash_id (``Dataset.documents``, ``load_gold``); ``run_pages`` are scored
    runs' ``pages.csv`` rows."""
    garbled = {
        row['doc_id'] for pages in run_pages for row in pages if as_number(row.get('extracted.garbled_doc_pages'))
    }
    rows: list[dict[str, object]] = []
    for hash_id, document in documents.items():
        doc_id, stratum = Path(document['source']).stem, document['stratum']
        tags = [f'density_{stratum["density"]}', f'imagery_{stratum["imagery"]}']
        tags.append('garbled_text' if doc_id in garbled else CLEAN_STRATUM)
        rows.append({'doc_id': doc_id, 'page': '', 'tags': ' '.join(tags)})
        if hash_id in gold:
            for page, found in sorted(page_tags(gold[hash_id]).items()):
                if found:
                    rows.append({'doc_id': doc_id, 'page': page, 'tags': ' '.join(sorted(found))})
    return rows


def page_tags(doc: DoclingDocument) -> dict[int, set[str]]:
    """Tags of each page of a gold document (see the module docstring)."""
    pictures = serialize_elements(doc).get(PICTURE_TEXT, {})
    tags = {page: {'chart_text'} if len(words(pictures.get(page, ''))) >= CHART_WORDS else set() for page in doc.pages}
    columns: dict[int, list[BoundingBox]] = {}
    for item, _ in doc.iterate_items(included_content_layers=set(ContentLayer)):
        if not isinstance(item, DocItem):
            continue
        label = item.label.value
        for prov in item.prov:
            if label in PAGE_TAGS:
                tags.setdefault(prov.page_no, set()).add(PAGE_TAGS[label])
            if label in COLUMN_LABELS and prov.page_no in doc.pages:
                size = doc.pages[prov.page_no].size
                columns.setdefault(prov.page_no, []).append(prov.bbox.to_top_left_origin(size.height).normalized(size))
    for page, boxes in columns.items():
        if any(_side_by_side(a, b) for a, b in combinations(boxes, 2)):
            tags[page].add('multi_column')
    return tags


def _side_by_side(a: BoundingBox, b: BoundingBox) -> bool:
    """Boxes on a unit page, top-left origin: apart horizontally, overlapping vertically."""
    return (a.r <= b.l or b.r <= a.l) and min(a.b, b.b) - max(a.t, b.t) >= COLUMN_OVERLAP
