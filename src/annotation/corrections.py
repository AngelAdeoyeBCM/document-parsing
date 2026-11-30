"""Rule-based corrections of Docling's pre-annotations, so that less is left to correct by hand in CVAT.

``annotation correct`` reads each ``cvat_tasks/task_XX_preannotate.xml``, takes each box's text from the PDF's text
layer, and writes ``task_XX_corrected.xml`` beside it (upload that one to CVAT instead):

1. page headers and footers, pictures wholly in the top or bottom margin (logos), and author and contact blocks
   (names, e-mails and phone numbers, usually in a side column) go to the FURNITURE layer. Text boxes inside a table
   or chart (cells, labels) are dropped: the gold boxes the table or chart, not its contents;
2. chart and table notes become footnotes: lines starting 'Source(s):', and, directly under a chart or table, lines
   starting 'Note(s):', '*' or '©' or holding 'Source:', with any short unmarked lines between them and the chart
   ('Dashed line indicates ...'). A 'Source:' line Docling boxed with the bottom of a chart is cut out into a footnote
   box of its own, and a row of axis labels it boxed just under a chart is merged into the chart;
3. lines starting 'Figure 3:', 'Exhibit 3.', 'Figure 3 Title', ... become captions. Where a document's numbering
   skips a figure, its caption line is looked for along the top or bottom edge of the charts and tables (Docling often
   boxes it with the chart) and cut out into a caption box of its own;
4. a chart or table overlapping a caption or footnote along its edge is trimmed off it; then each caption is linked
   (``to_caption``) to the chart or table just below it, else just above it, with any subtitle line between them
   made a caption of the chart too, and each footnote (``to_footnote``) to the chart or table it hangs under;
5. each picture gets a type: LOGO in the furniture, CHART in the body, or OTHER for a body picture that does not look
   like a chart (no axis numbers and mostly not white, or tiny), which is listed to check;
6. each page gets a first-level reading-order line through every box (docling-eval skips any document with a page
   that lacks one): page headers, the body, author blocks, then page footers. The body is read column by column,
   but a narrow side column of notes beside the text it annotates, and figures, with their captions and footnotes,
   in the order of their numbers.

What the rules could not fix (a skipped figure number whose caption was not found, two boxes in the same place, a body
picture that may not be a chart) is listed in ``cvat/corrections_todo.txt``.
"""

from __future__ import annotations

import logging
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from functools import cached_property
from pathlib import Path
from typing import Any
from xml.etree import ElementTree
from xml.etree.ElementTree import Element

from .cvat import frames

logger = logging.getLogger(__name__)

KIND = r'(?i:(figure|fig\.|exhibit|chart|table|graph))'
AFTER_NUMBER = r'[A-Za-z]?(?:\s*[:.|\-–—]\s*\S|\s+[A-Z(])'  # 'Figure 3: Title', 'Figure 3 Title'; not 'Figure 3 shows'
CAPTION = re.compile(rf'{KIND}\s*(\d+){AFTER_NUMBER}')
SOURCE = re.compile(r'(?i)\bsources?\s*:')
NOTE = re.compile(r'(?i)(notes?\s*:|\*|©|\(c\)|copyright)')
CONTAINERS = frozenset({'picture', 'table'})
TO_CAPTION = frozenset({'text', 'section_header', 'list_item', 'footnote'})
TO_FOOTNOTE = frozenset({'text', 'caption', 'list_item', 'section_header', 'page_footer', 'footnote'})
TOP_MARGIN, BOTTOM_MARGIN = 0.12, 0.90  # shares of the page height: a picture wholly outside is in the margin
CAPTION_GAP, CAPTION_GAP_BELOW, FOOTNOTE_GAP = 0.08, 0.03, 0.06  # most a link may span, as a share of the height
NOTE_HEIGHT = 0.05  # the tallest unmarked line taken as a chart's note, as a share of the page height
AXIS_GAP = 0.02  # how far under a chart, and how tall, a row of axis labels may be, as a share of the height
SUBTITLES = frozenset({'text', 'section_header', 'list_item'})
CONTACT = re.compile(r'[\w.+-]+@[\w-]+\.\w|(?:\+\d|\(\d)[\d\s()./-]{7,}\d')  # an e-mail address or phone number
SIGNATURE_WIDTH, SIGNATURE_TEXT = 0.45, 150  # an author block's widest box (share of the width), longest text
SIGNATURE_GAP, SIGNATURE_SIDE = 0.06, 0.10  # how far apart its boxes may be: down (share of height), across (width)
SIGNATURE_REACH = 0.15  # how far left of its contact lines it may reach, as a share of the width
CHART_NUMBERS = 3  # the fewest numbers (axis ticks, dates) in its text for a picture to count as a chart
CHART_WHITE, SMALL_PICTURE = 0.4, 0.006  # else: the least white share, and the area share below which it is tiny
CHART_TEXT_INSET = 10.0  # pixels between a chart's edge and the box of its text: room to point at the chart itself
COLUMN_RATIO = 0.6  # side-by-side columns this close in width are read one after the other, else band by band
CUT_SLACK = 2.0  # pixels two boxes may overlap and still be cut apart
AXIS_TOKEN = re.compile(r"[-+(]?[$€£]?[\d.,]+[%)a-z]*|[A-Za-z]{3}[-'’ ]?\d{2,4}|[QH][1-4]|[-–—]")
POINT_SLACK = 5.0  # docling-cvat-tools counts a point within this many pixels of a box as on it

