"""How consistent the annotations are, per template (bank and series): ``annotation audit``.

It reads the last pull (``cvat_annotations/zips/cvat_pull.zip``), optionally revises it in memory first (``--revise``,
as ``push`` would, without CVAT), and writes ``cvat/audit.txt``: one row per template, then the pages to fix by hand.
Run it before and after a push. Every column should fall to zero but the picture types:

- ``order``: pages with no reading-order line or two (``collect`` drops their document)
- ``off``: boxes off the reading order, but for watermarks, BACKGROUND boxes and pictures inside a chart or table
- ``txt/F``: boxes in the FURNITURE layer that are not a page header, footer or picture: no layout model outputs them
- ``mixed``: texts repeated on three or more pages of a document under more than one label or layer
- ``loose``: text boxes with more than LOOSE points of blank around their PDF characters on some side
- ``split``: pairs of page header, footer, footnote or text boxes stacked like the lines of one paragraph
- ``unlinked``: footnotes linked to no chart or table
"""

from __future__ import annotations

import collections
import re
import zipfile
from collections import Counter
from collections.abc import Sequence
from pathlib import Path
from xml.etree import ElementTree

from .corrections import POINT_SLACK, Box, read_page
from .cvat import PULLED, _document, _page
from .revisions import Revision, Sheet, _attribute, _off_by_design, read_lines
from .workspace import Workspace

LOOSE = 3.0  # points of blank around a text box's characters
TEXTS = frozenset({'text', 'section_header', 'caption', 'footnote', 'page_header', 'page_footer', 'list_item', 'title'})
STACKED = frozenset({'page_header', 'page_footer', 'footnote', 'text'})  # captions and list items stack by design
REPEATED = 3  # pages
COLUMNS = ('pages', 'order', 'off', 'txt/F', 'mixed', 'loose', 'split', 'unlinked', 'CHART', 'INFOG', 'OTHER', 'LOGO')


def template(source: str) -> str:
    """The bank and series of a source PDF's file name: 'JPM_FX Markets Weekly - Heavy metal.pdf' is 'JPM FX Markets
    Weekly'; the unprefixed BNP Paribas notes are named by their kind ('..._Trade_Idea--906084.pdf')."""
    name = Path(source).name
    if found := re.match(r'(?:\d{4}-\d\d-\d\d )?(JPM|GS|MS|Citi|UBS|BofA|DB|BC)_(.+?)(?: - |\.pdf)', name):
        return f'{found[1]} {found[2]}'
    if found := re.search(r'(Trade_Idea|Desknote|Presentation|Sunday_Tea_with_BNP_Paribas)--\d+\.pdf$', name):
        return 'BNPP ' + found[1].replace('_', ' ')
    return 'unknown'


def load(workspace: Workspace, revisions: Sequence[Revision] = ()) -> tuple[list[Sheet], Counter[str]]:
    """The last pull's pages, in document and page order, revised in memory by ``revisions`` in turn, and how many of
    each change the revisions made."""
    root = ElementTree.fromstring(zipfile.ZipFile(workspace.zips / PULLED).read('annotations.xml'))
    images = {path.name: path for path in (workspace.cvat / 'cvat_tasks').glob('task_*/*')}
    pdfs: dict[str, object] = {}
    sheets = [
        Sheet(*read_page(image, workspace.cvat, pdfs), images.get(Path(image.get('name', '')).name))
        for image in root.iter('image')
    ]
    sheets.sort(key=lambda sheet: (_document(_name(sheet)), _page(_name(sheet))))
    documents: dict[str, list[Sheet]] = collections.defaultdict(list)
    for sheet in sheets:
        documents[_document(_name(sheet))].append(sheet)
    changes: Counter[str] = Counter()
    for revise in revisions:
        for pages in documents.values():
            for sheet in pages:
                changes += revise(sheet, pages)
    return sheets, changes


