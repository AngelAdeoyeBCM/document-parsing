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

- hidden-boxes: a box (not a chart or table) whose text is invisible (set under HIDDEN points, or in white) over
  blank paper is deleted; hidden text inside a visible box is left to the gold (``gold.drop_hidden_text``);
- watermarks: boxes starting 'This document is being provided...', 'Provided for / For the exclusive use of...',
  'Prepared for...', 'Downloaded by...', 'Distributed by...' or 'Property of...' (also read backwards, as a
  vertical one is) are page footers in the FURNITURE layer, off the reading order;
- duplicate-boxes: of a picture and a table drawn on the same spot, or two boxes of one label drawn over each other,
  the one on no line (reading order or link) is deleted; whether a chart is a chart or a table is checked by hand;
- table-pictures: a picture inside a table is deleted: the table owns its content;
- chart-tables: a picture drawn over a table box (charts above a table, boxed as one) is cut back to its largest
  part clear of the table, so that split-charts can find the gutters between its charts;
- split-authors: a text, header, footer or table box of several authors' blocks (two e-mails or more) is one box per
  author, all of their lines together; a desk's or legal entity's line over or between them is a box of its own, and
  an author table (Morgan Stanley's grid) is text;
- split-blocks: a footnote of several notes is one box per note, cut at each marker ('Source:', 'Note:', '*', '©', a
  bullet, the next number); a footnote or page footer of several paragraphs (a blank line apart) is one per paragraph;
- furniture-zones: the label sets the layer, as in Docling: only page headers and footers (and logo pictures) are
  FURNITURE. The header zone is above the page's main content, the footer zone below it, the main content being its
  body boxes other than margin ones (headers, footers, logos, contacts, page numbers, text running on 30% of the
  document's pages at the same height). A box in a zone is a page header or footer, a picture there a FURNITURE
  LOGO; any other FURNITURE box (an author or promo level with the main content) goes to BODY. An author block found
  on one page only (a page-1 sidebar, a back-page team list) is text in the BODY wherever it sits, and a contents list
  (document_index) is BODY;
- repeated-labels: a text on three pages or more at the same height takes the label most of them have;
- empty-headers: a page header or footer with no text (at most a stray letter, as under Morgan Stanley's logo) is a
  FURNITURE picture of type LOGO, unless it is shaped like one line of small type (BofA's 'BofA GLOBAL RESEARCH');
- margin-marks: unboxed ink in the header or footer zone is boxed, each mark on its own (BNP's logo and its tagline
  are two; a rule under a mark, and solid bars, are not marks): as a page header or footer if it has a text layer
  or is shaped like one line of small type, else a FURNITURE picture of type LOGO;
- notes-to-footnotes: a 'Source:' line, a note ('Note:', '*', '©') just under a chart, table or note, and a small
  numbered note at the page bottom are footnotes;
- figure-types: a body picture linked to a caption or footnote, or under the caption of a chart, is a CHART;
- non-figure-pictures: any other body picture that is not a CHART or INFOGRAPHIC goes to FURNITURE, as a LOGO if
  it is one, else OTHER;
- split-charts: a chart box over several charts side by side, stacked or in a grid, with blank gutters between
  them, becomes one box per chart (every piece must have an axis of its own and be at least PEER of the largest's
  area, so that a legend or key beside a pie is not cut off) (before chart-titles, so that a title shared by both
  does not bridge the gutter);
- brand-marks: a box in the top or bottom margin at the same place on at least three pages of a document, most of
  them pictures (a bank's logo), is a FURNITURE picture of type LOGO on every page;
- text-marks: a bank's mark that reads as words (a text layer: J.P.Morgan's, Morgan Stanley's 'RESEARCH' or 'Idea'
  badge, BofA's masthead) above or below the main content is a page header or footer, not a LOGO;
- photos: a FURNITURE LOGO that is a photo (an author's headshot: many shades of grey) is of type OTHER;
- bar-titles: a section header right over a chart with no caption of its own (Barclays' blue bars) is its caption,
  linked to it (over a table, it is a section's heading);
- caption-subtitles: the plain lines under a bold 'Exhibit N' title in one caption box are cut out into a caption of
  their own, which chart-titles then folds into the chart; not beside BofA's blue bar, which marks the whole caption;
- chart-titles: a chart's own title or subtitle (a caption inside its box, or just above it and over no other chart
  or table, up to FAR_TITLE above it over blank paper), under the figure's 'Exhibit N' caption, is part of the
  picture, not a caption: it is context for reading the chart; a title shared by several panels, and a table's
  subtitle, stay captions;
- tight-pictures: a chart's or table's box fits its ink: titles, axes, labels and legends, nothing else;
- tight-text: a text box fits its visible characters, padded TEXT_PAD points, unless ink beyond them is in it;
- page-one: page 1's series name or kicker over the title is text, in its own box, and a standfirst under it is a
  section header: a table per document (PAGE_ONE), as no rule tells a series name from a title;
- paragraphs: stacked lines of one page header, page footer or footnote (a footnote up to a marker: 'Source:',
  'Note:', '*', a number, a bullet), and an author's name with their contact lines, are one box: a layout model
  sees a block, and its fields (a title and date, a name and e-mail) are told apart after layout, from the text.
  Stacked boxes left apart, with nothing between them, read one after another, down the block before across. Lines
  are stacked at most STACK_GAP of a line apart; a header's or footer's lined up on the left, right or centre. The
  next author is never merged into the one above; an author's entity or location line ('BCI, US') is;
- list-items: a numbered paragraph ('1)', '2.') is a list item; an unmarked paragraph right under a list item,
  indented under its bullet (its next lines, a paragraph continuing it), is merged into it;
- lead-ins: a one-line text ending in ':' ('Key findings:') and a dated line shaped like a section header of its
  document ('Week of …', 'Thursday 21 May') are section headers;
- panel-subcaptions: a title under an 'Exhibit N' caption spanning a row of two or more panels (charts or tables)
  directly below it is a caption linked from those panels only, not from another row's;
- figure-links: every chart and table is linked to its figure's caption (the 'Exhibit N' one above it, through any
  subtitles and subcaptions, with nothing but charts, tables and notes other than a 'Source:' line between) and footnotes, as docling-eval keeps a
  caption only on the first chart linked to it; a chart with its own footnote in its column links to that one only;
- page-footnotes: on a page of charts and tables with one footnote at the bottom (a chart pack), every one of them
  without a footnote of its own links to it; so does a page's only footnote, a 'Source:' line at the bottom of the
  page under its text (State Street's commentary beside its charts);
- column-links: a link from a chart to the caption or footnote of the column beside it goes, where the chart has
  one of its own;
- margin-logos: a logo in the page margin is on the reading order, after what is left of it on its line;
- reading-order-orphans: any other box off the reading order (hand-added or split) goes after the box above it in
  its column; watermarks, BACKGROUND boxes and boxes inside a chart or table stay off;
- furniture-order: page headers are read first and page footers last (after a page-1 sidebar), each down its
  columns and across (logos in the header or footer zone with them);
- link-order: the caption and footnote links come in the reading order of their captions and footnotes (then of
  their charts), as docling-eval takes linked captions off the reading order and adds them under their chart in
  the order of their links: an 'Exhibit N' caption then its subtitle, and a caption on two charts on the first;
- flat-levels: every section header is level 1 (a layout model does not see levels);
- reading-order-last: the reading-order line comes after every caption and footnote link in the page's XML, as the
  visualization draws them in that order. ``push`` runs it last whatever revisions it is given, as other revisions
  append the links they draw or copy.
"""

from __future__ import annotations

import copy
import functools
import itertools
import logging
import math
import re
import tempfile
import time
import zipfile
from collections import Counter
from collections.abc import Callable, Collection, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, NamedTuple
from xml.etree import ElementTree
from xml.etree.ElementTree import Element

from .corrections import (
    BOTTOM_MARGIN,
    CAPTION,
    CONTACT,
    POINT_SLACK,
    SIGNATURE_TEXT,
    SOURCE,
    SUBTITLES,
    TOP_MARGIN,
    Box,
    Page,
    TextPage,
    Unit,
    _add_link,
    _area,
    _inside,
    _point_on,
    _points,
    _reaches,
    _xy_order,
    read_page,
)
from .cvat import _document, _page, _value
from .gold import HIDDEN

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
    r'|downloaded by|distributed by|property of)\b',
    re.IGNORECASE,
)
WATERMARK_TEXT = 250  # the longest a watermark's text may be
FIGURES = frozenset({'CHART', 'INFOGRAPHIC'})
LINKS = frozenset({'to_caption', 'to_footnote'})
SAME = 0.9  # two boxes overlapping this much (intersection over union) mark the same thing
TWIN = 0.7  # two boxes of one label overlapping this much are one drawn twice
MARK_PAGES, MARK_IOU = 3, 0.5  # a brand mark: on this many pages at least, its boxes overlapping this much
GUTTER, PIECE = 0.015, 0.08  # blank gutter between charts, narrowest chart: shares of the page width
PEER = 0.3  # the least a piece of a split chart may be, as a share of the largest's area: else a legend
AXIS = 0.5  # a chart has a column (an axis, a frame, a bar's base) inked over this share of its height, labels do not
GROW, PAD, MOVE = 0.015, 2, 3  # tight boxes: ink looked for this share of the width around, padded, least change
GAP = 0.008  # a blank gap this share of the page height ends a chart's ink
INK = 235  # grey levels below this are ink
STACK_GAP = 0.6  # most two stacked lines of a block are apart, as a share of the shorter box's height
SIDE = 0.02  # how far right of a chart, as a share of the page width, its caption or footnote may start
RUNNING, RUNNING_Y = 0.3, 0.02  # a running line: on this share of a document's pages, at this share of the height
REPEATED = 3  # pages a text must be on, at the same height, for repeated-labels to make its labels agree
BLOCKS = frozenset({'page_header', 'page_footer', 'footnote'})  # labels boxed one per paragraph, lines merged
NOTE_MARK = r'sources?\s*:|notes?\s*:|\*|©|\(c\)\s|copyright|[•●■▪◦–-]\s'
MARKER = re.compile(rf'(?i)\s*({NOTE_MARK}|\d{{1,2}}[\s.)])')  # starts a new note
NEW_NOTE = re.compile(rf'(?i)\s*({NOTE_MARK})')  # starts a new note, whatever came before (a number only in sequence)
NOTE_NUMBER = re.compile(r'\s*(\d{1,2})[\s.)]')
PARAGRAPH, PARAGRAPH_GAP = 1.6, 0.9  # a block's paragraphs: this many times its usual gap apart, and this many lines
EMAIL = re.compile(r'[\w.+-]+@[\w-]+\.\w')
AUTHOR_ROW = 70  # the longest line of an author block, in characters: longer is prose that names an e-mail
ENTITY, ENTITY_GAP = 40, 1.2  # an author's entity or location line: its most characters, gap to the block's widest
BOLD = re.compile(r'(?i)bold|bld|black|heavy|demi')  # a bold font's name
BOLD_ROW, PLAIN_ROW = 0.9, 0.1  # a line is bold with this share of bold characters, plain with at most this
ITEM = re.compile(r'\s*([^\w\s]|[no]\s|\(?\d{1,2}[.)]\s|\(?[a-z][.)]\s)')  # a bullet (a symbol font's 'n'), '1.', 'a)'
NUMBERED_ITEM = re.compile(r'\s*\(?\d{1,2}[.)]\s')
INDENT, CONTINUATION = 0.1, 1.5  # a continuation: indented at most this share of the width, this many lines below
LEAD_IN = 90  # the longest a lead-in line ('Key findings:') may be, in characters
WEEKDAYS = r'monday|tuesday|wednesday|thursday|friday|saturday|sunday|mon|tue|tues|wed|thu|thur|thurs|fri|sat|sun'
MONTHS = (
    r'january|february|march|april|may|june|july|august|september|october|november|december'
    r'|jan|feb|mar|apr|jun|jul|aug|sep|sept|oct|nov|dec'
)
PHOTO_LEVELS, PHOTO_SHARE = 64, 0.002  # a photo has this many grey levels holding at least this share of its pixels
NOTE_START = re.compile(r'(?i)\W*(notes?\s*:|\*|©|\(c\)|copyright)')  # a chart's or table's note
SOURCE_START = re.compile(r'(?i)\W*sources?\s*:')  # 'Source:', '• Source:'
NUMBERED = re.compile(r'\s*\d{1,2}\s*[A-Z(]')  # a numbered note at the page bottom: '1 Data as of ...'
NOTE_GAP = 0.015  # the most a note may be under its chart, table or the note above, as a share of the height
SMALL = 0.85  # a footnote's characters are at most this share of the page's body text height
PAGE_NUMBER = re.compile(r'(?i)\W*(page\s*)?\d{1,3}(\s*(of|/)\s*\d{1,3})?\W*')  # '3', 'Page 3', '3 of 12', '- 3 -'
MONTH = r'(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?'
DATE = re.compile(  # a date alone: '15 May 2026', 'January 27, 2025', '5/14/26', '2026-05-14'
    rf'(?i)\W*(\d{{1,2}}\s+{MONTH},?\s+\d{{2,4}}|{MONTH}\s+\d{{1,2}},?\s+\d{{4}}|\d{{1,2}}[/.-]\d{{1,2}}[/.-]\d{{2,4}}|\d{{4}}-\d\d-\d\d)\W*'
)
TEXT_LABELS = frozenset({'text', 'section_header', 'caption', 'footnote', 'page_header', 'page_footer', 'list_item'})
LETTER = re.compile(r'\s*[A-Za-z]?\s*')  # the text layer of a logo drawn as a header: nothing, or a stray letter
WORDS = re.compile(r'(?:[^A-Za-z]*[A-Za-z]){3}')  # a mark that reads as words: three letters at least (not UBS's 'ab')
TITLE_GAP = 0.04  # a chart's title or subtitle: at most this share of the page height above it
FAR_TITLE = 0.15  # or this far, over blank paper
TEXT_PAD = 1.0  # points of blank a tight text box keeps around its characters
MARK_GAP, MARK_GUTTER = 0.006, 0.015  # blank bands and gutters (shares of the page) that set margin marks apart
MARK_NEAR, MARK_SIZE, MARK_WIDTH = 8, 10, 0.6  # pixels clear of other boxes, least size; widest, share of the width
SOLID = 0.8  # share of ink over which a piece in the margin is a bar, not a mark
BAR_REACH, BAR_BLUE = 25, 150  # pixels left of a caption a bar may stand in; least blue of a bar's pixels
LINE_MARK, LINE_WIDTH = 0.011, 8  # a text-less mark at most this tall (share of the page) and this many times as wide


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
        for revise in [*(r for r in revisions if r is not reading_order_last), reading_order_last]:  # always last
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


def _clear(page: Page, top: float, bottom: float, left: float, right: float, notes: bool = False) -> bool:
    """Whether nothing but charts and tables (and with ``notes``, footnotes other than a 'Source:' line, which ends a
    figure) lies between ``top`` and ``bottom`` across ``left`` to ``right``."""
    return not any(
        box.label not in ('picture', 'table')
        and not (notes and box.label == 'footnote' and not SOURCE_START.match(box.text))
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
    """The nearest caption above the box whose left edge is not right of its own, with nothing but charts, tables and
    their notes between them (the closest first, then the furthest right), preferring one on that line in the box's
    own column: a caption left of the box titles it only if the box has none of its own (a row of charts under one
    caption). A note between is a stacked table's own (a figure of several tables); a 'Source:' line ends a figure."""
    x0, y0, x1, _ = box.rect
    above = [
        caption
        for caption in page.boxes
        if caption.label == 'caption'
        and caption.layer == 'BODY'
        and caption.rect[3] <= y0 + POINT_SLACK
        and caption.rect[0] <= x0 + SIDE * page.width
        and _clear(page, caption.rect[3], y0, x0, x1, notes=True)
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


@functools.lru_cache(maxsize=4)
def _colour_image(path: Path) -> Any:
    from PIL import Image

    return Image.open(path).convert('RGB')


Rect = tuple[float, float, float, float]


def _ink(sheet: Sheet, rect: Rect, blank: Sequence[Rect] = ()) -> Any:
    """A mask of the ink in ``rect`` of the page image, with the ``blank`` rectangles left out."""
    from PIL import ImageDraw

    x0, y0, x1, y1 = (round(value) for value in rect)
    image = _page_image(sheet.image)
    mask = image.crop((x0, y0, x1, y1)).point(lambda value: 255 if value < INK else 0)
    draw = ImageDraw.Draw(mask)
    width, height = image.size
    off = [(x0, y0, -1, y1), (width, y0, x1, y1), (x0, y0, x1, -1), (x0, height, x1, y1)]  # past the image's edges
    for bx0, by0, bx1, by1 in [*blank, *off]:
        if bx1 >= bx0 and by1 >= by0:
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


# Text


def _watermark(box: Box) -> bool:
    """Whether the box's text, or its text read backwards (set vertically), is a watermark's."""
    return len(box.text) <= WATERMARK_TEXT and bool(WATERMARK.match(box.text) or WATERMARK.match(box.text[::-1]))


def _sizes(text: TextPage, box: Box) -> list[float]:
    """The font sizes of the PDF's characters inside the box."""
    import pypdfium2.raw as pdfium_c

    x0, y0, x1, y1 = box.rect
    return [
        pdfium_c.FPDFText_GetFontSize(text.text.raw, index)
        for index, (char, (cx0, cy0, cx1, cy1)) in enumerate(text.chars)
        if char.strip() and x0 <= (cx0 + cx1) / 2 <= x1 and y0 <= (cy0 + cy1) / 2 <= y1
    ]


class Row(NamedTuple):
    """A line of text in a box: its rectangle, its text and the share of its characters set in a bold font."""

    rect: Rect
    text: str
    bold: float


def _bold(text: TextPage, index: int) -> bool:
    import ctypes

    import pypdfium2.raw as pdfium_c

    name, flags = ctypes.create_string_buffer(128), ctypes.c_int()
    pdfium_c.FPDFText_GetFontInfo(text.text.raw, index, name, len(name), ctypes.byref(flags))
    weight = pdfium_c.FPDFText_GetFontWeight(text.text.raw, index)
    return weight >= 600 or bool(BOLD.search(name.value.decode('latin-1')))


@functools.lru_cache(maxsize=4096)
def _rows(text: TextPage, rect: Rect) -> tuple[Row, ...]:
    """The visible lines of text in ``rect`` (characters centred in it, not set under HIDDEN points), top down."""
    import pypdfium2.raw as pdfium_c

    x0, y0, x1, y1 = rect
    found: list[list[Any]] = []  # each line: x0, y0, x1, y1, text, bold characters, characters
    for index, (char, r) in enumerate(text.chars):
        if not (x0 <= (r[0] + r[2]) / 2 <= x1 and y0 <= (r[1] + r[3]) / 2 <= y1):
            continue
        if not char.strip():
            if found:
                found[-1][4] += ' '
            continue
        if pdfium_c.FPDFText_GetFontSize(text.text.raw, index) < HIDDEN:
            continue
        row = found[-1] if found else None
        if row and r[1] < row[3] and r[3] > row[1] and r[0] >= row[0]:  # on the line, further right
            row[1:4] = [min(row[1], r[1]), max(row[2], r[2]), max(row[3], r[3])]
            row[4] += char
        else:
            row = [*r, char, 0, 0]
            found.append(row)
        row[5] += _bold(text, index)
        row[6] += 1
    rows = (Row((a, b, c, d), ' '.join(t.split()), bold / count) for a, b, c, d, t, bold, count in found)
    return tuple(sorted(rows, key=lambda row: row.rect[1]))


def _sheet_rows(sheet: Sheet, box: Box) -> tuple[Row, ...]:
    return _rows(sheet.text, box.rect) if sheet.text is not None else ()


def _gaps(rows: Sequence[Row]) -> list[float]:
    """The blank between each line and the next."""
    return [lower.rect[1] - upper.rect[3] for upper, lower in itertools.pairwise(rows)]


def _height(row: Row) -> float:
    return row.rect[3] - row.rect[1]


def _piece(box: Box, rows: Sequence[Row], pad: float, label: str | None = None) -> Box:
    """A new box like ``box`` (``label``, if given) over its ``rows``, padded."""
    piece = Box(copy.deepcopy(box.element), ' '.join(row.text for row in rows))
    piece.rect = (
        min(row.rect[0] for row in rows) - pad,
        min(row.rect[1] for row in rows) - pad,
        max(row.rect[2] for row in rows) + pad,
        max(row.rect[3] for row in rows) + pad,
    )
    if label:
        piece.label = label
    return piece


def _split(
    sheet: Sheet, lines: list[Line], box: Box, rows: Sequence[Row], cuts: Collection[int], label: str | None = None
) -> None:
    """Replace ``box`` with one box per run of its rows, cut before each row in ``cuts``."""
    bounds = [0, *sorted(cuts), len(rows)]
    pieces = [_piece(box, rows[i:j], TEXT_PAD * sheet.text.sx, label) for i, j in itertools.pairwise(bounds)]
    _replace(sheet.page, lines, box, pieces)


def _remove(page: Page, lines: list[Line], doomed: list[Box]) -> None:
    """Delete the boxes from the page, its reading order and its links."""
    for box in doomed:
        page.image.remove(box.element)
        page.boxes.remove(box)
    if doomed:
        write_lines(page, lines)


def _norm(text: str) -> str:
    """The text's letters, lower-cased, for matching a running line across pages (dates and page numbers differ)."""
    return re.sub(r'[\W\d_]+', '', text.lower())[:40]


Texts = dict[str, list[tuple[Sheet, Box]]]  # a document's boxes by their text (_norm)


def _texts(document: list[Sheet]) -> Texts:
    found: Texts = {}
    for sheet in document:
        for box in sheet.page.boxes:
            found.setdefault(_norm(box.text), []).append((sheet, box))
    return found


def _repeats(texts: Texts, box: Box, height: float) -> list[Box]:
    """The boxes of the document with the box's text at its height (to RUNNING_Y of the page), one per page."""
    text, middle = _norm(box.text), (box.rect[1] + box.rect[3]) / 2
    found: dict[Sheet, Box] = {}
    for sheet, other in texts.get(text, []) if len(text) >= 3 else []:
        if abs((other.rect[1] + other.rect[3]) / 2 - middle) <= RUNNING_Y * height:
            found.setdefault(sheet, other)
    return list(found.values())


# Revisions


def hidden_boxes(sheet: Sheet, document: list[Sheet]) -> Counter[str]:
    page = sheet.page
    if sheet.image is None:
        return Counter()
    doomed = [
        box
        for box in page.boxes
        if box.label not in ('picture', 'table')
        and not _watermark(box)  # some are drawn in a grey too light to count as ink
        and _sizes(sheet.text, box)
        and _ink(sheet, box.rect).getbbox() is None
    ]
    _remove(page, read_lines(page), doomed)
    return _count('box of invisible text (set under HIDDEN points, or in white), over no ink, deleted', len(doomed))


def chart_tables(sheet: Sheet, document: list[Sheet]) -> Counter[str]:
    page = sheet.page
    lines = read_lines(page)
    changed = 0
    for table in [box for box in page.boxes if box.label == 'table']:
        for picture in [box for box in page.boxes if box.label == 'picture' and _iou(box, table) > 0]:
            x0, y0, x1, y1 = picture.rect
            tx0, ty0, tx1, ty1 = table.rect
            sides = [  # the picture's parts clear of the table: above, below, left and right of it
                (x0, y0, x1, min(y1, ty0 - PAD)),
                (x0, max(y0, ty1 + PAD), x1, y1),
                (x0, y0, min(x1, tx0 - PAD), y1),
                (max(x0, tx1 + PAD), y0, x1, y1),
            ]
            kept = max(sides, key=lambda r: max(0.0, r[2] - r[0]) * max(0.0, r[3] - r[1]))
            if kept[2] > kept[0] and kept[3] > kept[1]:  # else it is inside the table: table-pictures' case
                picture.rect = kept
                changed += 1
    if changed:
        write_lines(page, lines)
    return _count('picture over a table cut back to its part clear of the table', changed)


def table_pictures(sheet: Sheet, document: list[Sheet]) -> Counter[str]:
    page = sheet.page
    doomed = [box for box in page.boxes if box.label == 'picture' and _in_table(page, box)]
    _remove(page, read_lines(page), doomed)
    return _count("picture inside a table (the table's content) deleted", len(doomed))


def furniture_zones(sheet: Sheet, document: list[Sheet]) -> Counter[str]:
    page = sheet.page
    least = max(2, math.ceil(RUNNING * len(document)))
    texts = _texts(document)

    def one_off(box: Box) -> bool:
        """An author block on this page only (a page-1 sidebar, a back-page team list): text, wherever it sits."""
        pages = {id(other) for other, _ in texts.get(_norm(box.text), [])}
        return len(box.text) <= SIGNATURE_TEXT and bool(EMAIL.search(box.text)) and len(pages) == 1

    def margin(box: Box) -> bool:
        """Whether the box is page furniture wherever it sits, so not main content."""
        running = (
            box.label in ('text', 'section_header', 'footnote')
            and not SOURCE.search(box.text)
            and len(_repeats(texts, box, page.height)) >= least
        )
        if box.label == 'document_index' or (box.label in TEXT_LABELS and one_off(box) and not _watermark(box)):
            return False
        return (
            box.label in ('page_header', 'page_footer')
            or box.layer == 'FURNITURE'
            or (box.label == 'picture' and _attribute(box, 'type') not in FIGURES)
            or (box.label in ('text', 'section_header') and bool(CONTACT.search(box.text)))
            or (box.label == 'text' and bool(PAGE_NUMBER.fullmatch(box.text) or DATE.fullmatch(box.text)))
            or running
            or _watermark(box)
        )

    changed: Counter[str] = Counter()
    for box in page.boxes:
        if box.label in TEXT_LABELS and one_off(box) and not _watermark(box):
            label = 'text' if box.label in ('page_header', 'page_footer') else box.label
            if (box.label, box.layer) != (label, 'BODY'):
                box.label, box.layer = label, 'BODY'
                changed['author block on one page only (a page-1 sidebar, a team list) to the body'] += 1
        elif box.label == 'document_index' and box.layer != 'BODY':
            box.layer = 'BODY'
            changed['contents list to the body'] += 1
    furniture = [box for box in page.boxes if box.layer != 'BACKGROUND' and margin(box)]
    main = [box for box in page.boxes if box.layer == 'BODY' and box not in furniture]
    # a page of nothing but furniture (a list of contacts) is all main content: its text is the body
    top, bottom = (min(b.rect[1] for b in main), max(b.rect[3] for b in main)) if main else (0.0, page.height)
    for box in furniture:
        above = bool(main) and box.rect[3] <= top + POINT_SLACK
        below = bool(main) and box.rect[1] >= bottom - POINT_SLACK
        if _watermark(box) or box.layer == 'BACKGROUND':
            continue
        if box.label == 'picture':
            if (above or below) and box.layer != 'FURNITURE':
                box.layer = 'FURNITURE'
                _set_attribute(box, 'type', 'OTHER' if _attribute(box, 'type') == 'OTHER' else 'LOGO')
                changed['picture above or below the main content to a FURNITURE logo'] += 1
        elif above or below:
            label = 'page_header' if above else 'page_footer'
            if (box.label, box.layer) != (label, 'FURNITURE'):
                box.label, box.layer = label, 'FURNITURE'
                changed[f'box {"above" if above else "below"} the main content to a {label}'] += 1
        elif box.layer == 'FURNITURE' and box.label not in ('page_header', 'page_footer'):
            box.layer = 'BODY'
            changed['furniture text level with the main content to the body'] += 1
    return changed


def repeated_labels(sheet: Sheet, document: list[Sheet]) -> Counter[str]:
    changed = 0
    texts = _texts(document)
    for box in sheet.page.boxes:
        if box.label not in TEXT_LABELS or _watermark(box):
            continue
        same = [other for other in _repeats(texts, box, sheet.page.height) if other.label in TEXT_LABELS]
        if len(same) < REPEATED:
            continue
        label, most = Counter(other.label for other in same).most_common(1)[0]
        layer = 'FURNITURE' if label in ('page_header', 'page_footer') else 'BODY'  # furniture is the label
        if 2 * most > len(same) and (box.label, box.layer) != (label, layer):
            box.label, box.layer = label, layer
            changed += 1
    return _count('repeated text given the label most of its pages have', changed)


def flat_levels(sheet: Sheet, document: list[Sheet]) -> Counter[str]:
    changed = sum(_set_attribute(box, 'level', '1') for box in sheet.page.boxes if box.label == 'section_header')
    return _count('section header level set to 1', changed)


def watermarks(sheet: Sheet, document: list[Sheet]) -> Counter[str]:
    page = sheet.page
    lines = read_lines(page)
    lined = {box for _, boxes in lines for box in boxes}
    marks = [box for box in page.boxes if _watermark(box)]
    wrong = [box for box in marks if (box.label, box.layer) != ('page_footer', 'FURNITURE') or box in lined]
    for box in wrong:
        box.label, box.layer = 'page_footer', 'FURNITURE'
    if wrong:
        write_lines(page, [(line, [box for box in boxes if box not in wrong]) for line, boxes in lines])
    return _count('watermark to a page footer off the reading order', len(wrong))


def duplicate_boxes(sheet: Sheet, document: list[Sheet]) -> Counter[str]:
    page = sheet.page
    lined = {box for _, boxes in read_lines(page) for box in boxes}
    loose = [box for box in page.boxes if box not in lined]

    def twin(box: Box, other: Box) -> bool:
        """A picture and a table on one spot, or two boxes of one label drawn over each other."""
        swapped = {box.label, other.label} == {'picture', 'table'} and _iou(box, other) > SAME
        return swapped or (box.label == other.label and _iou(box, other) > TWIN)

    twins = [box for box in loose if any(twin(box, other) for other in lined)]
    for box in twins:
        page.image.remove(box.element)
        page.boxes.remove(box)
    return _count('box drawn over another, off every line, deleted', len(twins))


def _type_line(page: Page, rect: Rect) -> bool:
    """Whether a mark with no text layer is shaped like one line of small type (BofA's 'BofA GLOBAL RESEARCH' over its
    pages), so a page header or footer, not a logo: designed logos (Morgan Stanley's, J.P. Morgan's) are taller."""
    height = rect[3] - rect[1]
    return height <= LINE_MARK * page.height and rect[2] - rect[0] >= LINE_WIDTH * height


def empty_headers(sheet: Sheet, document: list[Sheet]) -> Counter[str]:
    changed = 0
    for box in sheet.page.boxes:
        if (
            box.label in ('page_header', 'page_footer')
            and LETTER.fullmatch(box.text)
            and not _type_line(sheet.page, box.rect)
        ):
            box.label, box.layer = 'picture', 'FURNITURE'
            _set_attribute(box, 'type', 'LOGO')
            changed += 1
    return _count('header or footer with no text (a logo) to a FURNITURE logo', changed)


def _same_place(box: Box, document: list[Sheet]) -> list[Box]:
    """The box on each page of the document (its own included) drawn where it is: overlapping it MARK_IOU at least."""
    return [
        found
        for other in document
        if (found := max(other.page.boxes, key=lambda candidate: _iou(candidate, box), default=None))
        and _iou(found, box) >= MARK_IOU
    ]


def brand_marks(sheet: Sheet, document: list[Sheet]) -> Counter[str]:
    page = sheet.page
    lines = read_lines(page)
    changed = 0
    for box in page.boxes:
        margin = box.rect[3] <= TOP_MARGIN * page.height or box.rect[1] >= BOTTOM_MARGIN * page.height
        logo = (box.label, box.layer, _attribute(box, 'type')) == ('picture', 'FURNITURE', 'LOGO')
        if not margin or logo or WORDS.match(box.text) or (box.label != 'picture' and _type_line(page, box.rect)):
            continue  # a mark with a text layer, or set as a line of type, is a page header or footer
        same = _same_place(box, document)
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
        other chart or table (a title shared by a row of panels is their subcaption), under the figure's caption.
        Further above than TITLE_GAP (JPM sets its subtitles well clear of the plot) only over blank paper."""
        gap = chart.rect[1] - title.rect[3]
        blank = (
            max(chart.rect[0], title.rect[0]),
            title.rect[3] + PAD,
            min(chart.rect[2], title.rect[2]),
            chart.rect[1],
        )
        above = -POINT_SLACK <= gap and (
            gap <= TITLE_GAP * page.height
            or (
                gap <= FAR_TITLE * page.height
                and _across(title, chart)
                and sheet.image is not None
                and _ink(sheet, blank).getbbox() is None
            )
        )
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


def _panels(page: Page, ink: Any, origin: tuple[float, float]) -> list[Rect]:
    """The charts in an ink mask whose top left is at ``origin`` on the page, in reading order: cut at blank bands
    across it, then at blank gutters down each row, and so on (a grid of charts, a stack of them), as long as every
    piece is a chart with an axis of its own and of a size with the others, not a title, a legend or a band of labels."""
    for axis, size in ((1, page.height), (0, page.width)):
        spans = _spans(ink.getprojection()[axis], GUTTER * page.width)
        if len(spans) < 2 or any(end - start < PIECE * size for start, end in spans):
            continue
        pieces = []
        for start, end in spans:
            cut = (start, 0, end, ink.height) if axis == 0 else (0, start, ink.width, end)
            x0, y0, x1, y1 = ink.crop(cut).getbbox()
            left, top = origin[0] + cut[0] + x0, origin[1] + cut[1] + y0
            pieces.append(
                ((left, top, origin[0] + cut[0] + x1, origin[1] + cut[1] + y1), ink.crop(cut).crop((x0, y0, x1, y1)))
            )
        areas = [mask.width * mask.height for _, mask in pieces]
        if all(_has_axis(mask) for _, mask in pieces) and min(areas) >= PEER * max(areas):
            return [rect for (rect, mask) in pieces for rect in _panels(page, mask, rect[:2])]
    return [(origin[0], origin[1], origin[0] + ink.width, origin[1] + ink.height)]


def split_charts(sheet: Sheet, document: list[Sheet]) -> Counter[str]:
    page = sheet.page
    if sheet.image is None:
        return Counter()
    lines = read_lines(page)
    changed = 0
    for box in [box for box in _body_pictures(page) if _attribute(box, 'type') in FIGURES]:
        ink = _ink(sheet, box.rect)
        if not ink.getbbox() or len(panels := _panels(page, ink, box.rect[:2])) < 2:
            continue
        pieces = []
        for rect in panels:
            piece = Box(copy.deepcopy(box.element), '')
            piece.rect = rect
            pieces.append(piece)
        _replace(page, lines, box, pieces)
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
    for box in _containers(page):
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
    return _count('chart or table box fitted to its ink', changed)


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
            under = {note for note in notes if note.rect[1] >= member.rect[3] - POINT_SLACK}  # not a table's above
            own = {note for note in under if _across(note, member)}
            if (note := _footnote_below(page, [member])) and _across(note, member):
                own.add(note)
            own = own or under  # a chart's own source, else the figure's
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


# Page 1 of these documents (hash prefix): a point in the box (image pixels), its label and its new label. A series
# name or kicker over the title is text in its own box (a label 'text+section_header' cuts it off the title, its first
# line); the standfirst under the title is a section header. Mislabelled dates and desk lines beside them are text.
# fmt: off
PAGE_ONE: dict[str, Sequence[tuple[int, int, str, str]]] = {
    'eedbf2e2': [(194, 239, 'section_header', 'text')],  # Cross Asset Research
    '7e31619b': [(404, 280, 'section_header', 'text'), (302, 329, 'text', 'section_header')],
    **dict.fromkeys(  # Citi: the series name ('Oil Monitor')
        ['01fe4110', 'aa22f8bc', '94fc90b4', '970489b4', '733c0a05', '8cd3d5d3', '7a48807d', '08748948', '138c1812',
         'c9fbfdb3'],
        ((150, 275, 'section_header', 'text'),),
    ),
    'a8604d1c': [(146, 223, 'section_header', 'text'), (246, 262, 'section_header', 'text')],  # Economics, series
    'e2674d54': [(146, 223, 'section_header', 'text'), (170, 259, 'section_header', 'text')],
    'e42ba450': [(416, 162, 'section_header', 'text'), (491, 204, 'section_header', 'text')],
    'a75244a7': [(531, 189, 'page_header', 'text')],
    '3bec5c1d': [(540, 184, 'page_header', 'text')],
    '64ae5108': [
        (183, 93, 'section_header', 'page_header'), (146, 129, 'section_header', 'page_header'),  # Deutsche Bank Research
        (845, 219, 'section_header', 'text'),  # Date
        (146, 223, 'section_header', 'text'), (252, 259, 'section_header', 'text'),
    ],
    '503f02d2': [(242, 171, 'section_header', 'text')],  # US WEEKLY KICKSTART
    '4a4b6601': [(264, 197, 'section_header', 'text+section_header')],  # EUROPE WEEKLY KICKSTART / Quality Control
    '1824d95f': [(476, 198, 'section_header', 'text'), (482, 263, 'text', 'section_header')],  # JPM: series, title
    '60340fdd': [(392, 222, 'section_header', 'text'), (468, 311, 'text', 'section_header')],
    '0079295c': [(346, 198, 'section_header', 'text'), (315, 248, 'text', 'section_header')],
    'a0810f5f': [(346, 198, 'section_header', 'text'), (404, 248, 'text', 'section_header')],
    'b057371f': [(346, 198, 'section_header', 'text'), (930, 339, 'section_header', 'text')],
    'fd7a41dc': [(394, 198, 'section_header', 'text')],
    '3e82cdf6': [(341, 194, 'section_header', 'text')],
    '07fdbf7e': [(440, 222, 'section_header', 'text'), (415, 296, 'text', 'section_header')],
    '10781475': [(437, 218, 'section_header', 'text'), (466, 311, 'text', 'section_header')],
    '84f00bd5': [(489, 198, 'section_header', 'text')],
    'bacd8cdd': [(446, 266, 'section_header', 'text')],  # J.P. Morgan Perspectives
    **dict.fromkeys(  # MS: the series line ('Commodity Matters | Europe')
        ['d7fb1eb0', '2d21d95f', '8755ffe9', 'e1a38c34', '3a19dccd', '0608dcbd'], ((200, 174, 'section_header', 'text'),)
    ),
    'da51023b': [(179, 216, 'section_header', 'text')],  # GLOBAL CREDIT STRATEGY
    **dict.fromkeys(  # UBS: the series name ('Global Rates Strategy')
        ['495037f6', '6ddb29dc', '88fed040'], ((200, 250, 'section_header', 'text'),)
    ),
    'ca61a8da': [(200, 250, 'section_header', 'text'), (197, 379, 'text', 'section_header')],
    '5c048892': [(200, 250, 'section_header', 'text'), (311, 379, 'text', 'section_header')],
    '39e06b47': [(317, 238, 'section_header', 'text')],
    **dict.fromkeys(  # BofA: the series name ('BofA on USA')
        ['48f4c9e1', '2855cf81', '07f63486', '67cd2b66'], ((150, 125, 'section_header', 'text'),)
    ),
    '1966721d': [(150, 125, 'section_header', 'text'), (916, 329, 'section_header', 'text')],  # and the date
    '395b941f': [(358, 236, 'section_header', 'text')],  # State Street: the kicker
}
# fmt: on


def page_one(sheet: Sheet, document: list[Sheet]) -> Counter[str]:
    page = sheet.page
    fixes = PAGE_ONE.get(_document(Path(page.name).name)[:8], []) if sheet is document[0] else []
    lines = read_lines(page) if fixes else []
    changed: Counter[str] = Counter()
    for x, y, label, new in fixes:
        under = [
            b for b in page.boxes if b.label == label and b.rect[0] <= x <= b.rect[2] and b.rect[1] <= y <= b.rect[3]
        ]
        if not under:
            continue
        box = min(under, key=lambda b: (b.rect[2] - b.rect[0]) * (b.rect[3] - b.rect[1]))
        if '+' in new:
            first, rest = new.split('+')
            if len(rows := _sheet_rows(sheet, box)) < 2:
                continue
            pad = TEXT_PAD * sheet.text.sx
            _replace(page, lines, box, [_piece(box, rows[:1], pad, first), _piece(box, rows[1:], pad, rest)])
            write_lines(page, lines)
        else:
            box.label, box.layer = new, 'FURNITURE' if new in ('page_header', 'page_footer') else 'BODY'
        changed[f'page 1: {label} to {new.replace("+", " and ")}'] += 1
    return changed


def paragraphs(sheet: Sheet, document: list[Sheet]) -> Counter[str]:
    page = sheet.page
    lines = read_lines(page)

    def line(box: Box, last: bool) -> float:
        """The height of the box's last (or first) line of text; of the box, if it has no text layer."""
        rows = _sheet_rows(sheet, box)
        return _height(rows[-1 if last else 0]) if rows else box.rect[3] - box.rect[1]

    def stacked(upper: Box, lower: Box, reach: float | None = None) -> bool:
        """Whether ``lower`` sits right under ``upper`` as the next line of its block: a page header's, footer's or
        footnote's (not past a marker that starts a new one: 'Source:', 'Note:', '*', a footnote number, a bullet),
        or an author's lines: lined up on the left (a header's or footer's also on the right, or centred), at most
        STACK_GAP of a line apart (or ``reach``). Nothing lies between them: two paragraphs set a header or a
        paragraph apart are not."""
        gap = lower.rect[1] - upper.rect[3]
        (ux0, uy0, ux1, uy1), (lx0, ly0, lx1, ly1) = upper.rect, lower.rect
        aligned = abs(ux0 - lx0) <= MOVE or (
            upper.label in ('page_header', 'page_footer')
            and min(abs(ux1 - lx1), abs(ux0 + ux1 - lx0 - lx1) / 2) <= MOVE
        )
        return (
            upper.label == lower.label in {*BLOCKS, 'text'}
            and not (lower.label == 'footnote' and MARKER.match(lower.text))
            and upper.layer == lower.layer
            and aligned
            and -POINT_SLACK <= gap <= (STACK_GAP * min(ux1 - ux0, uy1 - uy0, ly1 - ly0) if reach is None else reach)
            and (reach is not None or gap <= STACK_GAP * min(line(upper, True), line(lower, False)))  # slow: last
            and not any(
                box is not upper
                and box is not lower
                and _across(box, upper)
                and upper.rect[3] - POINT_SLACK < (box.rect[1] + box.rect[3]) / 2 < lower.rect[1] + POINT_SLACK
                for box in page.boxes
            )
        )

    def continues(upper: Box, lower: Box) -> bool:
        """Whether ``lower`` is merged into ``upper``: the next line of a page header's, footer's or footnote's block
        (a title and its date), but not the next author; an author's contact line; or an author's entity or location
        line, as far under them as their lines are apart. Pictures are never merged."""
        author = CONTACT.search(upper.text)
        if upper.label in BLOCKS:
            return stacked(upper, lower) and not (
                author and CONTACT.search(lower.text) and not CONTACT.match(lower.text)
            )
        if CONTACT.match(lower.text):
            return stacked(upper, lower)
        if not author or len(lower.text) > ENTITY or CONTACT.search(lower.text) or upper.label != lower.label:
            return False
        gaps = _gaps(_sheet_rows(sheet, upper))
        return bool(gaps) and stacked(upper, lower, ENTITY_GAP * max(gaps))

    merged = 0
    while pair := next(((a, b) for a in page.boxes for b in page.boxes if a is not b and continues(a, b)), None):
        _merge(page, lines, *pair)
        merged += 1
    moved = 0
    order = next((boxes for line, boxes in lines if line.get('label') == 'reading_order'), [])
    for upper in sorted(page.boxes, key=lambda box: box.rect[1]):
        if upper.label in ('page_header', 'page_footer'):
            continue  # furniture-order reads those
        lower = next((b for b in page.boxes if b is not upper and stacked(upper, b)), None)
        if lower in order and upper in order and order.index(lower) != order.index(upper) + 1:
            order.remove(lower)
            order.insert(order.index(upper) + 1, lower)
            moved += 1
    if merged or moved:
        write_lines(page, lines)
    return _count('stacked lines of a header, footer, footnote or author block merged into one box', merged) + _count(
        "block's stacked lines put one after another in the reading order", moved
    )


def _new_box(page: Page, label: str, rect: Rect, layer: str, kind: str | None = None) -> Box:
    box = Box(ElementTree.SubElement(page.image, 'box', label=label, source='auto', occluded='0', z_order='0'), '')
    box.rect, box.layer = rect, layer
    if kind:
        _set_attribute(box, 'type', kind)
    page.boxes.append(box)
    return box


def _main(page: Page) -> tuple[float, float] | None:
    """The top and bottom of the page's main content: its body boxes. None if it has none."""
    main = [box for box in page.boxes if box.layer == 'BODY' and box.label not in ('page_header', 'page_footer')]
    return (min(b.rect[1] for b in main), max(b.rect[3] for b in main)) if main else None


def _pieces(sheet: Sheet, zone: Rect, blank: Sequence[Rect]) -> list[Rect]:
    """The separate marks of ink in the zone, outside the ``blank`` rectangles: rows of ink split at blank bands,
    each split at blank gutters, so that marks set apart (BNP's logo and its tagline) are never one. Rules (lines of
    ink wider than MARK_WIDTH of the page) are left out, so that a mark over a rule (BofA's) stands apart."""
    from PIL import ImageDraw

    ink = _ink(sheet, zone, blank)
    for y in range(ink.height):
        if ink.crop((0, y, ink.width, y + 1)).histogram()[255] > MARK_WIDTH * sheet.page.width:
            ImageDraw.Draw(ink).line((0, y, ink.width, y), fill=0)
    found = []
    for top, bottom in _spans(ink.getprojection()[1], MARK_GAP * sheet.page.height):
        row = ink.crop((0, top, ink.width, bottom))
        for left, right in _spans(row.getprojection()[0], MARK_GUTTER * sheet.page.width):
            x0, y0, x1, y1 = row.crop((left, 0, right, row.height)).getbbox()
            found.append((zone[0] + left + x0, zone[1] + top + y0, zone[0] + left + x1, zone[1] + top + y1))
    return found


def margin_marks(sheet: Sheet, document: list[Sheet]) -> Counter[str]:
    page = sheet.page
    if sheet.image is None or (main := _main(page)) is None:
        return Counter()
    near = [
        (b.rect[0] - MARK_NEAR, b.rect[1] - MARK_NEAR, b.rect[2] + MARK_NEAR, b.rect[3] + MARK_NEAR) for b in page.boxes
    ]
    changed: Counter[str] = Counter()
    for zone, header in (
        ((0.0, 0.0, page.width, main[0] - PAD), True),
        ((0.0, main[1] + PAD, page.width, page.height), False),
    ):
        if zone[3] - zone[1] < MARK_SIZE:
            continue
        for rect in _pieces(sheet, zone, near):
            x0, y0, x1, y1 = rect
            if (
                min(x1 - x0, y1 - y0) < MARK_SIZE / 2
                or max(x1 - x0, y1 - y0) < MARK_SIZE
                or x1 - x0 > MARK_WIDTH * page.width
            ):
                continue  # a rule, a speck, or a banner behind boxed text
            if any(x0 <= n[2] + 1 and n[0] - 1 <= x1 and y0 <= n[3] + 1 and n[1] - 1 <= y1 for n in near):
                continue  # what is left of a boxed thing: a badge behind a page number, a photo's edge
            if x0 <= zone[0] + 1 or y0 <= zone[1] + 1 or x1 >= zone[2] - 1 or y1 >= zone[3] - 1:
                continue  # cut off by the zone's edge: a stripe bleeding off the page, or running into the body
            mask = _ink(sheet, rect)
            if mask.histogram()[255] > SOLID * mask.width * mask.height:
                continue  # a solid bar (over a caption, under a page), not a mark
            rect = (x0 - PAD, y0 - PAD, x1 + PAD, y1 + PAD)
            if len(re.findall(r'[A-Za-z]', sheet.text.text_in(rect))) >= 3:  # selectable text: a header or footer
                label = 'page_header' if header else 'page_footer'
                _new_box(page, label, rect, 'FURNITURE')
                changed[f'unboxed text in the margin boxed as a {label}'] += 1
            elif _type_line(page, rect):
                label = 'page_header' if header else 'page_footer'
                _new_box(page, label, rect, 'FURNITURE')
                changed[f'unboxed line of type with no text layer in the margin boxed as a {label}'] += 1
            else:
                _new_box(page, 'picture', rect, 'FURNITURE', 'LOGO')
                changed['unboxed mark in the margin boxed as a logo'] += 1
    return changed


def _line_height(text: TextPage, box: Box) -> float | None:
    heights = sorted(r[3] - r[1] for char, r in text.chars_in(box.rect) if char.strip())
    return heights[len(heights) // 2] if heights else None


def notes_to_footnotes(sheet: Sheet, document: list[Sheet]) -> Counter[str]:
    page = sheet.page
    changed: Counter[str] = Counter()
    body = sorted((b for b in page.boxes if b.layer == 'BODY'), key=lambda b: b.rect[1])
    texts = [b for b in body if b.label == 'text']
    heights = sorted(h for b in texts if sheet.text and (h := _line_height(sheet.text, b)))
    usual = heights[len(heights) // 2] if heights else None
    for box in [b for b in body if b.label in ('text', 'list_item')]:
        hangs = any(  # directly under a chart, table or note, in its column
            (
                other.label in ('table', 'footnote')
                or (other.label == 'picture' and _attribute(other, 'type') in FIGURES)
            )
            and _across(other, box)
            and -POINT_SLACK <= box.rect[1] - other.rect[3] <= NOTE_GAP * page.height
            for other in body
        )
        last = not any(
            b.rect[1] >= box.rect[3] - POINT_SLACK and b.label not in ('footnote',) for b in body if b is not box
        )
        small = usual is not None and (height := _line_height(sheet.text, box)) is not None and height <= SMALL * usual
        if SOURCE_START.match(box.text):
            why = "a 'Source:' line"
        elif hangs and NOTE_START.match(box.text):
            why = "a chart's or table's note"
        elif box.label == 'text' and last and small and NUMBERED.match(box.text) and not DATE.match(box.text):
            why = 'a numbered note at the page bottom'
        else:
            continue
        box.label = 'footnote'
        changed[f'{why} to a footnote'] += 1
    return changed


@functools.lru_cache(maxsize=4)
def _visible(text: TextPage) -> list[Rect]:
    """The rectangles of the page's visible characters (not set under HIDDEN points)."""
    import pypdfium2.raw as pdfium_c

    return [
        rect
        for index, (char, rect) in enumerate(text.chars)
        if char.strip() and pdfium_c.FPDFText_GetFontSize(text.text.raw, index) >= HIDDEN
    ]


def tight_text(sheet: Sheet, document: list[Sheet]) -> Counter[str]:
    page = sheet.page
    if sheet.text is None:
        return Counter()
    lines = read_lines(page)
    chars = _visible(sheet.text)
    pad = TEXT_PAD * sheet.text.sx
    changed = 0
    for box in page.boxes:
        x0, y0, x1, y1 = box.rect
        inside = [r for r in chars if x0 <= (r[0] + r[2]) / 2 <= x1 and y0 <= (r[1] + r[3]) / 2 <= y1]
        if box.label not in TEXT_LABELS or not inside:
            continue
        rect = (
            min(r[0] for r in inside) - pad,
            min(r[1] for r in inside) - pad,
            max(r[2] for r in inside) + pad,
            max(r[3] for r in inside) + pad,
        )
        if max(abs(new - old) for new, old in zip(rect, box.rect, strict=True)) <= MOVE:
            continue
        others = [other for other in page.boxes if other is not box]
        if sheet.image is not None and _ink(sheet, box.rect, [rect, *(o.rect for o in others)]).getbbox():
            continue  # ink in the box beyond its characters (a bullet or label drawn as a graphic): left as drawn
        before, touching = box.rect, {other for other in others if _iou(box, other) > 0}
        box.rect = rect
        if any(_iou(box, other) > 0 for other in others if other not in touching):
            box.rect = before  # it would run into a neighbour
            continue
        changed += 1
    if changed:
        write_lines(page, lines)
    return _count('text box fitted to its characters', changed)


def page_footnotes(sheet: Sheet, document: list[Sheet]) -> Counter[str]:
    page = sheet.page
    lines = read_lines(page)
    noted = {pair[0] for line, boxes in lines if line.get('label') == 'to_footnote' and (pair := _link(boxes))}
    notes = [box for box in page.boxes if box.label == 'footnote' and box.layer == 'BODY']
    containers = _containers(page)
    if not notes or not containers:
        return Counter()
    last = max(notes, key=lambda box: box.rect[3])
    text = [box for box in page.boxes if box.layer == 'BODY' and box.label in ('text', 'list_item')]
    if any(c.rect[3] > last.rect[1] + POINT_SLACK for c in containers):
        return Counter()  # a chart under it: not the page's note
    if any(box.rect[3] <= last.rect[1] for box in text) and not _page_source(page, last, notes):
        return Counter()  # text above it: not a page of figures with one note
    lonely = [box for box in containers if box not in noted]
    for box in lonely:
        _add_link(page, 'to_footnote', box, last)
    return _count("chart or table linked to its page's only footnote", len(lonely))


def _page_source(page: Page, note: Box, notes: list[Box]) -> bool:
    """Whether ``note`` is a page's source line under its text (State Street): the page's only footnote, a 'Source:'
    line, the last body box on the page, under text in its column rather than under a chart or table."""
    body = [box for box in page.boxes if box.layer == 'BODY' and box is not note]
    above = [box for box in body if _across(box, note) and box.rect[3] <= note.rect[1] + POINT_SLACK]
    return (
        len(notes) == 1
        and bool(SOURCE_START.match(note.text))
        and all(box.rect[3] <= note.rect[1] + POINT_SLACK for box in body)
        and bool(above)
        and max(above, key=lambda box: box.rect[3]).label in ('text', 'list_item')
    )


def _off_by_design(page: Page, box: Box) -> bool:
    """Watermarks, BACKGROUND boxes and boxes inside a chart or table stay off the reading order."""
    nested = any(
        other is not box and other.label in ('picture', 'table') and _inside(box, other) for other in page.boxes
    )
    return (box.label == 'page_footer' and _watermark(box)) or nested or box.layer == 'BACKGROUND'


def reading_order_orphans(sheet: Sheet, document: list[Sheet]) -> Counter[str]:
    page = sheet.page
    lines = read_lines(page)
    order = next((boxes for line, boxes in lines if line.get('label') == 'reading_order'), None)
    if not order:
        return Counter()
    missing = [box for box in page.boxes if box not in order and not _off_by_design(page, box)]
    for box in sorted(missing, key=lambda box: (box.rect[1], box.rect[0])):
        above = [other for other in order if other.rect[1] < box.rect[1] and _across(other, box)]  # in its column
        below = [other for other in order if other.rect[1] >= box.rect[1] and _across(other, box)]
        if above:
            order.insert(order.index(max(above, key=lambda other: other.rect[3])) + 1, box)
        elif below:
            order.insert(order.index(min(below, key=lambda other: other.rect[1])), box)
        else:
            order.append(box)
    if missing:
        write_lines(page, lines)
    return _count('box missing from the reading order put in its place', len(missing))


def _author_cuts(rows: Sequence[Row], mails: list[int]) -> set[int]:
    """Where each author after the first starts: blocks of one size, each with one e-mail and starting with no contact,
    after at most one line over them all with no contact (a desk or legal entity); else as far above each e-mail as the first author's
    (lines left over between two authors, an entity's, a box of their own), or failing that at the widest gap before
    a line that does not start with a contact."""
    for lead in (0, 1):
        size, rest = divmod(len(rows) - lead, len(mails))
        starts = range(lead, len(rows), size or 1)
        if (
            size
            and not rest
            and not (lead and CONTACT.search(rows[0].text))
            and all(sum(start <= m < start + size for m in mails) == 1 for start in starts)
            and not any(CONTACT.match(rows[start].text) for start in starts)
        ):
            return set(starts) - {0}
    cuts: set[int] = set()
    offset = mails[0]  # how far the first author's e-mail is below their name
    trailing = None  # how many lines (an entity) follow the first author's e-mail
    for a, b in itertools.pairwise(mails):
        start = b - offset
        if not a < start or CONTACT.match(rows[start].text):  # not laid out like the first: at the widest gap
            starts = [j for j in range(a + 1, b + 1) if not CONTACT.match(rows[j].text)]
            if not starts:
                continue
            start = max(starts, key=lambda j: (rows[j].rect[1] - rows[j - 1].rect[3], j))
        trailing = start - a - 1 if trailing is None else trailing
        cuts |= {start, min(start, a + 1 + trailing)}  # lines left between two authors (an entity) on their own
    return cuts


def split_authors(sheet: Sheet, document: list[Sheet]) -> Counter[str]:
    page = sheet.page
    lines = read_lines(page)
    changed = 0
    for box in [b for b in page.boxes if b.label in ('text', 'page_header', 'page_footer', 'table')]:
        rows = _sheet_rows(sheet, box) if len(EMAIL.findall(box.text)) >= 2 else ()
        if not rows or any(len(row.text) > AUTHOR_ROW or len(EMAIL.findall(row.text)) > 1 for row in rows):
            continue  # prose that names e-mails, or authors side by side
        mails = [i for i, row in enumerate(rows) if EMAIL.search(row.text)]
        cuts = _author_cuts(rows, mails)
        if cuts:
            _split(sheet, lines, box, rows, cuts, 'text' if box.label == 'table' else None)
            changed += 1
    if changed:
        write_lines(page, lines)
    return _count('box of several authors (or an author table) split into one box per author', changed)


def split_blocks(sheet: Sheet, document: list[Sheet]) -> Counter[str]:
    page = sheet.page
    lines = read_lines(page)
    changed: Counter[str] = Counter()
    for box in [b for b in page.boxes if b.label in ('page_footer', 'footnote') and not _watermark(b)]:
        rows = _sheet_rows(sheet, box) if box.rect[2] - box.rect[0] > box.rect[3] - box.rect[1] else ()  # not vertical
        gaps = _gaps(rows)
        usual = sorted(gaps)[(len(gaps) - 1) // 2] if gaps else 0.0
        numbers = [int(m.group(1)) if (m := NOTE_NUMBER.match(row.text)) else None for row in rows]
        cuts = []
        for j in range(1, len(rows)):
            paragraph = len(gaps) > 1 and gaps[j - 1] > max(
                PARAGRAPH_GAP * max(_height(rows[j - 1]), _height(rows[j])), PARAGRAPH * usual
            )
            note = box.label == 'footnote' and bool(
                NEW_NOTE.match(rows[j].text) or (numbers[j] is not None and numbers[j] - 1 in numbers[:j])
            )
            if paragraph or note:
                cuts.append(j)
        if cuts:
            _split(sheet, lines, box, rows, cuts)
            changed[f'{box.label} of several paragraphs or notes split into one box each'] += 1
    if changed:
        write_lines(page, lines)
    return changed


def text_marks(sheet: Sheet, document: list[Sheet]) -> Counter[str]:
    page = sheet.page
    if (main := _main(page)) is None:
        return Counter()
    changed = 0
    for box in page.boxes:
        above, below = box.rect[3] <= main[0] + POINT_SLACK, box.rect[1] >= main[1] - POINT_SLACK
        if (
            box.label != 'picture'
            or _attribute(box, 'type') != 'LOGO'
            or not (above or below)
            or not WORDS.match(box.text)
        ):
            continue
        box.label, box.layer = 'page_header' if above else 'page_footer', 'FURNITURE'
        box.element.remove(box.element.find("attribute[@name='type']"))
        changed += 1
    return _count('bank mark with a text layer, above or below the main content, to a page header or footer', changed)


def photos(sheet: Sheet, document: list[Sheet]) -> Counter[str]:
    if sheet.image is None:
        return Counter()
    changed = 0
    for box in sheet.page.boxes:
        if box.label != 'picture' or box.layer != 'FURNITURE' or _attribute(box, 'type') != 'LOGO':
            continue
        if len(_same_place(box, document)) >= MARK_PAGES:
            continue  # a bank's mark, repeated (BNP's, in a gradient)
        pixels = _page_image(sheet.image).crop(tuple(round(value) for value in box.rect)).histogram()
        if sum(count >= PHOTO_SHARE * sum(pixels) for count in pixels) >= PHOTO_LEVELS:
            _set_attribute(box, 'type', 'OTHER')
            changed += 1
    return _count('photo (an author headshot) typed OTHER, not LOGO', changed)


def bar_titles(sheet: Sheet, document: list[Sheet]) -> Counter[str]:
    page = sheet.page
    lines = read_lines(page)
    captioned = {pair[0] for line, boxes in lines if line.get('label') == 'to_caption' and (pair := _link(boxes))}
    charts = [box for box in _body_pictures(page) if _attribute(box, 'type') in FIGURES]
    changed = 0
    for title in [box for box in page.boxes if box.label == 'section_header' and box.layer == 'BODY']:
        under = [  # charts: a heading over a table is a section's (an appendix's data tables)
            box
            for box in charts
            if _across(title, box)
            and -POINT_SLACK <= box.rect[1] - title.rect[3] <= TITLE_GAP * page.height
            and _clear(page, title.rect[3], box.rect[1], *box.rect[::2])
        ]
        if not under or any(box in captioned or _caption_above(page, box) for box in under):
            continue
        title.label = 'caption'
        for box in under:
            _add_link(page, 'to_caption', box, title)
        changed += 1
    return _count('section header titling the chart or table under it (no figure caption) to its caption', changed)


def _bar(sheet: Sheet, box: Box) -> tuple[int, int] | None:
    """The top and bottom of a blue bar standing just left of the box's first line (BofA's captions), or None."""
    if sheet.image is None:
        return None
    image = _colour_image(sheet.image)

    def blue(x: int, y: int) -> bool:
        red, _, blue = image.getpixel((x, y))
        return blue >= BAR_BLUE and blue - red >= BAR_BLUE // 2

    middle = round((box.rect[1] + min(box.rect[3], box.rect[1] + 2 * BAR_REACH)) / 2)
    columns = [x for x in range(max(0, round(box.rect[0]) - BAR_REACH), round(box.rect[0])) if blue(x, middle)]
    if not columns or not 0 <= middle < image.height:
        return None
    top = bottom = middle
    while top > 0 and any(blue(x, top - 1) for x in columns):
        top -= 1
    while bottom < image.height - 1 and any(blue(x, bottom + 1) for x in columns):
        bottom += 1
    return top, bottom


def caption_subtitles(sheet: Sheet, document: list[Sheet]) -> Counter[str]:
    page = sheet.page
    lines = read_lines(page)
    changed = 0
    for box in [b for b in page.boxes if b.label == 'caption' and CAPTION.match(b.text.strip())]:
        if _bar(sheet, box):
            continue  # BofA: the blue bar marks the whole caption, its subtitle included
        rows = _sheet_rows(sheet, box)
        plain = next((j for j in range(1, len(rows)) if all(row.bold <= PLAIN_ROW for row in rows[j:])), None)
        if plain is None or rows[0].bold < BOLD_ROW:
            continue
        _split(sheet, lines, box, rows, [plain])
        changed += 1
    if changed:
        write_lines(page, lines)
    return _count("plain subtitle under a bold 'Exhibit N' title cut out of its caption", changed)


def list_items(sheet: Sheet, document: list[Sheet]) -> Counter[str]:
    page = sheet.page
    lines = read_lines(page)
    changed: Counter[str] = Counter()
    for box in page.boxes:
        if box.label == 'text' and box.layer == 'BODY' and NUMBERED_ITEM.match(box.text):
            box.label = 'list_item'
            changed['numbered paragraph to a list item'] += 1

    def continues(item: Box, lower: Box) -> bool:
        """Whether ``lower`` carries on the list item above it: unmarked, indented under its bullet (more than MOVE,
        at most INDENT), at most CONTINUATION lines below it, with nothing between."""
        gap = lower.rect[1] - item.rect[3]
        if not (
            item.label == 'list_item'
            and lower.label in ('text', 'list_item')
            and lower.layer == 'BODY'
            and not ITEM.match(lower.text)
            and item.rect[0] + MOVE < lower.rect[0] <= item.rect[0] + INDENT * page.width
            and -POINT_SLACK <= gap <= CONTINUATION * (lower.rect[3] - lower.rect[1])
        ):
            return False
        rows = _sheet_rows(sheet, lower)
        return gap <= CONTINUATION * (_height(rows[0]) if rows else lower.rect[3] - lower.rect[1]) and _clear(
            page, item.rect[3] - POINT_SLACK, lower.rect[1] + POINT_SLACK, *lower.rect[::2]
        )

    while pair := next(((a, b) for a in page.boxes for b in page.boxes if a is not b and continues(a, b)), None):
        _merge(page, lines, *pair)
        changed['continuation of a list item merged into it'] += 1
    if changed:
        write_lines(page, lines)
    return changed


def _merge(page: Page, lines: list[Line], upper: Box, lower: Box) -> None:
    """Merge ``lower`` into ``upper``: one box over both, in ``upper``'s place on every line."""
    upper.rect = (
        min(upper.rect[0], lower.rect[0]),
        min(upper.rect[1], lower.rect[1]),
        max(upper.rect[2], lower.rect[2]),
        max(upper.rect[3], lower.rect[3]),
    )
    upper.text = f'{upper.text} {lower.text}'
    page.boxes.remove(lower)
    page.image.remove(lower.element)
    for _, boxes in lines:
        boxes[:] = [upper if box is lower else box for box in boxes]


def _shape(text: str) -> str:
    """A dated heading's shape, its dates' words and numbers blanked ('Week of April 13-17' -> 'week of %m 0-0'), to
    match it with others; '' if it holds no weekday or month."""
    shape = re.sub(rf'\b({WEEKDAYS})\b', '%d', text.lower().strip())
    shape = re.sub(rf'\b({MONTHS})\b\.?', '%m', shape)
    shape = re.sub(r'\d+', '0', shape)
    return shape if '%' in shape else ''


def lead_ins(sheet: Sheet, document: list[Sheet]) -> Counter[str]:
    headed = {_shape(box.text) for other in document for box in other.page.boxes if box.label == 'section_header'}
    changed: Counter[str] = Counter()
    for box in sheet.page.boxes:
        if box.label != 'text' or box.layer != 'BODY' or len(_sheet_rows(sheet, box)) > 1 or ITEM.match(box.text):
            continue
        if len(box.text) <= LEAD_IN and box.text.rstrip().endswith(':'):
            changed["lead-in line ending in ':' to a section header"] += 1
        elif (shape := _shape(box.text)) and shape in headed:
            changed['dated heading shaped like a section header of its document to one'] += 1
        else:
            continue
        box.label = 'section_header'
    return changed


def furniture_order(sheet: Sheet, document: list[Sheet]) -> Counter[str]:
    page = sheet.page
    lines = read_lines(page)
    order = next((boxes for line, boxes in lines if line.get('label') == 'reading_order'), None)
    if not order:
        return Counter()
    main = _main(page)

    def zone(box: Box) -> int:
        """0 for the header, 1 for the body, 2 for the footer."""
        if box.label in ('page_header', 'page_footer'):
            return 0 if box.label == 'page_header' else 2
        if box.label == 'picture' and box.layer == 'FURNITURE' and main:
            return 0 if box.rect[3] <= main[0] + POINT_SLACK else 2 if box.rect[1] >= main[1] - POINT_SLACK else 1
        return 1

    def printed(boxes: list[Box]) -> list[Box]:
        """Down each column, then across, as _xy_order reads a page footer."""
        return [unit.members[0] for unit in _xy_order([Unit([box]) for box in boxes], columns_first=True)]

    zones = [[box for box in order if zone(box) == which] for which in range(3)]
    ordered = [*printed(zones[0]), *zones[1], *printed(zones[2])]
    if ordered == order:
        return Counter()
    order[:] = ordered
    write_lines(page, lines)
    return _count("page's headers read first and footers last, each down its columns and across", 1)


def reading_order_last(sheet: Sheet, document: list[Sheet]) -> Counter[str]:
    image = sheet.page.image
    lines = [child for child in image if child.tag == 'polyline']
    orders = [line for line in lines if line.get('label') == 'reading_order']
    if not orders or lines[-len(orders) :] == orders:
        return Counter()
    for line in orders:
        image.remove(line)
        image.append(line)
    return _count('reading-order line moved after the caption and footnote links', 1)


REVISIONS: dict[str, Revision] = {
    'hidden-boxes': hidden_boxes,
    'watermarks': watermarks,
    'duplicate-boxes': duplicate_boxes,
    'table-pictures': table_pictures,
    'chart-tables': chart_tables,
    'split-authors': split_authors,
    'split-blocks': split_blocks,
    'furniture-zones': furniture_zones,
    'repeated-labels': repeated_labels,
    'empty-headers': empty_headers,
    'margin-marks': margin_marks,
    'notes-to-footnotes': notes_to_footnotes,
    'figure-types': figure_types,
    'non-figure-pictures': non_figure_pictures,
    'split-charts': split_charts,
    'brand-marks': brand_marks,
    'text-marks': text_marks,
    'photos': photos,
    'bar-titles': bar_titles,
    'caption-subtitles': caption_subtitles,
    'chart-titles': chart_titles,
    'tight-pictures': tight_pictures,
    'tight-text': tight_text,
    'page-one': page_one,
    'paragraphs': paragraphs,
    'list-items': list_items,
    'lead-ins': lead_ins,
    'panel-subcaptions': panel_subcaptions,
    'figure-links': figure_links,
    'page-footnotes': page_footnotes,
    'column-links': column_links,
    'margin-logos': margin_logos,
    'reading-order-orphans': reading_order_orphans,
    'furniture-order': furniture_order,
    'link-order': link_order,
    'flat-levels': flat_levels,
    'reading-order-last': reading_order_last,
}
