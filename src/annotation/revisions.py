"""Systematic corrections of the annotations already in CVAT: ``annotation push``.

A revision is a function of one page (a ``Sheet``: its annotations as a ``corrections.Page``, its PDF text layer and
its image) and of the pages of its document. It changes the page in place and returns how many of each change it
made, nothing when there was nothing to change, so running it twice changes nothing more. A revision that moves,
merges, splits or deletes boxes reads the page's lines first (``read_lines``) and redraws them after
(``write_lines``), so the reading order and the caption and footnote links follow the boxes. Add it to REVISIONS,
then

  annotation push --revise <name>           exports every task and lists the pages it would change
  annotation push --revise <name> --apply   and replaces those tasks' annotations in CVAT

``--tasks`` limits it to some CVAT tasks; ``--documents`` to some documents' pages, named as ``annotation where``
takes them (gold visualizations, hashes or prefixes), e.g. the ones whose errors the visualizer showed.

Each task is exported whole, open jobs included, revised and imported back; the import replaces all of the task's
annotations, so edits made in CVAT while it runs are lost. Before importing, the task's export is saved to
``cvat_annotations/backups/<task>_<time>.xml``; to undo, import that file into the task in CVAT (Actions, Upload
annotations, CVAT 1.1). Jobs keep their state, so revised pages of completed jobs come in with the next pull.
Once the revisions are final, ``annotation clean-backups`` deletes the backups (``--keep-latest``: all but each task's
most recent).

The revisions in REVISIONS, in the order ``--revise all`` runs them, keep these conventions:

- watermarks: boxes starting 'This document is being provided...', 'Provided for / For the exclusive use of...',
  'Prepared for...' or 'Downloaded by...' are page footers in the FURNITURE layer, off the reading order;
- duplicate-boxes: of a picture and a table drawn on the same spot, the one on no line (reading order or link) is
  deleted; whether the other is a chart or a table is checked by hand;
- empty-headers: a page header or footer with no text (at most a stray letter, as under Morgan Stanley's logo) is a
  FURNITURE picture of type LOGO;
- brand-marks: a box in the top or bottom margin at the same place on at least three pages of a document, most of
  them pictures (a bank's logo), is a FURNITURE picture of type LOGO on every page;
- figure-types: a body picture linked to a caption or footnote, or under the caption of a chart, is a CHART;
- non-figure-pictures: any other body picture that is not a CHART or INFOGRAPHIC goes to FURNITURE, as a LOGO if
  it is one, else OTHER;
- split-charts: a chart box over several charts side by side, with blank gutters between them, becomes one box per
  chart (before chart-titles, so that a title shared by both does not bridge the gutter);
- chart-titles: a chart's own title or subtitle (a caption inside its box, or just above it and over no other chart
  or table), under the figure's 'Exhibit N' caption, is part of the picture, not a caption: it is context for
  reading the chart; a title shared by several panels, and a table's subtitle, stay captions;
- tight-pictures: a chart's box fits its ink: titles, axes, labels and legends, nothing else;
- panel-subcaptions: a title under an 'Exhibit N' caption spanning a row of two or more panels (charts or tables)
  directly below it is a caption linked from those panels only, not from another row's;
- figure-links: every chart and table is linked to its figure's caption (the 'Exhibit N' one above it, through any
  subtitles and subcaptions, with nothing but charts and tables between) and footnotes, as docling-eval keeps a
  caption only on the first chart linked to it; a chart with its own footnote in its column links to that one only;
- column-links: a link from a chart to the caption or footnote of the column beside it goes, where the chart has
  one of its own;
- header-paragraphs: stacked lines of one page-header block, and an author's name with their contact lines, are one
  box, in the first one's place in the reading order;
- margin-logos: a logo in the page margin is on the reading order, after what is left of it on its line;
- link-order: the caption and footnote links come in the reading order of their captions and footnotes (then of
  their charts), as docling-eval takes linked captions off the reading order and adds them under their chart in
  the order of their links: an 'Exhibit N' caption then its subtitle, and a caption on two charts on the first;
- section-levels: section headers get levels from their font size (and boldness) across the document, largest 1.

Pictures inside a table are the table's content, and left alone.
"""

from __future__ import annotations

import copy
import functools
import logging
import re
import tempfile
import time
import zipfile
from collections import Counter
from collections.abc import Callable, Collection, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from xml.etree import ElementTree
from xml.etree.ElementTree import Element

from .corrections import (
    BOTTOM_MARGIN,
    CAPTION,
    CONTACT,
    POINT_SLACK,
    SUBTITLES,
    TOP_MARGIN,
    Box,
    Page,
    TextPage,
    _add_link,
    _area,
    _inside,
    _point_on,
    _points,
    _reaches,
    read_page,
)
from .cvat import _document, _page, _value

logger = logging.getLogger(__name__)