Rect = tuple[float, float, float, float]  # x0, y0, x1, y1 in image pixels, y downwards


@dataclass(eq=False)
class Box:
    element: Element
    text: str

    @property
    def label(self) -> str:
        return self.element.get('label', '')

    @label.setter
    def label(self, value: str) -> None:
        self.element.set('label', value)

    @property
    def rect(self) -> Rect:
        x0, y0, x1, y1 = (float(self.element.get(key, 0)) for key in ('xtl', 'ytl', 'xbr', 'ybr'))
        return x0, y0, x1, y1

    @rect.setter
    def rect(self, value: Rect) -> None:
        for key, number in zip(('xtl', 'ytl', 'xbr', 'ybr'), value, strict=True):
            self.element.set(key, f'{number:.2f}')

    @property
    def layer(self) -> str:
        found = self.element.find("attribute[@name='content_layer']")
        return (found.text or 'BODY') if found is not None else 'BODY'

    @layer.setter
    def layer(self, value: str) -> None:
        found = self.element.find("attribute[@name='content_layer']")
        if found is None:
            found = ElementTree.SubElement(self.element, 'attribute', name='content_layer')
        found.text = value


@dataclass(eq=False)
class Page:
    image: Element
    boxes: list[Box]  # in Docling's order
    signature: set[int] = field(default_factory=set)  # ids of the boxes of an author or contact block
    linked: dict[int, Box] = field(default_factory=dict)  # a caption's or footnote's id -> its chart or table
    chart_text: set[int] = field(default_factory=set)  # ids of the boxes holding a chart's own text

    @property
    def name(self) -> str:
        return self.image.get('name', '')

    @property
    def width(self) -> float:
        return float(self.image.get('width', 1))

    @property
    def height(self) -> float:
        return float(self.image.get('height', 1))


@dataclass(frozen=True)
class TextPage:
    """A PDF page's text layer, read in the coordinates of its CVAT image."""

    text: Any  # pypdfium2's PdfTextPage
    height: float  # of the PDF page, in points
    sx: float  # image pixels per point
    sy: float

    def text_in(self, rect: Rect) -> str:
        x0, y0, x1, y1 = rect
        found = self.text.get_text_bounded(
            x0 / self.sx, self.height - y1 / self.sy, x1 / self.sx, self.height - y0 / self.sy
        )
        return ' '.join(found.split())

    @cached_property
    def chars(self) -> list[tuple[str, Rect]]:
        """Each character with its rectangle, in the text layer's order."""
        found = []
        for index in range(self.text.count_chars()):
            left, bottom, right, top = self.text.get_charbox(index)
            rect = (left * self.sx, (self.height - top) * self.sy, right * self.sx, (self.height - bottom) * self.sy)
            found.append((self.text.get_text_range(index, 1), rect))
        return found

    def chars_in(self, rect: Rect) -> list[tuple[str, Rect]]:
        x0, y0, x1, y1 = rect
        return [
            (c, r) for c, r in self.chars if x0 - 1 <= r[0] and r[2] <= x1 + 1 and y0 - 1 <= r[1] and r[3] <= y1 + 1
        ]


