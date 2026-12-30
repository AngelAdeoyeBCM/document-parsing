"""Fine-tune a Docling layout model (Heron, an RT-DETRv2 detector) on the CVAT gold.

Each gold page is a sample: the page rendered from ``<workspace>/pdfs/<hash_id>.pdf`` at scale 1.0, the image Docling
gives the layout model, with the gold's boxes as COCO targets. Only top-level boxes are targets: the text the gold
nests in a picture (read from the PDF so picture-text leaks can be scored) is left out, so the model never learns to
fire inside charts. Labels map to the model's head the way Docling reads it back (``DocItemLabel[name.upper()]``), so
the head is kept as it is and a fine-tuned folder drops into Docling unchanged.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import numpy as np
from docling_core.types.doc import ContentLayer, DocItem, DocItemLabel, DoclingDocument

from annotation.workspace import Workspace

from ..checkpoints import resolve
from . import Built

logger = logging.getLogger(__name__)

LAYERS = {ContentLayer.BODY, ContentLayer.FURNITURE}  # page headers and footers are furniture
Box = tuple[DocItemLabel, float, float, float, float]  # label, then left, top, right, bottom in points (top-left)


@dataclass(frozen=True)
class Page:
    pdf: Path
    page_no: int
    width: float  # points
    height: float
    boxes: tuple[Box, ...]


def page_boxes(document: DoclingDocument) -> dict[int, tuple[float, float, list[Box]]]:
    """page_no -> (width, height, boxes) for every page of the document, boxes or not."""
    pages = {no: (page.size.width, page.size.height, []) for no, page in document.pages.items()}
    for item, _ in document.iterate_items(included_content_layers=LAYERS):  # not into pictures
        if not isinstance(item, DocItem):
            continue
        for prov in item.prov:
            if prov.page_no in pages:
                _, height, boxes = pages[prov.page_no]
                box = prov.bbox.to_top_left_origin(height)
                boxes.append((item.label, box.l, box.t, box.r, box.b))
    return pages


class Layout:
    report = ('map_50', 'map_picture', 'map_caption', 'map_footnote', 'map_table')

    def __init__(self, data: Path, freeze_backbone: bool = False) -> None:
        self.workspace = Workspace(data)
        self.freeze_backbone = freeze_backbone

    @cached_property
    def pages(self) -> dict[str, list[Page]]:
        """hash_id -> its gold pages."""
        from annotation.gold import load_gold

        pages = {}
        for hash_id, document in load_gold(self.workspace).items():
            pdf = self.workspace.pdfs / f'{hash_id}.pdf'
            pages[hash_id] = [Page(pdf, no, w, h, tuple(b)) for no, (w, h, b) in sorted(page_boxes(document).items())]
        return pages

    def documents(self) -> dict[str, dict[str, Any]]:
        documents = self.workspace.documents()
        return {hash_id: documents[hash_id] for hash_id in self.pages if hash_id in documents}

    def summary(self) -> dict[str, int]:
        return {'gold_docs': len(self.pages), 'gold_pages': sum(map(len, self.pages.values()))}

    def build(self, model: str, train_ids: Iterable[str], eval_ids: Iterable[str]) -> Built:
        from transformers import AutoImageProcessor, AutoModelForObjectDetection

        source = resolve(model)
        processor = AutoImageProcessor.from_pretrained(source)
        net = AutoModelForObjectDetection.from_pretrained(source)
        if self.freeze_backbone:
            for parameter in net.model.backbone.parameters():
                parameter.requires_grad = False
        label_ids = {DocItemLabel[name.upper()]: int(i) for i, name in net.config.id2label.items()}
        train, evaluation = (
            Pages([p for h in ids for p in self.pages[h]], processor, label_ids) for ids in (train_ids, eval_ids)
        )
        logger.info('%d train and %d eval pages', len(train), len(evaluation))
        return Built(
            model=net,
            processor=processor,
            train=train,
            eval=evaluation,
            collator=collate,
            compute_metrics=Metrics(processor, net.config.id2label, evaluation),
            args={'remove_unused_columns': False, 'eval_do_concat_batches': False, 'label_names': ['labels']},
        )


class Pages:
    """A torch Dataset of gold pages, rendered when read: a few hundred pages, so nothing is cached."""

    def __init__(self, pages: list[Page], processor: Any, label_ids: dict[DocItemLabel, int]) -> None:
        self.pages, self.processor, self.label_ids = pages, processor, label_ids
        unknown = {box[0] for page in pages for box in page.boxes} - set(label_ids)
        if unknown:
            logger.warning('the model has no class for %s: those gold boxes are left out', sorted(unknown))

    def __len__(self) -> int:
        return len(self.pages)

    def boxes(self, index: int) -> list[tuple[int, float, float, float, float]]:
        """The page's gold boxes the model has a class for: class id, then left, top, right, bottom in points."""
        return [(self.label_ids[label], *box) for label, *box in self.pages[index].boxes if label in self.label_ids]

    def __getitem__(self, index: int) -> dict[str, Any]:
        page = self.pages[index]
        image = render(page.pdf, page.page_no)
        sx, sy = image.width / page.width, image.height / page.height
        annotations = [
            {
                'bbox': [l * sx, t * sy, (r - l) * sx, (b - t) * sy],
                'category_id': category,
                'area': (r - l) * sx * (b - t) * sy,
                'iscrowd': 0,
            }
            for category, l, t, r, b in self.boxes(index)
        ]
        encoded = self.processor(
            images=image, annotations={'image_id': index, 'annotations': annotations}, return_tensors='pt'
        )
        return {'pixel_values': encoded['pixel_values'][0], 'labels': encoded['labels'][0]}