@dataclass(frozen=True, eq=False)
class Sheet:
    """One page as a revision sees it: its annotations, its PDF text layer and its image (None if not found)."""

    page: Page
    text: TextPage
    image: Path | None


Revision = Callable[[Sheet, list[Sheet]], Counter[str]]  # a page and its document's pages, in page order
Line = tuple[Element, list[Box]]  # a polyline and the boxes its points mark

BACKUPS = Path('cvat_annotations', 'backups')  # in cvat/: each task's export as it was before a push imported it
WATERMARK = re.compile(
    r'\s*(this document is being provided|provided for the exclusive use|for the exclusive use|prepared for'
    r'|downloaded by)\b',
    re.IGNORECASE,
)
WATERMARK_TEXT = 250  # the longest a watermark's text may be
FIGURES = frozenset({'CHART', 'INFOGRAPHIC'})
LINKS = frozenset({'to_caption', 'to_footnote'})
SAME = 0.9  # two boxes overlapping this much (intersection over union) mark the same thing
MARK_PAGES, MARK_IOU = 3, 0.5  # a brand mark: on this many pages at least, its boxes overlapping this much
GUTTER, PIECE = 0.02, 0.08  # blank gutter between charts, narrowest chart: shares of the page width
AXIS = 0.5  # a chart has a column (an axis, a frame, a bar's base) inked over this share of its height, labels do not
GROW, PAD, MOVE = 0.015, 2, 3  # tight boxes: ink looked for this share of the width around, padded, least change
GAP = 0.008  # a blank gap this share of the page height ends a chart's ink
INK = 235  # grey levels below this are ink
STACK_GAP = 0.6  # most two stacked lines of a block are apart, as a share of the shorter box's height
SIDE = 0.02  # how far right of a chart, as a share of the page width, its caption or footnote may start
BOLD = 600  # the least font weight read as bold
LETTER = re.compile(r'\s*[A-Za-z]?\s*')  # the text layer of a logo drawn as a header: nothing, or a stray letter
TITLE_GAP = 0.04  # a chart's title or subtitle: at most this share of the page height above it


def push(
    cvat: Path,
    client: Any,
    project_id: int,
    host: str,
    revisions: Sequence[Revision],
    only: Collection[str] = (),
    apply: bool = False,
    documents: Collection[str] = (),
) -> list[tuple[str, str, Counter[str]]]:
    """Revise the annotations of the project's tasks (only those named in ``only``, and only the pages of the
    documents whose hash starts with one of ``documents``, if given) and, with ``apply``, import each changed task
    back into CVAT. Every task is exported before any is revised, as a document's pages may be in several tasks; each
    revision runs over every page before the next. Returns each changed page: its image name, its CVAT link, its
    changes."""

    def wanted(name: str) -> bool:
        return not documents or _document(Path(name).name).startswith(tuple(documents))

    changed = []
    pdfs: dict[str, Any] = {}
    images = {path.name: path for path in (cvat / 'cvat_tasks').glob('task_*/*')}  # the page images, by name
    stamp = time.strftime('%Y%m%d-%H%M%S')
    with tempfile.TemporaryDirectory() as scratch:
        exported = []
        for task in client.projects.retrieve(project_id).get_tasks():
            if (only and task.name not in only) or not any(wanted(frame.name) for frame in task.get_frames_info()):
                continue
            logger.info('exporting task %s', task.name)
            path = task.export_dataset(
                'CVAT for images 1.1', Path(scratch) / f'task_{task.id}.zip', include_images=False
            )
            with zipfile.ZipFile(path) as files:
                original = files.read('annotations.xml')
            root = ElementTree.fromstring(original)
            sheets = [
                Sheet(*read_page(image, cvat, pdfs), images.get(Path(image.get('name', '')).name))
                for image in root.iter('image')
                if wanted(image.get('name', ''))
            ]
            exported.append((task, original, root, sheets))
        by_document: dict[str, list[Sheet]] = {}
        for *_, sheets in exported:
            for sheet in sheets:
                by_document.setdefault(_document(Path(sheet.page.name).name), []).append(sheet)
        for pages in by_document.values():
            pages.sort(key=lambda sheet: _page(Path(sheet.page.name).name))
        counts: dict[Sheet, Counter[str]] = {sheet: Counter() for *_, sheets in exported for sheet in sheets}
        for revise in revisions:
            for pages in by_document.values():
                for sheet in pages:
                    counts[sheet] += revise(sheet, pages)
        for task, original, root, sheets in exported:
            jobs = [job for job in task.get_jobs() if _value(job.type) == 'annotation']
            pages = []
            for sheet in (sheet for sheet in sheets if counts[sheet]):
                frame = int(sheet.page.image.get('id', 0))
                job = next(job for job in jobs if job.start_frame <= frame <= job.stop_frame)
                link = f'{host.rstrip("/")}/tasks/{task.id}/jobs/{job.id}?frame={frame}'
                pages.append((Path(sheet.page.name).name, link, counts[sheet]))
            changed += pages
            if pages and apply:
                backups = cvat / BACKUPS
                backups.mkdir(parents=True, exist_ok=True)
                (backups / f'{task.name}_{stamp}.xml').write_bytes(original)
                revised = Path(scratch) / f'task_{task.id}.xml'
                ElementTree.ElementTree(root).write(revised, encoding='utf-8', xml_declaration=True)
                logger.info('importing task %s: %d pages changed', task.name, len(pages))
                task.import_annotations('CVAT 1.1', str(revised))
    return changed