def correct(cvat: Path, per_task: int = 1) -> Counter[str]:
    """Write ``task_XX_corrected.xml`` beside each task's pre-annotations; returns how many of each correction.

    The to-do list says where each item is in CVAT: the task and frame number, for tasks uploaded with
    ``annotation upload --per-task per_task``.
    """
    import pypdfium2 as pdfium

    tasks: list[tuple[Path, ElementTree.ElementTree, list[Page]]] = []
    pdfs: dict[str, Any] = {}
    text_pages: dict[str, TextPage] = {}  # by image name
    for xml in sorted(cvat.glob('cvat_tasks/*_preannotate.xml')):
        tree = ElementTree.parse(xml)
        pages = []
        for image in tree.getroot().iter('image'):
            doc, number = _source(image.get('name', ''))
            pdf = pdfs.setdefault(doc, pdfium.PdfDocument(cvat / 'cvat_bins' / f'{doc}.pdf'))
            page = pdf[number - 1]
            width, height = page.get_size()
            text_page = TextPage(
                page.get_textpage(),
                height,
                float(image.get('width', 0)) / width,
                float(image.get('height', 0)) / height,
            )
            text_pages[image.get('name', '')] = text_page
            boxes = sorted(image.iter('box'), key=lambda box: int(box.get('z_order', 0)))
            pages.append(Page(image, [Box(box, text_page.text_in(Box(box, '').rect)) for box in boxes]))
        tasks.append((xml, tree, pages))

    pages = [page for _, _, task_pages in tasks for page in task_pages]
    counts: Counter[str] = Counter()
    for page in pages:
        counts += relabel(page)
        counts += drop_cell_boxes(page)
        counts += mark_signatures(page)
    todo: list[tuple[str, str]] = []  # (page image name, or 'doc_<hash>' for a whole document; what to do)
    for doc, kind, number in missing_captions(pages):
        word = r'(?i:fig(?:ure|\.))' if kind == 'figure' else f'(?i:{kind})'
        wanted = re.compile(rf'\b{word}\s*{number}{AFTER_NUMBER}')
        document = [page for page in pages if page.name.startswith(f'doc_{doc}_')]
        if any(cut_out(page, wanted, 'caption', text_pages[page.name]) for page in document):
            counts['caption cut out of a chart or table'] += 1
        else:
            counts['skipped figure number not found'] += 1
            todo.append((f'doc_{doc}', f'{kind} {number} not found; check whether it is in the document'))
    for page in pages:
        while cut_out(page, SOURCE, 'footnote', text_pages[page.name]):
            counts['footnote cut out of a chart or table'] += 1
        counts += trim_containers(page)
        counts += absorb_axis_labels(page)
        counts += add_chart_text(page, text_pages[page.name])  # before linking: links must point at the chart itself
        counts += link(page)
        seen: dict[tuple[int, ...], str] = {}
        for box in page.boxes:
            rect = tuple(round(x) for x in box.rect)
            if rect in seen:  # e.g. Docling's table and picture of one chart: no point reaches only one of them
                todo.append((page.name, f'{seen[rect]} and {box.label} share one box; delete the wrong one'))
                counts['duplicate box left to correct by hand'] += 1
            seen[rect] = box.label
    for xml, _, task_pages in tasks:
        for page in task_pages:
            for flag in classify_pictures(page, xml.parent / xml.name.split('_preannotate')[0] / page.name):
                todo.append((page.name, flag))
                counts['body picture marked OTHER, to check'] += 1
            counts += add_reading_order(page)
    for xml, tree, _ in tasks:
        tree.write(
            xml.with_name(xml.name.replace('_preannotate', '_corrected')), encoding='utf-8', xml_declaration=True
        )
    (cvat / 'corrections_todo.txt').write_text(todo_list(todo, frames(cvat, per_task)), encoding='utf-8')
    return counts


def todo_list(todo: list[tuple[str, str]], where: dict[str, tuple[str, str, int]]) -> str:
    """The to-do list, in CVAT order: each item's CVAT task, frame (or a document's frames), folder and page.

    ``where`` is ``annotation.cvat.frames``: page image name -> (CVAT task, folder, frame number).
    """
    tasks = list(dict.fromkeys(task for task, _, _ in where.values()))
    lines = []
    for name, what in todo:
        if name in where:  # a page
            task, folder, frame = where[name]
            doc, page = _source(name)
            text = f'{task}  frame {frame}  ({folder}, doc_{doc[:8]} page {page}): {what}'
            lines.append((tasks.index(task), frame, text))
            continue
        emitted = False
        for task in tasks:  # a document: its frames in each task that holds some of its pages
            found = [(f, folder) for page, (t, folder, f) in where.items() if t == task and page.startswith(f'{name}_')]
            if found:
                first, last = min(found)[0], max(found)[0]
                folders = ', '.join(sorted({folder for _, folder in found}))
                text = f'{task}  frames {first}-{last}  ({folders}, {name[:12]}): {what}'
                lines.append((tasks.index(task), first, text))
                emitted = True
        if not emitted:
            lines.append((len(tasks), 0, f'{name}: {what}'))
    return ''.join(f'{line}\n' for *_, line in sorted(lines, key=lambda line: line[:2]))


def relabel(page: Page) -> Counter[str]:
    """Corrections 1 to 3 that need no neighbours: furniture, 'Source:' footnotes, 'Figure N:' captions."""
    counts: Counter[str] = Counter()
    for box in page.boxes:
        _, y0, _, y1 = box.rect
        if box.label == 'page_header' or (box.label == 'page_footer' and not SOURCE.match(box.text)):
            box.layer = 'FURNITURE'
            counts[f'{box.label} to FURNITURE'] += 1
        elif box.label == 'picture' and (y1 <= TOP_MARGIN * page.height or y0 >= BOTTOM_MARGIN * page.height):
            box.layer = 'FURNITURE'
            counts['margin picture to FURNITURE'] += 1
        elif box.label in TO_CAPTION and CAPTION.match(box.text):
            counts[f'{box.label} to caption'] += 1
            box.label, box.layer = 'caption', 'BODY'
        elif box.label in TO_FOOTNOTE - {'footnote'} and (
            SOURCE.match(box.text) or (box.label == 'caption' and NOTE.match(box.text))
        ):
            counts[f'{box.label} to footnote'] += 1
            box.label, box.layer = 'footnote', 'BODY'
        else:
            box.layer = box.layer  # every box states its layer, as docling-cvat-tools expects
    return counts


