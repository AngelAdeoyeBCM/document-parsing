"""The gold's text, transcribed from the page image, each box once.

docling-cvat-tools fills each box's text from docling-parse, the backend the runs under test use, so that text is not
the gold. Every box's text is transcribed from the page image instead, in a Claude Code session, and kept in
``<workspace>/gold_text.jsonl`` (tracked in git), which ``load_gold`` applies. ``annotation text`` writes the boxes
not transcribed yet to ``<workspace>/gold_review``: ``todo.jsonl`` and a crop of each box, one folder per document;
docling's text comes along as a draft only. Transcriptions go in ``gold_review/out/<document>.jsonl``, and the next
``annotation text`` adds them to ``gold_text.jsonl`` before listing what is left.

Transcription rules, so that every box follows the same conventions:
- the text the page shows inside the box, lines joined by single spaces, including text drawn as graphics that the
  PDF's text layer lacks (a caption's 'Figure 3' label): no run can extract it with OCR off, which lowers every run
  alike and leaves the comparisons with B0 unchanged; nothing outside the box, nothing invisible (hidden link
  targets, chart labels behind the text), nothing the draft has that the image doesn't
- a word broken by a hyphen at a line end is joined ('infla-' 'tion': 'inflation'); a hyphenated word broken at its
  hyphen keeps it ('near-' 'term': 'near-term'); a hanging hyphen stays ('short- to medium-term')
- superscript ordinals and subscripts join their word ('80th', 'X1'); footnote markers are a separate token
  ('report 1'); ligatures are written out ('fi')
- bullets and symbols as the page shows them (●, ■, •), never a broken character (\\ufffd, \\x98, private-use)
- quote style (straight or curly) and spacing around punctuation as the draft has them: scoring compares words
- the page's own typos are kept ('Tanakan'); a box drawn too small for its text is noted for CVAT, not filled in

Transcriptions are keyed by document, page and box, so the gold can grow: a re-collect keeps them all and only new
boxes come up. A box moved in CVAT gets a new key and comes up again.
"""

from __future__ import annotations

import json
import shutil
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from docling_core.types.doc import BoundingBox, DoclingDocument, TextItem

from .gold import Gold
from .workspace import Workspace

REVIEWED = 'gold_text.jsonl'  # one box per line: doc, page, box, text; a later line wins
REVIEW = 'gold_review'  # the boxes to transcribe: todo.jsonl and a crop of each box
SCALE = 3  # crops at 216 dpi

Key = tuple[str, int, tuple[float, ...]]


def key(hash_id: str, item: TextItem) -> Key:
    """The box as CVAT drew it, in the gold's coordinates."""
    prov = item.prov[0]
    return hash_id, prov.page_no, tuple(round(value, 1) for value in prov.bbox.as_tuple())


def reviewed(workspace: Workspace) -> dict[Key, str]:
    path = workspace.root / REVIEWED
    if not path.is_file():
        return {}
    entries = [json.loads(line) for line in path.read_text(encoding='utf-8').splitlines() if line.strip()]
    return {(entry['doc'], entry['page'], tuple(entry['box'])): entry['text'] for entry in entries}


def apply_reviewed(hash_id: str, document: DoclingDocument, texts: dict[Key, str]) -> tuple[int, int]:
    """Give each transcribed box its text. Returns how many boxes were transcribed, and how many have text."""
    applied = boxes = 0
    for item in _text_items(document):
        boxes += 1
        if (text := texts.get(key(hash_id, item))) is not None:
            item.text = text
            applied += 1
    return applied, boxes


def merge_transcriptions(workspace: Workspace) -> int:
    """Append the transcriptions in ``gold_review/out/*.jsonl`` to ``gold_text.jsonl``. Each line names a box of
    ``todo.jsonl`` by its image and gives ``"ok": true`` (the draft is right) or its ``"text"``. Returns how many."""
    folder = workspace.root / REVIEW
    if not (folder / 'todo.jsonl').is_file():
        return 0
    boxes = {entry['image']: entry for entry in _lines(folder / 'todo.jsonl')}
    merged = []
    for path in sorted((folder / 'out').glob('*.jsonl')):
        for result in _lines(path):
            box = boxes[result['image']]  # a KeyError: an output for another to-do list
            entry = {name: box[name] for name in ('doc', 'page', 'box')}
            if result.get('ok'):
                entry['text'] = box['draft']
            else:
                entry |= {'text': result['text'], 'was': box['draft'], 'why': result.get('why', '')}
            merged.append(json.dumps(entry, ensure_ascii=False))
    with (workspace.root / REVIEWED).open('a', encoding='utf-8') as file:
        file.writelines(f'{line}\n' for line in merged)
    return len(merged)


def _lines(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding='utf-8').splitlines() if line.strip()]


def write_review(workspace: Workspace, gold: dict[str, Gold]) -> tuple[int, int, list[dict]]:
    """Write the boxes not transcribed yet, with a crop of each, to ``<workspace>/gold_review``. Returns how many
    boxes have text, how many are transcribed already, and the boxes to transcribe."""
    import pypdfium2 as pdfium

    texts = reviewed(workspace)
    folder = workspace.root / REVIEW
    shutil.rmtree(folder, ignore_errors=True)
    boxes, todo = 0, []
    for hash_id, document in sorted(gold.items()):
        source = pdfium.PdfDocument(workspace.pdfs / f'{hash_id}.pdf')
        try:
            pages: dict[int, Any] = {}  # rendered pages (PIL images)
            for item in _text_items(document):
                boxes += 1
                k = key(hash_id, item)
                if k in texts:
                    continue
                page_no, size = k[1], document.pages[k[1]].size
                if page_no not in pages:
                    pages[page_no] = source[page_no - 1].render(scale=SCALE).to_pil()
                image = Path(hash_id[:8]) / f'p{page_no:03d}_{len(todo):05d}.png'
                (folder / image.parent).mkdir(parents=True, exist_ok=True)
                _crop(pages[page_no], item.prov[0].bbox.to_top_left_origin(size.height), size.width, folder / image)
                todo.append(
                    {
                        'doc': hash_id,
                        'page': page_no,
                        'box': list(k[2]),
                        'label': item.label.value,
                        'image': image.as_posix(),
                        'draft': item.text,
                    }
                )
        finally:
            source.close()
    folder.mkdir(exist_ok=True)
    (folder / 'todo.jsonl').write_text(
        ''.join(json.dumps(entry, ensure_ascii=False) + '\n' for entry in todo), encoding='utf-8'
    )
    return boxes, len(texts), todo


def _text_items(document: DoclingDocument) -> Iterator[TextItem]:
    """The annotated boxes holding text (picture text, added by ``load_gold``, is left out)."""
    for item, _ in document.iterate_items(with_groups=False):
        if isinstance(item, TextItem) and item.text and item.prov:
            yield item


def _crop(image: Any, box: BoundingBox, gold_width: float, path: Path) -> None:
    """The box (top-left origin, gold units) cut from the rendered page, with a margin."""
    scale = image.width / gold_width
    pad = 4 * SCALE
    image.crop(
        (
            max(0, int(box.l * scale) - pad),
            max(0, int(box.t * scale) - pad),
            min(image.width, int(box.r * scale) + pad),
            min(image.height, int(box.b * scale) + pad),
        )
    ).save(path)