def clean_backups(cvat: Path, keep_latest: bool = False) -> tuple[int, int]:
    """Delete push's backups, ``<task>_<time>.xml``, or with ``keep_latest`` all but each task's most recent.
    Returns how many were deleted and how many kept."""
    by_task: dict[str, list[Path]] = {}
    for backup in sorted((cvat / BACKUPS).glob('*.xml')):  # a task's backups in time order
        by_task.setdefault(backup.stem.rsplit('_', 1)[0], []).append(backup)
    doomed = [path for paths in by_task.values() for path in (paths[:-1] if keep_latest else paths)]
    for path in doomed:
        path.unlink()
    return len(doomed), sum(map(len, by_task.values())) - len(doomed)


# Lines


def read_lines(page: Page) -> list[Line]:
    """Each polyline (reading order, caption and footnote links) with the boxes its points mark, as
    docling-cvat-tools reads them: the smallest box within POINT_SLACK of each point. Points on no box are dropped."""
    lines = []
    for line in page.image.findall('polyline'):
        boxes = []
        for point in filter(None, line.get('points', '').split(';')):
            x, y = (float(value) for value in point.split(','))
            hits = [box for box in page.boxes if _reaches(box, (x, y))]
            if hits:
                boxes.append(min(hits, key=_area))
        lines.append((line, boxes))
    return lines


def write_lines(page: Page, lines: list[Line]) -> None:
    """Redraw each line through its boxes still on the page, each once; a line left with fewer than two is deleted."""
    for line, boxes in lines:
        kept = list(dict.fromkeys(box for box in boxes if box in page.boxes))
        if len(kept) >= 2:
            line.set('points', _points([_point_on(page, box) for box in kept]))
        elif line in list(page.image):
            page.image.remove(line)


def _replace(page: Page, lines: list[Line], box: Box, replacements: list[Box]) -> None:
    """Put ``replacements`` where ``box`` was: in the page, in the reading order, and in a copy of each of its links."""
    page.boxes[page.boxes.index(box) : page.boxes.index(box) + 1] = replacements
    position = list(page.image).index(box.element)
    page.image.remove(box.element)
    for offset, replacement in enumerate(replacements):
        page.image.insert(position + offset, replacement.element)
    for line, boxes in list(lines):
        if box not in boxes:
            continue
        if line.get('label') in LINKS:
            for replacement in replacements[1:]:
                twin = copy.deepcopy(line)
                page.image.append(twin)
                lines.append((twin, [replacement if member is box else member for member in boxes]))
            boxes[:] = [replacements[0] if member is box else member for member in boxes]
        else:
            index = boxes.index(box)
            boxes[index : index + 1] = replacements


def _link(boxes: list[Box]) -> tuple[Box, Box] | None:
    """(chart or table, caption or footnote) of a two-box link line, whichever way it was drawn."""
    if len(boxes) != 2:
        return None
    return (boxes[0], boxes[1]) if boxes[0].label in ('picture', 'table') else (boxes[1], boxes[0])


# Boxes


def _attribute(box: Box, name: str) -> str | None:
    found = box.element.find(f"attribute[@name='{name}']")
    return found.text if found is not None else None


def _set_attribute(box: Box, name: str, value: str) -> bool:
    """Set the attribute; whether it changed."""
    found = box.element.find(f"attribute[@name='{name}']")
    if found is None:
        found = ElementTree.SubElement(box.element, 'attribute', name=name)
    changed, found.text = found.text != value, value
    return changed


def _count(what: str, number: int) -> Counter[str]:
    return Counter({what: number}) if number else Counter()


def _in_table(page: Page, box: Box) -> bool:
    return any(other.label == 'table' and _inside(box, other) for other in page.boxes)


def _body_pictures(page: Page) -> list[Box]:
    """The body's pictures, not counting those inside a table."""
    return [box for box in page.boxes if box.label == 'picture' and box.layer == 'BODY' and not _in_table(page, box)]


def _containers(page: Page) -> list[Box]:
    """The body's charts and tables."""
    tables = [box for box in page.boxes if box.label == 'table' and box.layer == 'BODY']
    return [box for box in _body_pictures(page) if _attribute(box, 'type') in FIGURES] + tables