def missing_captions(pages: list[Page]) -> list[tuple[str, str, int]]:
    """(document, kind, number) for each number a document's caption numbering skips, e.g. Figure 4 of 1-6."""
    numbers: dict[tuple[str, str], set[int]] = defaultdict(set)
    for page in pages:
        for box in page.boxes:
            if box.label == 'caption' and (match := CAPTION.match(box.text)):
                numbers[(_source(page.name)[0], _kind(match.group(1)))].add(int(match.group(2)))
    return [
        (doc, kind, number)
        for (doc, kind), found in sorted(numbers.items())
        for number in sorted(set(range(1, max(found) + 1)) - found)
    ]


def link(page: Page) -> Counter[str]:
    """Correction 4: link each caption and chart or table footnote to its container, relabelling the notes."""
    counts: Counter[str] = Counter()
    height = page.height
    containers = [box for box in page.boxes if box.label in CONTAINERS and box.layer == 'BODY']
    for caption in [box for box in page.boxes if box.label == 'caption']:
        container = _nearest(page, caption, containers, CAPTION_GAP * height, below=True)
        if container is not None:  # a subtitle between the caption and its chart is a caption of the chart too
            for subtitle in [
                box
                for box in page.boxes
                if box.label in SUBTITLES
                and _overlaps(box, container)
                and caption.rect[3] - POINT_SLACK <= box.rect[1]
                and box.rect[3] <= container.rect[1] + POINT_SLACK
            ]:
                counts[f'{subtitle.label} between a caption and its chart to caption'] += 1
                subtitle.label, subtitle.layer = 'caption', 'BODY'
                _add_link(page, 'to_caption', container, subtitle)
        container = container or _nearest(page, caption, containers, CAPTION_GAP_BELOW * height, below=False)
        if container is not None:
            _add_link(page, 'to_caption', container, caption)
        counts['caption linked' if container else 'caption left unlinked'] += 1
    linked: set[int] = {id(box) for box in page.boxes if box.label == 'caption'}  # captions stay captions
    for container in containers:
        run, bottom = [], container.rect[3]
        under = [box for box in page.boxes if box is not container and _gap(container, box) is not None]
        for box in sorted((box for box in under if _overlaps(container, box)), key=lambda box: box.rect[1]):
            if box.rect[1] - bottom > FOOTNOTE_GAP * height:
                break
            if box.layer == 'FURNITURE' and not _is_note(box):
                continue  # e.g. a publisher's mark beside the source line
            if id(box) in linked or box.label not in TO_FOOTNOTE or CAPTION.match(box.text):
                break
            short = box.rect[3] - box.rect[1] <= NOTE_HEIGHT * height
            if not _is_note(box) and (box.label == 'section_header' or not short):
                break  # a heading or a paragraph: the chart's notes have ended
            run.append(box)
            bottom = max(bottom, box.rect[3])
        notes = [index for index, box in enumerate(run) if _is_note(box)]
        for box in run[: notes[-1] + 1] if notes else []:  # an unmarked line counts only above a marked one
            if box.label != 'footnote':
                counts[f'{box.label} under a chart to footnote'] += 1
                box.label, box.layer = 'footnote', 'BODY'
            _add_link(page, 'to_footnote', container, box)
            counts['footnote linked'] += 1
            linked.add(id(box))
    return counts


def absorb_axis_labels(page: Page) -> Counter[str]:
    """Extend a chart over a row of axis labels Docling boxed just under it ('2012 2013 2014 ...'); drop that box."""
    counts: Counter[str] = Counter()
    height = page.height
    for container in [box for box in page.boxes if box.label in CONTAINERS and box.layer == 'BODY']:
        while rows := [
            box
            for box in page.boxes
            if box.label not in CONTAINERS
            and _overlaps(container, box)
            and _gap(container, box) is not None
            and box.rect[1] - container.rect[3] <= AXIS_GAP * height
            and box.rect[3] - box.rect[1] <= AXIS_GAP * height
            and _is_axis(box.text)
        ]:
            row = min(rows, key=lambda box: box.rect[1])
            x0, y0, x1, y1 = container.rect
            container.rect = (min(x0, row.rect[0]), y0, max(x1, row.rect[2]), max(y1, row.rect[3]))
            page.image.remove(row.element)
            page.boxes.remove(row)
            counts['axis labels under a chart merged into it'] += 1
    return counts


