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
  hyphen keeps it ('near-' 'term': 'near-term'), as does a term broken at a slash ('EV/' 'EBITDA': 'EV/EBITDA'); a
  hanging hyphen stays ('short- to medium-term')
- superscript ordinals and subscripts join their word ('80th', 'X1'); footnote markers are a separate token
  ('report 1'); ligatures are written out ('fi')
- bullets and symbols as the page shows them (●, ■, •), never a broken character (\\ufffd, \\x98, private-use)
- quote style (straight or curly), spacing around punctuation and letter case (a small-caps or all-caps font
  shows capitals) as the draft has them: scoring compares words
- the page's own typos are kept ('Tanakan'); a box drawn too small for its text is noted for CVAT, not filled in

Transcriptions are keyed by document, page and box, so the gold can grow: a re-collect keeps them all and only new
boxes come up. A box moved in CVAT gets a new key and comes up again.
"""

from __future__ import annotations

import json
import shutil
from collections import Counter
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from docling_core.types.doc import BoundingBox, DoclingDocument, TextItem

from .gold import Gold
from .workspace import Workspace

REVIEWED = 'gold_text.jsonl'  # one box per line: doc, page, box, text; a later line wins
REVIEW = 'gold_review'  # the boxes to transcribe: todo.jsonl and a crop of each box
SCALE = 3  # crops at 216 dpi
SAME = 0.9  # a transcribed box overlapping a gold box this much (intersection over union) is that box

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


def matches(texts: dict[Key, str], wanted: list[Key]) -> dict[Key, str]:
    """The transcriptions of the wanted boxes (of one document). Failing its exact key, a box takes the one
    transcription on its page whose box overlaps it by SAME or holds SAME of it: a box nudged or tightened in CVAT
    keeps its text. A transcription two boxes would take (a box split in two) goes to neither, nor does a merged box
    get one: they come up again."""
    found = {k: texts[k] for k in wanted if k in texts}
    near: dict[Key, Key] = {}
    for k in wanted:
        candidates = [
            other
            for other in texts
            if other[:2] == k[:2] and (_iou(other[2], k[2]) >= SAME or _held(k[2], other[2]) >= SAME)
        ]
        if k not in found and len(candidates) == 1:
            near[k] = candidates[0]
    taken = Counter([*near.values(), *(k for k in found)])
    found |= {k: texts[other] for k, other in near.items() if taken[other] == 1}
    return found


def _sides(box: tuple[float, ...]) -> tuple[float, float, float, float]:
    """x0, x1, y0, y1, whichever corner the box's coordinates start at."""
    (x0, x1), (y0, y1) = sorted(box[::2]), sorted(box[1::2])
    return x0, x1, y0, y1


def _shared(a: tuple[float, ...], b: tuple[float, ...]) -> float:
    (ax0, ax1, ay0, ay1), (bx0, bx1, by0, by1) = _sides(a), _sides(b)
    return max(0.0, min(ax1, bx1) - max(ax0, bx0)) * max(0.0, min(ay1, by1) - max(ay0, by0))


def _area(box: tuple[float, ...]) -> float:
    x0, x1, y0, y1 = _sides(box)
    return (x1 - x0) * (y1 - y0)


def _iou(a: tuple[float, ...], b: tuple[float, ...]) -> float:
    union = _area(a) + _area(b) - _shared(a, b)
    return _shared(a, b) / union if union > 0 else 0.0


def _held(box: tuple[float, ...], other: tuple[float, ...]) -> float:
    """The share of ``box`` inside ``other``."""
    return _shared(box, other) / _area(box) if _area(box) > 0 else 0.0


def apply_reviewed(hash_id: str, document: DoclingDocument, texts: dict[Key, str]) -> tuple[int, int]:
    """Give each transcribed box its text. Returns how many boxes were transcribed, and how many have text."""
    texts = {k: text for k, text in texts.items() if k[0] == hash_id}
    items = {key(hash_id, item): item for item in _text_items(document)}
    found = matches(texts, list(items))
    for k, text in found.items():
        items[k].text = text
    return len(found), len(items)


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
        own = {k: text for k, text in texts.items() if k[0] == hash_id}
        done = matches(own, [key(hash_id, item) for item in _text_items(document)])
        try:
            pages: dict[int, Any] = {}  # rendered pages (PIL images)
            for item in _text_items(document):
                boxes += 1
                k = key(hash_id, item)
                if k in done:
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