def _iou(a: Box, b: Box) -> float:
    (ax0, ay0, ax1, ay1), (bx0, by0, bx1, by1) = a.rect, b.rect
    shared = max(0.0, min(ax1, bx1) - max(ax0, bx0)) * max(0.0, min(ay1, by1) - max(ay0, by0))
    return shared / (_area(a) + _area(b) - shared) if shared else 0.0


def _clear(page: Page, top: float, bottom: float, left: float, right: float) -> bool:
    """Whether nothing but charts and tables lies between ``top`` and ``bottom`` across ``left`` to ``right``."""
    return not any(
        box.label not in ('picture', 'table')
        and box.layer == 'BODY'
        and top < (box.rect[1] + box.rect[3]) / 2 < bottom
        and box.rect[0] < right
        and box.rect[2] > left
        for box in page.boxes
    )


def _across(a: Box, b: Box) -> bool:
    """Whether the two boxes share some of their width: are in the same column."""
    return a.rect[0] < b.rect[2] and b.rect[0] < a.rect[2]


def _caption_above(page: Page, box: Box) -> Box | None:
    """The nearest caption above the box whose left edge is not right of its own, with nothing but charts and tables
    between them (the closest first, then the furthest right), preferring one on that line in the box's own column:
    a caption left of the box titles it only if the box has none of its own (a row of charts under one caption)."""
    x0, y0, x1, _ = box.rect
    above = [
        caption
        for caption in page.boxes
        if caption.label == 'caption'
        and caption.layer == 'BODY'
        and caption.rect[3] <= y0 + POINT_SLACK
        and caption.rect[0] <= x0 + SIDE * page.width
        and _clear(page, caption.rect[3], y0, x0, x1)
    ]
    if not above:
        return None
    nearest = max(above, key=lambda caption: (caption.rect[3], caption.rect[0]))
    own = [caption for caption in above if caption.rect[3] >= nearest.rect[1] and _across(caption, box)]
    return max(own or [nearest], key=lambda caption: (caption.rect[3], caption.rect[0]))


def _figure_caption(page: Page, box: Box) -> Box:
    """The 'Exhibit N' caption the box sits under, through any subtitles and panel subcaptions between; else itself."""
    found, seen = box, {box}
    while not CAPTION.match(found.text.strip()) and (above := _caption_above(page, found)) and above not in seen:
        found = above
        seen.add(found)
    return found if CAPTION.match(found.text.strip()) else box


def _captions(page: Page, lines: list[Line]) -> dict[Box, Box]:
    """Each chart's or table's figure caption: from the caption a link joins it to, else the caption above it."""
    owner = {}
    for line, boxes in lines:
        pair = _link(boxes)
        if line.get('label') == 'to_caption' and pair and pair[1].label == 'caption':
            owner.setdefault(pair[0], pair[1])
    for box in _containers(page):
        if box not in owner and (caption := _caption_above(page, box)):
            owner[box] = caption
    return {box: _figure_caption(page, caption) for box, caption in owner.items()}


# Images


@functools.lru_cache(maxsize=4)
def _page_image(path: Path) -> Any:
    from PIL import Image

    return Image.open(path).convert('L')


Rect = tuple[float, float, float, float]


def _ink(sheet: Sheet, rect: Rect, blank: Sequence[Rect] = ()) -> Any:
    """A mask of the ink in ``rect`` of the page image, with the ``blank`` rectangles left out."""
    from PIL import ImageDraw

    x0, y0, x1, y1 = (round(value) for value in rect)
    mask = _page_image(sheet.image).crop((x0, y0, x1, y1)).point(lambda value: 255 if value < INK else 0)
    draw = ImageDraw.Draw(mask)
    for bx0, by0, bx1, by1 in blank:
        draw.rectangle((bx0 - x0, by0 - y0, bx1 - x0, by1 - y0), fill=0)
    return mask


def _extent(profile: Sequence[int], start: int, end: int, gap: float) -> tuple[int, int] | None:
    """The inked stretch of ``profile`` from its first to its last ink in [start, end), carried on outwards through ink
    with blank gaps under ``gap``; None if there is no ink in [start, end)."""
    inked = [index for index in range(max(0, start), min(len(profile), end)) if profile[index]]
    if not inked:
        return None
    low, high = inked[0], inked[-1]
    index = low - 1
    while index >= 0 and low - index < gap:
        low = index if profile[index] else low
        index -= 1
    index = high + 1
    while index < len(profile) and index - high < gap:
        high = index if profile[index] else high
        index += 1
    return low, high + 1


def _has_axis(mask: Any) -> bool:
    """Whether some column of the ink mask is inked over AXIS of its height."""
    from PIL import Image

    return mask.resize((mask.width, 1), Image.Resampling.BOX).getextrema()[1] >= AXIS * 255