def drop_cell_boxes(page: Page) -> Counter[str]:
    """Drop text boxes inside a table or chart (a table's cells, a chart's labels): the gold does not box them."""
    counts: Counter[str] = Counter()
    containers = [box for box in page.boxes if box.label in CONTAINERS]
    for box in [box for box in page.boxes if box.label in SUBTITLES]:
        if any(_inside(box, container) for container in containers):
            page.image.remove(box.element)
            page.boxes.remove(box)
            counts['text box inside a table or chart dropped'] += 1
    return counts


def mark_signatures(page: Page) -> Counter[str]:
    """Move author and contact blocks to the FURNITURE layer: names, titles, e-mails and phone numbers, usually in a
    narrow side column, with any small logo above them. Names lose their section-header label."""
    width, height = page.width, page.height

    def candidate(box: Box) -> bool:
        narrow = box.rect[2] - box.rect[0] <= SIGNATURE_WIDTH * width
        if box.label == 'picture':
            return narrow and box.rect[3] - box.rect[1] <= SIGNATURE_GAP * height
        return narrow and box.label in SUBTITLES and len(box.text) <= SIGNATURE_TEXT

    block = [box for box in page.boxes if candidate(box) and box.label != 'picture' and CONTACT.search(box.text)]
    if not block:
        return Counter()
    left = min(box.rect[0] for box in block) - SIGNATURE_REACH * width  # the block's column starts no further left
    grown = True
    while grown:  # take in whatever short, narrow box sits next to the block, in its column
        grown = False
        for box in page.boxes:
            near = any(_near(member, box, SIGNATURE_SIDE * width, SIGNATURE_GAP * height) for member in block)
            if near and box not in block and candidate(box) and box.rect[0] >= left:
                block.append(box)
                grown = True
    counts: Counter[str] = Counter()
    for box in block:
        if box.label in ('section_header', 'list_item'):
            box.label = 'text'
        box.layer = 'FURNITURE'
        page.signature.add(id(box))
        counts['author or contact box to FURNITURE'] += 1
    return counts


def add_chart_text(page: Page, text_page: TextPage) -> Counter[str]:
    """Box the text inside each chart with text in the PDF: one ``text`` box just inside the chart's edge, which the
    gold reads all the chart's text lines into, as the chart's text (axis labels, legend, data labels). Docling's
    pre-annotations box none of it, so without this the gold holds no chart text to measure leaks of it against.
    The box stays off the reading-order line; it is nested in the chart, so layout F1 and the body text skip it."""
    counts: Counter[str] = Counter()
    tables = [box for box in page.boxes if box.label == 'table']
    for chart in [box for box in page.boxes if box.label == 'picture' and box.layer == 'BODY']:
        x0, y0, x1, y1 = chart.rect
        if min(x1 - x0, y1 - y0) <= 3 * CHART_TEXT_INSET or any(
            _inside(chart, table) or table.rect == chart.rect for table in tables
        ):
            continue  # too small to box inside, or a chart in a table (or a duplicate of one): left as it is
        inner = (x0 + CHART_TEXT_INSET, y0 + CHART_TEXT_INSET, x1 - CHART_TEXT_INSET, y1 - CHART_TEXT_INSET)
        found = text_page.text_in(inner)
        if not found:
            continue  # a chart that is an image: no text to box
        text = Box(ElementTree.Element('box', {**chart.element.attrib, 'label': 'text'}), found)
        text.rect = inner
        text.layer = 'BODY'
        page.image.insert(list(page.image).index(chart.element) + 1, text.element)
        page.boxes.insert(page.boxes.index(chart) + 1, text)
        page.chart_text.add(id(text))
        counts['text box inside a chart added'] += 1
    return counts


def classify_pictures(page: Page, image_file: Path | None = None) -> list[str]:
    """Set each picture's type: LOGO in the furniture, CHART in the body. A body picture counts as a chart when its
    text has axis numbers, or, as many charts are images without a text layer, when it is not tiny and mostly white
    in ``image_file`` (the page image). Any other body picture (a photo, flag, icon, banner) is marked OTHER and
    returned as a line for the to-do list, to be checked by hand."""
    flags = []
    page_image = None
    for box in [box for box in page.boxes if box.label == 'picture']:
        x0, y0, x1, y1 = box.rect
        tiny = (x1 - x0) * (y1 - y0) < SMALL_PICTURE * page.width * page.height
        if box.layer == 'FURNITURE':
            kind = 'LOGO'
        elif sum(bool(AXIS_TOKEN.fullmatch(token)) for token in box.text.split()) >= CHART_NUMBERS:
            kind = 'CHART'
        else:
            if page_image is None and image_file is not None:
                from PIL import Image

                page_image = Image.open(image_file).convert('L')
            white = _white_share(page_image, box.rect) if page_image is not None else 0.0
            kind = 'CHART' if not tiny and white >= CHART_WHITE else 'OTHER'
            if kind == 'OTHER':
                why = 'small: a logo, icon or photo?' if tiny else 'mostly not white: a photo, map or banner?'
                where = f'({round(x0)},{round(y0)})-({round(x1)},{round(y1)})'
                flags.append(f'body picture at {where} marked OTHER, {why} Set LOGO or CHART if it is one')
        found = box.element.find("attribute[@name='type']")
        if found is None:
            found = ElementTree.SubElement(box.element, 'attribute', name='type')
        found.text = kind
    return flags