def render(pdf: Path, page_no: int, scale: float = 1.0):
    import pypdfium2

    document = pypdfium2.PdfDocument(pdf)
    try:
        return document[page_no - 1].render(scale=scale).to_pil().convert('RGB')
    finally:
        document.close()


def collate(batch: list[dict[str, Any]]) -> dict[str, Any]:
    import torch

    return {'pixel_values': torch.stack([b['pixel_values'] for b in batch]), 'labels': [b['labels'] for b in batch]}


class Metrics:
    """COCO mAP over the eval pages (torchmetrics), overall and per class as ``map_<label>``.

    The gold comes from the eval pages themselves, which the Trainer reads in order, not from the labels it hands
    back: on an uneven last batch Accelerate trims every tensor inside the label dicts, boxes and sizes included.
    Boxes are compared in PDF points.
    """

    def __init__(self, processor: Any, id2label: dict[int, str], pages: Pages) -> None:
        self.processor, self.pages = processor, pages
        self.id2label = {int(i): name for i, name in id2label.items()}

    def __call__(self, evaluation: Any) -> dict[str, float]:
        import torch
        from torchmetrics.detection import MeanAveragePrecision

        logits, boxes = (np.concatenate(arrays) for arrays in zip(*map(self._logits_and_boxes, evaluation.predictions)))
        if len(logits) != len(self.pages):
            raise ValueError(f'{len(logits)} predictions for {len(self.pages)} eval pages')
        found = self.processor.post_process_object_detection(
            SimpleNamespace(logits=torch.tensor(logits), pred_boxes=torch.tensor(boxes)),
            threshold=0.0,
            target_sizes=torch.tensor([[page.height, page.width] for page in self.pages.pages]),
        )
        gold = []
        for index in range(len(self.pages)):
            rows = torch.tensor(self.pages.boxes(index), dtype=torch.float32).reshape(-1, 5)
            gold.append({'boxes': rows[:, 1:], 'labels': rows[:, 0].long()})
        metric = MeanAveragePrecision(box_format='xyxy', class_metrics=True)
        metric.update([{key: f[key] for key in ('boxes', 'scores', 'labels')} for f in found], gold)
        result = metric.compute()
        scores = {key: float(result[key]) for key in ('map', 'map_50', 'map_75', 'mar_100')}
        for label, value in zip(result['classes'].reshape(-1).tolist(), result['map_per_class'].reshape(-1).tolist()):
            if value >= 0:  # -1: the class is in neither the gold nor the predictions
                scores[f'map_{self.id2label[label].lower()}'] = value
        return scores

    def _logits_and_boxes(self, outputs: tuple[Any, ...]) -> tuple[np.ndarray, np.ndarray]:
        """The model's ``logits`` and ``pred_boxes``: the first (batch, queries, n) arrays with n classes and 4."""
        arrays = [x for x in outputs if isinstance(x, np.ndarray) and x.ndim == 3]
        logits = next(x for x in arrays if x.shape[-1] == len(self.id2label))
        boxes = next(x for x in arrays if x.shape[-1] == 4)
        return logits, boxes