def _spans(profile: Sequence[int], gutter: float) -> list[tuple[int, int]]:
    """The runs of inked columns separated by at least ``gutter`` blank ones, as (start, end)."""
    spans: list[tuple[int, int]] = []
    start = last = -1
    for index, inked in enumerate(profile):
        if not inked:
            continue
        if start < 0:
            start = index
        elif index - last - 1 >= gutter:
            spans.append((start, last + 1))
            start = index
        last = index
    return [*spans, (start, last + 1)] if start >= 0 else spans


# Revisions


def watermarks(sheet: Sheet, document: list[Sheet]) -> Counter[str]:
    page = sheet.page
    lines = read_lines(page)
    lined = {box for _, boxes in lines for box in boxes}
    marks = [box for box in page.boxes if len(box.text) <= WATERMARK_TEXT and WATERMARK.match(box.text)]
    wrong = [box for box in marks if (box.label, box.layer) != ('page_footer', 'FURNITURE') or box in lined]
    for box in wrong:
        box.label, box.layer = 'page_footer', 'FURNITURE'
    if wrong:
        write_lines(page, [(line, [box for box in boxes if box not in wrong]) for line, boxes in lines])
    return _count('watermark to a page footer off the reading order', len(wrong))


def duplicate_boxes(sheet: Sheet, document: list[Sheet]) -> Counter[str]:
    page = sheet.page
    lined = {box for _, boxes in read_lines(page) for box in boxes}
    loose = [box for box in page.boxes if box.label in ('picture', 'table') and box not in lined]
    twins = [
        box
        for box in loose
        if any({box.label, other.label} == {'picture', 'table'} and _iou(box, other) > SAME for other in lined)
    ]
    for twin in twins:
        page.image.remove(twin.element)
        page.boxes.remove(twin)
    return _count('picture or table under another, off every line, deleted', len(twins))


def empty_headers(sheet: Sheet, document: list[Sheet]) -> Counter[str]:
    changed = 0
    for box in sheet.page.boxes:
        if box.label in ('page_header', 'page_footer') and LETTER.fullmatch(box.text):
            box.label, box.layer = 'picture', 'FURNITURE'
            _set_attribute(box, 'type', 'LOGO')
            changed += 1
    return _count('header or footer with no text (a logo) to a FURNITURE logo', changed)


def brand_marks(sheet: Sheet, document: list[Sheet]) -> Counter[str]:
    page = sheet.page
    lines = read_lines(page)
    changed = 0
    for box in page.boxes:
        margin = box.rect[3] <= TOP_MARGIN * page.height or box.rect[1] >= BOTTOM_MARGIN * page.height
        if not margin or (box.label, box.layer, _attribute(box, 'type')) == ('picture', 'FURNITURE', 'LOGO'):
            continue
        same = [
            found
            for other in document
            if (found := max(other.page.boxes, key=lambda candidate: _iou(candidate, box), default=None))
            and _iou(found, box) >= MARK_IOU
        ]
        pictures = [other for other in same if other.label == 'picture' and other is not box]
        if len(same) >= MARK_PAGES and 2 * len(pictures) > len(same) - 1:
            box.label, box.layer, box.rect = 'picture', 'FURNITURE', pictures[0].rect  # as drawn on the others
            _set_attribute(box, 'type', 'LOGO')
            changed += 1
    if changed:
        write_lines(page, lines)
    return _count('repeated brand mark to a FURNITURE logo', changed)


def figure_types(sheet: Sheet, document: list[Sheet]) -> Counter[str]:
    page = sheet.page
    lines = read_lines(page)
    linked = {pair[0] for line, boxes in lines if line.get('label') in LINKS and (pair := _link(boxes))}
    figure_captions = set(_captions(page, lines).values())
    changed = 0
    for box in _body_pictures(page):
        if _attribute(box, 'type') not in FIGURES and (box in linked or _caption_above(page, box) in figure_captions):
            _set_attribute(box, 'type', 'CHART')
            changed += 1
    return _count('picture in a figure to CHART', changed)


def non_figure_pictures(sheet: Sheet, document: list[Sheet]) -> Counter[str]:
    changed = 0
    for box in _body_pictures(sheet.page):
        if _attribute(box, 'type') not in FIGURES:
            box.layer = 'FURNITURE'
            _set_attribute(box, 'type', 'LOGO' if _attribute(box, 'type') == 'LOGO' else 'OTHER')
            changed += 1
    return _count('picture that is not a chart to FURNITURE', changed)