def audit(workspace: Workspace, sheets: list[Sheet]) -> tuple[dict[str, Counter[str]], list[str]]:
    """Each template's counts (COLUMNS), and the pages to fix by hand."""
    names = {document['truncated_hash']: document['source'] for document in workspace.documents().values()}
    rows: dict[str, Counter[str]] = collections.defaultdict(Counter)
    todo = []
    repeats: dict[tuple[str, str], list[tuple[int, Box]]] = collections.defaultdict(list)
    for sheet in sheets:
        page, name = sheet.page, _name(sheet)
        row = rows[template(names.get(_document(name), ''))]
        row['pages'] += 1
        lines = read_lines(page)
        orders = [boxes for line, boxes in lines if line.get('label') == 'reading_order']
        linked = {box for line, boxes in lines if line.get('label') == 'to_footnote' for box in boxes}
        if len(orders) != 1:
            row['order'] += 1
            todo.append(f'{name}: {len(orders)} reading-order lines')
        off = [box for box in page.boxes if orders and box not in orders[0] and not _off_by_design(page, box)]
        row['off'] += len(off)
        todo += [f'{name}: {box.label} off the reading order at {_at(box)}' for box in off]
        row['txt/F'] += sum(
            box.layer == 'FURNITURE' and box.label not in ('page_header', 'page_footer', 'picture')
            for box in page.boxes
        )
        inks = {box: ink for box in page.boxes if box.label in TEXTS and (ink := _ink(sheet, box))}
        row['loose'] += sum(
            max(i[0] - b.rect[0], i[1] - b.rect[1], b.rect[2] - i[2], b.rect[3] - i[3]) > LOOSE * sheet.text.sx
            for b, (i, _) in inks.items()
        )
        row['split'] += sum(_stacked(a, b, inks) for a in inks for b in inks if a is not b)
        row['unlinked'] += sum(
            box.label == 'footnote' and box.layer == 'BODY' and box not in linked for box in page.boxes
        )
        for box in page.boxes:
            if box.label == 'picture':
                row[{'INFOGRAPHIC': 'INFOG'}.get(kind := _attribute(box, 'type') or 'OTHER', kind)] += 1
            if (text := re.sub(r'[\d\W_]+', '', box.text.lower())[:50]) and len(text) >= 6:
                repeats[(_document(name), text)].append((_page(name), box))
    for (document, _), found in repeats.items():
        if len({number for number, _ in found}) >= REPEATED and len({(box.label, box.layer) for _, box in found}) > 1:
            rows[template(names.get(document, ''))]['mixed'] += 1
    return dict(sorted(rows.items())), todo


def report(rows: dict[str, Counter[str]], todo: list[str]) -> str:
    width = max(map(len, rows), default=8)
    lines = [f'{"template":<{width}} ' + ' '.join(f'{column:>8}' for column in COLUMNS)]
    lines += [f'{name:<{width}} ' + ' '.join(f'{row[column]:>8}' for column in COLUMNS) for name, row in rows.items()]
    total = sum(rows.values(), Counter())
    lines.append(f'{"all":<{width}} ' + ' '.join(f'{total[column]:>8}' for column in COLUMNS))
    return '\n'.join([*lines, '', 'To fix by hand:', *todo]) + '\n'


def _name(sheet: Sheet) -> str:
    return Path(sheet.page.name).name


def _at(box: Box) -> str:
    return '({:.0f}, {:.0f})'.format(*box.rect[:2])


Ink = tuple[tuple[float, float, float, float], float]  # a box's PDF characters' extent, and their median height


def _ink(sheet: Sheet, box: Box) -> Ink | None:
    chars = [rect for char, rect in sheet.text.chars_in(box.rect) if char.strip()]
    if not chars:
        return None
    heights = sorted(r[3] - r[1] for r in chars)
    extent = (min(r[0] for r in chars), min(r[1] for r in chars), max(r[2] for r in chars), max(r[3] for r in chars))
    return extent, heights[len(heights) // 2]


def _stacked(upper: Box, lower: Box, inks: dict[Box, Ink]) -> bool:
    """Whether ``lower`` reads as the next line of ``upper``'s paragraph: same label and layer, its text left-aligned
    with ``upper``'s and under it by less than half a line."""
    if upper.label != lower.label or upper.label not in STACKED or upper.layer != lower.layer:
        return False
    (a, line), (b, _) = inks[upper], inks[lower]
    return -POINT_SLACK <= b[1] - a[3] <= 0.5 * line and abs(a[0] - b[0]) <= POINT_SLACK
