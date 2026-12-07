"""Read the CVAT ground truth back as DoclingDocuments, keyed by the source PDF's content hash.

Annotated PDFs are tail-truncated copies (``inventory.truncate_pdf``) named ``<hash_id>.pdf``: their pages are the
source's leading pages, so the ground truth's page numbers are already the source's.

A picture is annotated as a box only, so the gold would hold no text for it. Its text (a chart's axis labels, legend,
data labels) is read from the PDF inside the picture's box as the gold is loaded, so the measures of picture text
leaking into the body have gold to compare against. Being nested in the picture, it stays out of layout F1 and of the
body text.

Some PDFs set a link's target title as invisible text (at 0.1 point) right after the link, e.g. a chart's title after
the 'Figure 7' that refers to it. docling-cvat-tools reads it into the item's text, interleaved with the words that
follow ('Figure 7Risk Prema Shp to by cl groups the ...'), so it is taken out again as the gold is loaded
(``drop_hidden_text``), and ``collect`` takes it out of the visualizations (``fix_visualizations``).
"""

from __future__ import annotations

import difflib
import html
import json
import logging
import re
from collections.abc import Iterator
from pathlib import Path

from docling_core.types.doc import (
    BoundingBox,
    DocItem,
    DocItemLabel,
    DoclingDocument,
    PictureItem,
    ProvenanceItem,
    TableItem,
)

from .workspace import Workspace

logger = logging.getLogger(__name__)

Gold = DoclingDocument  # the ground truth of one document, holding its annotated pages
HIDDEN = 1.0  # points: text set smaller than this is invisible
PLAIN = str.maketrans('‘’“”‐‑', '\'\'""--')  # as docling writes the PDF's characters


def load_gold(workspace: Workspace) -> dict[str, Gold]:
    """Every annotated document in the workspace by the source PDF's hash_id, numbered like the source.

    docling-eval names a record by file stem (the hash_id) or by the truncated file's content hash depending on the
    stage, so both are matched.
    """
    from .gold_text import apply_reviewed, reviewed

    gold: dict[str, Gold] = {}
    texts = reviewed(workspace)
    transcribed = boxes = 0
    for hash_id, document in _records(workspace):
        gold[hash_id] = document
        pdf = workspace.pdfs / f'{hash_id}.pdf'
        if pdf.is_file():
            drop_hidden_text(document, pdf)
            done, total = apply_reviewed(hash_id, document, texts)  # transcribed from the page (gold_text.py)
            transcribed, boxes = transcribed + done, boxes + total
            add_picture_text(document, pdf)
        else:
            logger.warning("%s: no %s to read its pictures' text from", hash_id, pdf)
    if transcribed < boxes:
        logger.warning(
            '%d of %d gold boxes keep docling-parse text, not transcribed yet: run `annotation text`',
            boxes - transcribed, boxes,
        )  # fmt: skip
    return gold


def fix_visualizations(workspace: Workspace) -> int:
    """Take the hidden text out of the gold visualizations' items, as ``load_gold`` does. Returns how many items.

    Each record's PDF is the one CVAT shows (``cvat/cvat_overview.json``), so the dataset's own folder isn't needed.
    """
    fixed = 0
    folder = workspace.gold / 'gt_dataset' / 'visualizations'
    if not any(folder.glob('*_layout.html')):
        return fixed
    import pyarrow.parquet as pq

    overview = json.loads((workspace.cvat / 'cvat_overview.json').read_text(encoding='utf-8'))
    pdfs = {entry['doc_name']: workspace.cvat / entry['bin_file'] for entry in overview['doc_annotations']}
    for path in sorted(workspace.gold.rglob('*.parquet')):
        table = pq.read_table(path, columns=['document_id', 'GroundTruthDocument'])
        for name, document in zip(
            table['document_id'].to_pylist(), table['GroundTruthDocument'].to_pylist(), strict=True
        ):
            pdf, page = pdfs.get(name), folder / f'{name}_layout.html'
            if pdf is None or not pdf.is_file() or not page.is_file():
                continue
            content = page.read_text(encoding='utf-8')
            for old, new in drop_hidden_text(DoclingDocument.model_validate(json.loads(document)), pdf):
                if (target := f'>{html.escape(old, quote=False)}<') in content:
                    content = content.replace(target, f'>{html.escape(new, quote=False)}<')
                    fixed += 1
            page.write_text(content, encoding='utf-8')
    return fixed