def chart_titles(sheet: Sheet, document: list[Sheet]) -> Counter[str]:
    page = sheet.page
    lines = read_lines(page)

    def under(title: Box) -> list[Box]:
        """The charts and tables directly under the title, across its width, with nothing else between."""
        top = title.rect[3]
        return [
            box
            for box in containers
            if _across(title, box)
            and box.rect[1] >= top - POINT_SLACK
            and _clear(page, top, box.rect[1], *box.rect[::2])
        ]

    def title_of(chart: Box, title: Box) -> bool:
        """Whether the caption is the chart's own title or subtitle: inside its box, or just above it and over no
        other chart or table (a title shared by a row of panels is their subcaption), under the figure's caption."""
        above = -POINT_SLACK <= chart.rect[1] - title.rect[3] <= TITLE_GAP * page.height
        return (
            title.label == 'caption'
            and title.layer == 'BODY'
            and (_inside(title, chart) or (above and under(title) == [chart]))
            and not CAPTION.match(title.text.strip())
            and _figure_caption(page, title) is not title  # the figure has its 'Exhibit N' caption
        )

    changed = 0
    containers = _containers(page)
    for chart in [box for box in _body_pictures(page) if _attribute(box, 'type') in FIGURES]:
        while title := next((box for box in page.boxes if title_of(chart, box)), None):
            x0, y0, x1, y1 = chart.rect
            chart.rect = (min(x0, title.rect[0]), min(y0, title.rect[1]), max(x1, title.rect[2]), y1)
            page.boxes.remove(title)
            page.image.remove(title.element)
            changed += 1
    if changed:
        write_lines(page, lines)
    return _count("chart's own title folded into its picture", changed)


def split_charts(sheet: Sheet, document: list[Sheet]) -> Counter[str]:
    page = sheet.page
    if sheet.image is None:
        return Counter()
    lines = read_lines(page)
    changed = 0
    for box in [box for box in _body_pictures(page) if _attribute(box, 'type') in FIGURES]:
        ink = _ink(sheet, box.rect)
        spans = _spans(ink.getprojection()[0], GUTTER * page.width)
        if len(spans) < 2 or any(end - start < PIECE * page.width for start, end in spans):
            continue
        x0, y0, _, _ = box.rect
        pieces = []
        for start, end in spans:
            _, top, _, bottom = ink.crop((start, 0, end, ink.height)).getbbox()
            piece = Box(copy.deepcopy(box.element), '')
            piece.rect = (x0 + start, y0 + top, x0 + end, y0 + bottom)
            pieces.append((piece, ink.crop((start, top, end, bottom))))
        if not all(_has_axis(mask) for _, mask in pieces):
            continue  # a column of labels beside its chart's bars, not a chart of its own
        _replace(page, lines, box, [piece for piece, _ in pieces])
        changed += 1
    if changed:
        write_lines(page, lines)
    return _count('picture of several charts split into one per chart', changed)


def tight_pictures(sheet: Sheet, document: list[Sheet]) -> Counter[str]:
    page = sheet.page
    if sheet.image is None:
        return Counter()
    lines = read_lines(page)
    changed = 0
    for box in [box for box in _body_pictures(page) if _attribute(box, 'type') in FIGURES]:
        grow = GROW * page.width
        x0, y0, x1, y1 = box.rect
        region = (max(0.0, x0 - grow), max(0.0, y0 - grow), min(page.width, x1 + grow), min(page.height, y1 + grow))
        others = [other for other in page.boxes if other is not box and not _inside(other, box)]
        ink = _ink(sheet, region, [other.rect for other in others])
        left, top = round(region[0]), round(region[1])
        gap = GAP * page.height
        ys = _extent(ink.getprojection()[1], round(y0) - top, round(y1) - top, gap)
        if ys is None:
            continue
        xs = _extent(ink.crop((0, ys[0], ink.width, ys[1])).getprojection()[0], round(x0) - left, round(x1) - left, gap)
        if xs is None:
            continue
        fitted = (left + xs[0] - PAD, top + ys[0] - PAD, left + xs[1] + PAD, top + ys[1] + PAD)
        edges = (xs[0] == 0, ys[0] == 0, xs[1] == ink.width, ys[1] == ink.height)  # ink running on out of the region
        rect = tuple(old if open_ else new for old, new, open_ in zip(box.rect, fitted, edges, strict=True))
        if max(abs(new - old) for new, old in zip(rect, box.rect, strict=True)) <= MOVE:
            continue
        before, touching = box.rect, {other for other in others if _iou(box, other) > 0}
        box.rect = rect
        if any(_iou(box, other) > 0 for other in others if other not in touching):
            box.rect = before  # it would run into a neighbour
            continue
        changed += 1
    if changed:
        write_lines(page, lines)
    return _count('chart box fitted to its ink', changed)