def add_reading_order(page: Page) -> Counter[str]:
    """Correction 5: one first-level reading-order line through every box: page headers, the body, author blocks,
    then page footers. The body is read column by column, except that a narrow side column of notes is read
    alongside the text it sits next to; side-by-side figures go in the order of their caption numbers. A box nested
    in another (a logo in a table, say) is read right after it, in Docling's order."""
    if len(page.boxes) < 2:
        return Counter()  # docling-cvat-tools needs no line for a single element
    boxes = [box for box in page.boxes if id(box) not in page.chart_text]  # a chart's text stays off the line
    nested = {id(box): parent for box in boxes for parent in boxes if box is not parent and _inside(box, parent)}
    top = [box for box in boxes if id(box) not in nested]
    units = {id(box): Unit([box]) for box in top if id(box) not in page.linked}  # a chart with its captions and notes
    for box in top:
        if id(box) in page.linked and id(page.linked[id(box)]) in units:
            units[id(page.linked[id(box)])].members.append(box)
        elif id(box) in page.linked:
            units[id(box)] = Unit([box])
    signature = [unit for unit in units.values() if id(unit.members[0]) in page.signature]
    furniture = [unit for unit in units.values() if unit.layer == 'FURNITURE' and unit not in signature]
    header = [unit for unit in furniture if unit.rect[1] + unit.rect[3] < page.height]  # its middle in the top half
    footer = [unit for unit in furniture if unit not in header]
    body = [unit for unit in units.values() if unit.layer != 'FURNITURE']
    order = []
    for unit in [*_xy_order(header), *_xy_order(body), *_xy_order(signature), *_xy_order(footer)]:
        for box in sorted(unit.members, key=lambda box: box.rect[1]):  # captions, chart, notes: top to bottom
            order += [box, *(child for child in boxes if nested.get(id(child)) is box)]
    order += [box for box in boxes if box not in order]  # a box nested in a nested box
    points = _points([_point_on(page, box) for box in order])
    ElementTree.SubElement(
        page.image, 'polyline', label='reading_order', source='auto', occluded='0', points=points, z_order='0'
    )
    return Counter({'reading-order line': 1})


@dataclass(eq=False)
class Unit:
    """Boxes read together: one box, or a chart or table with its captions and footnotes."""

    members: list[Box]

    @property
    def rect(self) -> Rect:
        rects = [box.rect for box in self.members]
        return min(r[0] for r in rects), min(r[1] for r in rects), max(r[2] for r in rects), max(r[3] for r in rects)

    @property
    def layer(self) -> str:
        return self.members[0].layer


def _xy_order(units: list[Unit]) -> list[Unit]:
    """Reading order by recursive cuts along the white space between units.

    Figures alone (each with a numbered caption) are read in the order of their numbers, row by row in a grid.
    Columns of similar width are read one after the other; otherwise the region is cut into horizontal bands first,
    so a narrow side column of notes is read band by band beside the main text.
    """
    if len(units) <= 1:
        return units
    numbers = [_figure_number(unit.members) for unit in units]
    if None not in numbers:
        return [unit for _, unit in sorted(zip(numbers, units, strict=True), key=lambda pair: pair[0])]
    columns = _split(units, vertical=True)
    if _alike(columns):
        return [unit for column in _by_caption(columns) for unit in _xy_order(column)]
    bands: list[list[Unit]] = []
    for band in _split(units, vertical=False):  # join bands whose columns line up: one run of columns
        if bands and _alike(_split(bands[-1] + band, vertical=True), len(_split(band, vertical=True))):
            bands[-1] += band
        else:
            bands.append(band)
    if len(bands) > 1:
        return [unit for band in bands for unit in _xy_order(band)]
    if len(columns) > 1:
        return [unit for column in _by_caption(columns) for unit in _xy_order(column)]
    return sorted(units, key=lambda unit: (unit.rect[1], unit.rect[0]))


def _alike(columns: list[list[Unit]], count: int | None = None) -> bool:
    """Whether these are two or more columns (``count`` of them, if given) of similar width."""
    widths = [max(u.rect[2] for u in column) - min(u.rect[0] for u in column) for column in columns]
    return len(columns) > 1 and len(columns) == (count or len(columns)) and min(widths) >= COLUMN_RATIO * max(widths)