def _records(workspace: Workspace) -> Iterator[tuple[str, Gold]]:
    """Each gold document as docling-eval wrote it, with the source PDF's hash_id."""
    paths = sorted(workspace.gold.rglob('*.parquet'))
    if not paths:
        return  # not collected yet: runs are scored on the gold-free metrics only
    import pyarrow.parquet as pq  # optional dependency: only reading gold needs it

    documents = workspace.documents()
    by_truncated_hash = {document['truncated_hash']: hash_id for hash_id, document in documents.items()}
    seen = set()
    for path in paths:
        names = pq.read_schema(path).names
        wanted = [name for name in ('document_id', 'GroundTruthDocument', 'document_filehash') if name in names]
        table = pq.read_table(path, columns=wanted)  # leaves the page images and PDF bytes unread
        filehashes = table['document_filehash'].to_pylist() if 'document_filehash' in wanted else [None] * len(table)
        for record_id, document, filehash in zip(
            table['document_id'].to_pylist(), table['GroundTruthDocument'].to_pylist(), filehashes, strict=True
        ):
            hash_id = record_id if record_id in documents else None
            hash_id = hash_id or by_truncated_hash.get(record_id) or by_truncated_hash.get(filehash)
            if hash_id is None:
                logger.warning('gold record %r matches no document in %s', record_id, workspace.documents_file)
                continue
            if hash_id in seen:
                raise ValueError(f'{workspace.gold}: document {hash_id!r} appears twice')
            seen.add(hash_id)
            pages = documents[hash_id]['pages']
            if pages != list(range(1, len(pages) + 1)):
                raise ValueError(f'{hash_id}: annotated pages {pages} are not the leading pages; build a new dataset')
            yield hash_id, DoclingDocument.model_validate(json.loads(document))


def drop_hidden_text(document: DoclingDocument, pdf: Path) -> list[tuple[str, str]]:
    """Take the PDF's invisible text inside each item's box (characters under HIDDEN points) out of the item's text.
    Returns each changed text, before and after."""
    import pypdfium2 as pdfium

    changed = []
    source = pdfium.PdfDocument(pdf)
    try:
        chars: dict[int, list[tuple[str, BoundingBox, float]]] = {}
        for item, _ in document.iterate_items(with_groups=False):
            text = getattr(item, 'text', None)
            if not text or not item.prov or item.prov[0].page_no not in document.pages:
                continue
            page_no = item.prov[0].page_no
            if page_no not in chars:
                chars[page_no] = _page_chars(source[page_no - 1], document.pages[page_no].size.width)
            box = item.prov[0].bbox.to_bottom_left_origin(document.pages[page_no].size.height)
            inside = [(char, size) for char, rect, size in chars[page_no] if _within(rect, box)]
            hidden = {char for char, size in inside if size < HIDDEN} - {' '}
            if hidden and (fixed := _without(text, ''.join(c for c, size in inside if size >= HIDDEN), hidden)) != text:
                changed.append((text, fixed))
                item.text = fixed
    finally:
        source.close()
    return changed