def panel_subcaptions(sheet: Sheet, document: list[Sheet]) -> Counter[str]:
    page = sheet.page
    links = [
        (line, pair) for line, boxes in read_lines(page) if line.get('label') == 'to_caption' and (pair := _link(boxes))
    ]
    have = {pair for _, pair in links}
    containers = _containers(page)
    changed: Counter[str] = Counter()
    for sub in sorted(page.boxes, key=lambda box: box.rect[1]):  # top down: one row's subcaption leads to the next's
        if sub.label not in ('caption', *SUBTITLES) or sub.layer != 'BODY' or CAPTION.match(sub.text.strip()):
            continue
        under = [
            box
            for box in containers
            if _across(sub, box)
            and box.rect[1] >= sub.rect[3] - POINT_SLACK
            and _clear(page, sub.rect[3], box.rect[1], box.rect[0], box.rect[2])
        ]
        row = min((box.rect[3] for box in under), default=0.0)  # the bottom of the nearest panel
        panels = sorted((box for box in under if box.rect[1] < row), key=lambda box: box.rect[0])
        if len(panels) < 2 or _figure_caption(page, sub) is sub:
            continue
        if sub.label != 'caption':
            sub.label = 'caption'
            changed['title over a row of panels to a caption'] += 1
        for panel in panels:
            if (panel, sub) not in have:
                _add_link(page, 'to_caption', panel, sub)
                have.add((panel, sub))
                changed['panel linked to its subcaption'] += 1
        for line, (container, target) in links:
            if target is sub and container not in panels and line in list(page.image):
                page.image.remove(line)
                changed["link to another row's subcaption removed"] += 1
    return changed


def _footnote_below(page: Page, boxes: list[Box]) -> Box | None:
    """The nearest footnote under the boxes, starting not right of their left edge and reaching past it (in their
    column, not under the one beside it), with nothing but charts and tables between."""
    left, right, bottom = min(b.rect[0] for b in boxes), max(b.rect[2] for b in boxes), max(b.rect[3] for b in boxes)
    below = [
        box
        for box in page.boxes
        if box.label == 'footnote'
        and box.layer == 'BODY'
        and box.rect[1] >= bottom - POINT_SLACK
        and box.rect[0] <= left + SIDE * page.width
        and box.rect[2] > left
        and _clear(page, bottom, box.rect[1], left, right)
    ]
    return min(below, key=lambda box: (box.rect[1], -box.rect[0])) if below else None


def figure_links(sheet: Sheet, document: list[Sheet]) -> Counter[str]:
    page = sheet.page
    lines = read_lines(page)
    have = {(line.get('label'), *pair) for line, boxes in lines if (pair := _link(boxes))}
    figures: dict[Box, list[Box]] = {}
    for box, caption in _captions(page, lines).items():
        figures.setdefault(caption, []).append(box)
    changed = 0
    for caption, members in figures.items():
        left = min(box.rect[0] for box in members)
        notes = {
            target
            for label, container, target in have
            if label == 'to_footnote' and container in members and target.rect[2] > left  # not the next column's
        }
        if note := _footnote_below(page, members):
            notes.add(note)
        for member in members:
            point = _point_on(page, member)
            if min((box for box in page.boxes if _reaches(box, point)), key=_area) is not member:
                continue  # under another box of the same size (a duplicate to delete by hand): no line can reach it
            own = {note for note in notes if _across(note, member)}
            if (note := _footnote_below(page, [member])) and _across(note, member):
                own.add(note)
            own = own or notes  # a chart's own source, else the figure's
            for label, target in [('to_caption', caption), *(('to_footnote', note) for note in own)]:
                if (label, member, target) not in have:
                    _add_link(page, label, member, target)
                    have.add((label, member, target))
                    changed += 1
    return _count('chart linked to its figure caption or footnote', changed)


def column_links(sheet: Sheet, document: list[Sheet]) -> Counter[str]:
    page = sheet.page
    pairs = [(line, pair) for line, boxes in read_lines(page) if line.get('label') in LINKS and (pair := _link(boxes))]
    own = {(line.get('label'), container) for line, (container, target) in pairs if _across(container, target)}
    containers = _containers(page)
    wrong = [
        line
        for line, (container, target) in pairs
        if not _across(container, target)
        and (line.get('label'), container) in own
        and any(other is not container and _across(other, target) for other in containers)
    ]
    for line in wrong:
        page.image.remove(line)
    return _count("link to the next column's caption or footnote removed", len(wrong))


def margin_logos(sheet: Sheet, document: list[Sheet]) -> Counter[str]:
    page = sheet.page
    lines = read_lines(page)
    order = next((boxes for line, boxes in lines if line.get('label') == 'reading_order'), None)
    if not order:
        return Counter()
    changed = 0
    for logo in page.boxes:
        top = logo.rect[3] <= TOP_MARGIN * page.height
        if (
            logo.label != 'picture'
            or logo.layer != 'FURNITURE'
            or logo in order
            or not (top or logo.rect[1] >= BOTTOM_MARGIN * page.height)
        ):
            continue
        left = [
            order.index(box)
            for box in order
            if box.rect[1] < logo.rect[3] and logo.rect[1] < box.rect[3] and box.rect[0] < logo.rect[0]
        ]  # on its line, before it
        order.insert(max(left) + 1 if left else 0 if top else len(order), logo)
        changed += 1
    if changed:
        write_lines(page, lines)
    return _count('margin logo put on the reading order', changed)