def _split(units: list[Unit], vertical: bool) -> list[list[Unit]]:
    """The units in groups separated by white space: columns left to right, or bands top to bottom."""
    start, end = (0, 2) if vertical else (1, 3)
    groups: list[list[Unit]] = []
    reach = float('-inf')
    for unit in sorted(units, key=lambda unit: unit.rect[start]):
        if unit.rect[start] >= reach - CUT_SLACK:
            groups.append([])
        groups[-1].append(unit)
        reach = max(reach, unit.rect[end])
    return groups


def _by_caption(columns: list[list[Unit]]) -> list[list[Unit]]:
    """Columns in the order of their figure numbers when each holds a numbered caption; else left to right."""
    numbers = [_figure_number([box for unit in column for box in unit.members]) for column in columns]
    if None in numbers:
        return columns
    return [column for _, column in sorted(zip(numbers, columns, strict=True), key=lambda pair: pair[0])]


def _figure_number(boxes: list[Box]) -> int | None:
    """The lowest figure number among the boxes' captions; None if they have no numbered caption."""
    found = [int(m.group(2)) for box in boxes if box.label == 'caption' and (m := CAPTION.match(box.text))]
    return min(found) if found else None


def cut_out(page: Page, wanted: re.Pattern[str], label: str, text_page: TextPage) -> bool:
    """Box text a chart or table swallowed, starting at ``wanted``, as ``label``; trim the chart or table off it.

    A caption takes the rest of its line; a footnote everything from its start down. Only text along the top or
    bottom edge is cut out: text mid-box (two charts in one box, say) is left to correct by hand.
    """
    for container in [box for box in page.boxes if box.label in CONTAINERS and box.layer == 'BODY']:
        if not wanted.search(container.text):
            continue
        chars = text_page.chars_in(container.rect)
        match = wanted.search(''.join(char for char, _ in chars))
        if match is None:
            continue
        first = chars[match.start()][1]
        if label == 'caption':
            middle = (first[1] + first[3]) / 2
            rects = [rect for char, rect in chars[match.start() :] if char.strip() and rect[1] <= middle <= rect[3]]
        else:
            rects = [rect for char, rect in chars[match.start() :] if char.strip() and rect[3] > first[1]]
        cut = min(r[0] for r in rects), min(r[1] for r in rects), max(r[2] for r in rects), max(r[3] for r in rects)
        x0, y0, x1, y1 = container.rect
        if label == 'caption' and cut[1] - y0 <= 0.25 * (y1 - y0):
            container.rect, after = (x0, cut[3] + 2, x1, y1), False
        elif cut[1] - y0 >= 0.75 * (y1 - y0):  # a footnote only from the bottom: from the top it would take the chart
            container.rect, after = (x0, y0, x1, cut[1] - 2), True
        else:
            continue
        box = Box(ElementTree.Element('box', {**container.element.attrib, 'label': label}), match.group())
        box.rect, box.layer = cut, 'BODY'
        page.image.insert(list(page.image).index(container.element) + after, box.element)
        page.boxes.insert(page.boxes.index(container) + after, box)  # read next to its chart
        return True
    return False


def trim_containers(page: Page) -> Counter[str]:
    """Trim a chart or table off a caption or footnote box it overlaps along its top or bottom edge, to link them."""
    counts: Counter[str] = Counter()
    for box in [box for box in page.boxes if box.label in ('caption', 'footnote')]:
        bx0, by0, bx1, by1 = box.rect
        middle = (by0 + by1) / 2
        for container in [c for c in page.boxes if c.label in CONTAINERS and c.layer == 'BODY']:
            x0, y0, x1, y1 = container.rect
            if not (
                x0 - POINT_SLACK <= bx0
                and bx1 <= x1 + POINT_SLACK
                and by0 < y1 - POINT_SLACK
                and by1 > y0 + POINT_SLACK
            ):
                continue  # not within its width, or overlapping it by no more than linking allows
            if middle - y0 <= 0.25 * (y1 - y0) and by1 + 2 < y1:
                container.rect = (x0, by1 + 2, x1, y1)
            elif y1 - middle <= 0.25 * (y1 - y0) and by0 - 2 > y0:
                container.rect = (x0, y0, x1, by0 - 2)
            else:
                continue
            counts[f'chart or table trimmed off its {box.label}'] += 1
    return counts


def _nearest(page: Page, box: Box, containers: list[Box], limit: float, below: bool) -> Box | None:
    """The closest container starting at most ``limit`` below ``box`` (or ending above it), with none between."""
    found = []
    for container in containers:
        upper, lower = (box, container) if below else (container, box)
        gap = _gap(upper, lower)
        if gap is not None and gap <= limit and _overlaps(box, container) and _clear(page, upper, lower):
            found.append((gap, container))
    return min(found, key=lambda pair: pair[0])[1] if found else None