def _without(text: str, visible: str, hidden: set[str]) -> str:
    """``text`` less its stretches that the ``visible`` text lacks and that are made of ``hidden`` characters only.
    The PDF's curly quotes and hyphens count as the plain ones that the item's text has in their place."""
    hidden = hidden | {char.translate(PLAIN) for char in hidden}
    kept = []
    for op, start, end, _, _ in difflib.SequenceMatcher(None, text, visible, autojunk=False).get_opcodes():
        chunk = text[start:end]
        kept.append('\0' if op != 'equal' and len(chunk.strip()) >= 2 and set(chunk) - {' '} <= hidden else chunk)
    joined = re.sub(r'(\w)[\s\0]*\0[\s\0]*(\w)', r'\1 \2', ''.join(kept))  # 'Figure 2\0shows': 'Figure 2 shows'
    return re.sub(
        r'\s*\0[\s\0]*', '', joined
    )  # 'Figure 4 \0, shows', '(Figure 2\0).': 'Figure 4, shows', '(Figure 2).'


def add_picture_text(document: DoclingDocument, pdf: Path) -> int:
    """Give each picture without text of its own a text item: the PDF's text inside the picture's box that no other
    item's box holds (a caption left inside it, say). Pictures in a table are left out: the table holds their text.
    Returns how many pictures got text."""
    import pypdfium2 as pdfium

    added = 0
    source = pdfium.PdfDocument(pdf)
    try:
        chars: dict[int, list[tuple[str, BoundingBox]]] = {}  # each page's characters, in the gold's coordinates
        for picture in list(document.pictures):
            own_text = any(child.resolve(document).label == DocItemLabel.TEXT for child in picture.children)
            if not picture.prov or own_text or _in_table(document, picture):
                continue
            prov = picture.prov[0]
            page_no = prov.page_no
            if page_no not in document.pages:
                continue
            if page_no not in chars:
                chars[page_no] = _page_chars(source[page_no - 1], document.pages[page_no].size.width)
            box = prov.bbox.to_bottom_left_origin(document.pages[page_no].size.height)
            others = [
                other.to_bottom_left_origin(document.pages[page_no].size.height)
                for item, _ in document.iterate_items(page_no=page_no, traverse_pictures=True, with_groups=False)
                if isinstance(item, DocItem) and item is not picture and not isinstance(item, (PictureItem, TableItem))
                for other in (p.bbox for p in item.prov if p.page_no == page_no)
            ]
            text = ''.join(
                char
                for char, rect, size in chars[page_no]
                if size >= HIDDEN and _within(rect, box) and not any(_within(rect, other) for other in others)
            )
            text = ' '.join(text.split())
            if text:
                document.add_text(
                    label=DocItemLabel.TEXT,
                    text=text,
                    prov=ProvenanceItem(page_no=page_no, bbox=prov.bbox, charspan=(0, len(text))),
                    parent=picture,
                    content_layer=picture.content_layer,
                )
                added += 1
    finally:
        source.close()
    return added


def _page_chars(page: object, gold_width: float) -> list[tuple[str, BoundingBox, float]]:
    """The page's characters with their boxes, scaled to the gold page (bottom-left origin), and font sizes."""
    import pypdfium2.raw as pdfium_c

    text = page.get_textpage()  # type: ignore[attr-defined]
    scale = gold_width / page.get_size()[0]  # type: ignore[attr-defined]
    found = []
    for index in range(text.count_chars()):
        left, bottom, right, top = text.get_charbox(index)
        found.append(
            (
                text.get_text_range(index, 1),
                BoundingBox(l=left * scale, b=bottom * scale, r=right * scale, t=top * scale),
                pdfium_c.FPDFText_GetFontSize(text.raw, index),
            )
        )
    return found


def _within(char: BoundingBox, box: BoundingBox) -> bool:
    """Whether the character's middle lies in the box (both bottom-left origin)."""
    x, y = (char.l + char.r) / 2, (char.b + char.t) / 2
    return box.l <= x <= box.r and min(box.b, box.t) <= y <= max(box.b, box.t)


def _in_table(document: DoclingDocument, picture: PictureItem) -> bool:
    node = picture.parent.resolve(document) if picture.parent else None
    while node is not None:
        if isinstance(node, TableItem):
            return True
        node = node.parent.resolve(document) if getattr(node, 'parent', None) else None
    return False