def link_order(sheet: Sheet, document: list[Sheet]) -> Counter[str]:
    page = sheet.page
    lines = read_lines(page)
    order = next((boxes for line, boxes in lines if line.get('label') == 'reading_order'), [])
    rank = {box: index for index, box in enumerate(order)}

    def place(box: Box) -> tuple[float, float, float]:
        return rank.get(box, len(order)), box.rect[1], box.rect[0]

    links = [(line, pair) for line, boxes in lines if line.get('label') in LINKS and (pair := _link(boxes))]
    by: dict[tuple[str | None, int, Box], list[tuple[float, float, float]]] = {}
    for line, pair in links:  # each chart's captions (or footnotes), and each caption's charts, in link order
        for side in (0, 1):
            by.setdefault((line.get('label'), side, pair[side]), []).append(place(pair[1 - side]))
    if all(places == sorted(places) for places in by.values()):
        return Counter()
    ordered = sorted(links, key=lambda link: (place(link[1][1]), place(link[1][0])))  # by caption, then chart
    for line, _ in links:
        page.image.remove(line)
    page.image.extend(line for line, _ in ordered)
    return _count("page's caption and footnote links put in reading order", 1)


def header_paragraphs(sheet: Sheet, document: list[Sheet]) -> Counter[str]:
    page = sheet.page
    lines = read_lines(page)

    def continues(upper: Box, lower: Box) -> bool:
        header = upper.label == lower.label == 'page_header'
        author = upper.label == lower.label == 'text' and upper.layer == 'FURNITURE' and bool(CONTACT.match(lower.text))
        gap = lower.rect[1] - upper.rect[3]
        shorter = min(upper.rect[3] - upper.rect[1], lower.rect[3] - lower.rect[1])
        return (
            (header or author)
            and upper.layer == lower.layer
            and abs(upper.rect[0] - lower.rect[0]) <= MOVE
            and -POINT_SLACK <= gap <= STACK_GAP * shorter
        )

    changed = 0
    while pair := next(((a, b) for a in page.boxes for b in page.boxes if a is not b and continues(a, b)), None):
        upper, lower = pair
        x0, y0, x1, _ = upper.rect
        upper.rect = (min(x0, lower.rect[0]), y0, max(x1, lower.rect[2]), lower.rect[3])
        upper.text = f'{upper.text} {lower.text}'
        page.boxes.remove(lower)
        page.image.remove(lower.element)
        for _, boxes in lines:
            boxes[:] = [upper if box is lower else box for box in boxes]
        changed += 1
    if changed:
        write_lines(page, lines)
    return _count('stacked lines of a header or author block merged into one box', changed)


@functools.lru_cache(maxsize=4096)
def _style(text: TextPage, box: Box) -> tuple[float, bool] | None:
    """The font size, to the half point, and boldness of most of the box's characters, from the PDF."""
    import pypdfium2.raw as pdfium_c

    x0, y0, x1, y1 = box.rect
    found: Counter[tuple[float, bool]] = Counter()
    for index, (char, (cx0, cy0, cx1, cy1)) in enumerate(text.chars):
        if char.strip() and x0 - 1 <= cx0 and cx1 <= x1 + 1 and y0 - 1 <= cy0 and cy1 <= y1 + 1:
            size = round(pdfium_c.FPDFText_GetFontSize(text.text.raw, index) * 2) / 2
            found[(size, pdfium_c.FPDFText_GetFontWeight(text.text.raw, index) >= BOLD)] += 1
    return found.most_common(1)[0][0] if found else None


def section_levels(sheet: Sheet, document: list[Sheet]) -> Counter[str]:
    styles = {
        box: _style(other.text, box) for other in document for box in other.page.boxes if box.label == 'section_header'
    }
    tiers = sorted({style for style in styles.values() if style}, reverse=True)  # the largest, then bold, first
    changed = 0
    for box in sheet.page.boxes:
        if (style := styles.get(box)) is not None:
            changed += _set_attribute(box, 'level', str(min(tiers.index(style) + 1, 10)))
    return _count('section header level set from its font size', changed)


REVISIONS: dict[str, Revision] = {
    'watermarks': watermarks,
    'duplicate-boxes': duplicate_boxes,
    'empty-headers': empty_headers,
    'brand-marks': brand_marks,
    'figure-types': figure_types,
    'non-figure-pictures': non_figure_pictures,
    'split-charts': split_charts,
    'chart-titles': chart_titles,
    'tight-pictures': tight_pictures,
    'panel-subcaptions': panel_subcaptions,
    'figure-links': figure_links,
    'column-links': column_links,
    'header-paragraphs': header_paragraphs,
    'margin-logos': margin_logos,
    'link-order': link_order,
    'section-levels': section_levels,
}