def _add_link(page: Page, label: str, container: Box, target: Box) -> None:
    page.linked[id(target)] = container
    points = _points([_point_on(page, container), _point_on(page, target)])
    ElementTree.SubElement(page.image, 'polyline', label=label, source='auto', occluded='0', points=points, z_order='0')


def _point_on(page: Page, box: Box) -> tuple[float, float]:
    """A point inside ``box`` that docling-cvat-tools maps to it: no smaller box reaches it."""
    x0, y0, x1, y1 = box.rect
    steps = [(3, 3)] + [(i, j) for i in range(1, 6) for j in range(1, 6)]  # the centre, then a 5 x 5 grid
    grid = [(x0 + (x1 - x0) * i / 6, y0 + (y1 - y0) * j / 6) for i, j in steps]
    middle = ((x0 + x1) / 2, (y0 + y1) / 2)
    edges = [(x0 + 2, middle[1]), (middle[0], y0 + 2), (x1 - 2, middle[1]), (middle[0], y1 - 2)]  # round a chart's text
    for point in grid + edges:
        if min((other for other in page.boxes if _reaches(other, point)), key=_area) is box:
            return point
    return grid[0]


def _reaches(box: Box, point: tuple[float, float]) -> bool:
    x0, y0, x1, y1 = box.rect
    return x0 - POINT_SLACK <= point[0] <= x1 + POINT_SLACK and y0 - POINT_SLACK <= point[1] <= y1 + POINT_SLACK


def _area(box: Box) -> float:
    x0, y0, x1, y1 = box.rect
    return (x1 - x0) * (y1 - y0)


def _overlaps(a: Box, b: Box) -> bool:
    """Whether the two boxes share at least half the width of the narrower one."""
    shared = min(a.rect[2], b.rect[2]) - max(a.rect[0], b.rect[0])
    return shared >= 0.5 * min(a.rect[2] - a.rect[0], b.rect[2] - b.rect[0])


def _gap(upper: Box, lower: Box) -> float | None:
    """How far ``lower`` starts below the end of ``upper``; None unless it is below (a few pixels' overlap allowed)."""
    gap = lower.rect[1] - upper.rect[3]
    return max(gap, 0.0) if gap >= -POINT_SLACK else None


def _clear(page: Page, upper: Box, lower: Box) -> bool:
    """Whether no other chart or table stands between the two boxes."""
    return not any(
        box is not upper
        and box is not lower
        and box.label in CONTAINERS
        and _overlaps(box, upper)
        and upper.rect[3] - POINT_SLACK <= box.rect[1]
        and box.rect[3] <= lower.rect[1] + POINT_SLACK
        for box in page.boxes
    )


def _white_share(image: Any, rect: Rect) -> float:
    """The share of near-white pixels of ``rect`` in the greyscale page image."""
    histogram = image.crop(tuple(round(x) for x in rect)).histogram()
    return sum(histogram[235:]) / max(1, sum(histogram))


def _inside(box: Box, container: Box) -> bool:
    """Whether ``box`` lies within ``container`` (a few pixels' slack) and is the smaller of the two."""
    x0, y0, x1, y1 = container.rect
    bx0, by0, bx1, by1 = box.rect
    within = x0 - POINT_SLACK <= bx0 and bx1 <= x1 + POINT_SLACK and y0 - POINT_SLACK <= by0 and by1 <= y1 + POINT_SLACK
    return within and _area(box) < _area(container)


def _near(member: Box, box: Box, side: float, gap: float) -> bool:
    """Whether ``box`` is at most ``side`` beside ``member`` and at most ``gap`` above or below it."""
    across = max(box.rect[0] - member.rect[2], member.rect[0] - box.rect[2])
    down = max(box.rect[1] - member.rect[3], member.rect[1] - box.rect[3])
    return across <= side and down <= gap


def _is_note(box: Box) -> bool:
    """A footnote, or a line marked as a note: 'Source:', 'Note:', '*', '©'."""
    return box.label == 'footnote' or bool(NOTE.match(box.text) or SOURCE.search(box.text))


def _is_axis(text: str) -> bool:
    """Whether the text is a row of axis labels: at least three, nearly all numbers, dates or quarters."""
    tokens = text.split()
    return len(tokens) >= 3 and sum(bool(AXIS_TOKEN.fullmatch(token)) for token in tokens) >= 0.8 * len(tokens)


def _source(image_name: str) -> tuple[str, int]:
    """(truncated PDF hash, page number) from CVAT's ``doc_<hash>_page_<n>.png``."""
    match = re.match(r'doc_([0-9a-f]+)_page_(\d+)\.', image_name)
    if match is None:
        raise ValueError(f'unexpected CVAT image name {image_name!r}')
    return match.group(1), int(match.group(2))


def _kind(word: str) -> str:
    word = word.lower().rstrip('.')
    return 'figure' if word == 'fig' else word


def _points(points: list[tuple[float, float]]) -> str:
    return ';'.join(f'{x:.2f},{y:.2f}' for x, y in points)
