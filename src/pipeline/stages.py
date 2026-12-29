from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path

from pypdf import PdfReader

from inventory import InventoryStore, PdfSource
from parsing.core import ParsedDocument
from parsing.parsers import Parser
from parsing.parsers.base import ALL_PAGES, PageRange
from triage import PageVerdict, RuleClassifier, TailPolicy

from .manifest import save_document
from .routing import DEFAULT_ROUTE, Router

# Disabled PostprocessStage; restore this import with it:
# from parsing.postprocess import DocumentProcessor


@dataclass(frozen=True, slots=True)
class TriageResult:
    """Which pages triage kept; the default, for a document not triaged, keeps them all."""

    page_range: PageRange = ALL_PAGES  # content pages, 1-based and inclusive
    verdicts: tuple[PageVerdict, ...] = ()  # one per source page
    skipped_texts: Mapping[int, str] = field(default_factory=dict)  # page -> text outside page_range, only if kept

    @property
    def skipped_pages(self) -> frozenset[int]:
        first, last = self.page_range
        return frozenset(verdict.page for verdict in self.verdicts if not first <= verdict.page <= last)


@dataclass(frozen=True, slots=True)
class WorkItem:
    """One document's state as it moves through the stages."""

    source: PdfSource
    page_texts: tuple[str, ...] = ()  # pypdf text layer, one entry per page; after triage, only the content pages
    triage: TriageResult = TriageResult()
    route: str = DEFAULT_ROUTE
    document: ParsedDocument | None = None
    notes: Mapping[str, object] = field(default_factory=dict)  # post-processing outcomes for run.jsonl
    outputs: tuple[Path, ...] = ()

    def require_document(self) -> ParsedDocument:
        if self.document is None:
            raise RuntimeError(f'{self.source.doc_id}: no parsed document; a ParseStage must run first')
        return self.document


class Stage(ABC):
    def prepare(self, corpus: Iterable[PdfSource]) -> None:
        """Corpus-level pass before any document runs; most stages need none."""

    @abstractmethod
    def run(self, item: WorkItem) -> WorkItem: ...


def read_text_layer(source: PdfSource, store: InventoryStore | None = None) -> tuple[str, ...]:
    """The pypdf text layer, from the inventory when it holds this content, else read from the PDF."""
    texts = store.page_texts(source.hash_id) if store is not None else None
    if texts is None:
        texts = tuple(page.extract_text() or '' for page in PdfReader(source.path).pages)
    return texts


class TextLayerStage(Stage):
    """Each page's embedded text, for triage and routing; reused from the inventory rather than re-read."""

    def __init__(self, store: InventoryStore | None = None) -> None:
        self.store = store

    def run(self, item: WorkItem) -> WorkItem:
        return replace(item, page_texts=read_text_layer(item.source, self.store))


class TriageStage(Stage):
    """Narrows the page range to the content: ``rules`` flag boilerplate pages and ``policy`` picks the range kept.

    The text of pages outside the range is dropped, so later stages (routing, parsing) never see it; with
    ``keep_skipped_text`` it is set aside in ``TriageResult.skipped_texts`` for inspection. Verdicts the inventory
    ``store`` holds under the triage ``key`` are reused instead of classifying again.
    """

    def __init__(
        self,
        rules: RuleClassifier,
        policy: TailPolicy,
        *,
        keep_skipped_text: bool = False,
        store: InventoryStore | None = None,
        key: str | None = None,
    ) -> None:
        self.rules = rules
        self.policy = policy
        self.keep_skipped_text = keep_skipped_text
        self.store = store
        self.key = key

    def run(self, item: WorkItem) -> WorkItem:
        stored = self.store.triage(item.source.hash_id, self.key) if self.store is not None and self.key else None
        verdicts = stored[0] if stored is not None else tuple(self.rules.classify(item.page_texts))
        first, last = page_range = self.policy.content_range(verdicts)
        pages = enumerate(item.page_texts, start=1)
        skipped = {page: text for page, text in pages if not first <= page <= last} if self.keep_skipped_text else {}
        return replace(
            item, page_texts=item.page_texts[first - 1 : last], triage=TriageResult(page_range, verdicts, skipped)
        )


class RouteStage(Stage):
    """Chooses which parser configuration handles the document, e.g. OCR for image-only PDFs."""

    def __init__(self, router: Router) -> None:
        self.router = router

    def run(self, item: WorkItem) -> WorkItem:
        return replace(item, route=self.router.route(item.page_texts))


class ParseStage(Stage):
    """Parses the pages triage kept (Docling's page_range), by default the whole source PDF."""

    def __init__(self, parsers: Mapping[str, Parser]) -> None:
        if DEFAULT_ROUTE not in parsers:
            raise ValueError(f'ParseStage needs a {DEFAULT_ROUTE!r} parser')
        self.parsers = dict(parsers)

    def run(self, item: WorkItem) -> WorkItem:
        parsed = self.parsers[item.route].parse(item.source, item.triage.page_range)
        return replace(item, document=replace(parsed, skipped_pages=item.triage.skipped_pages))


# Disabled: PostprocessStage.
#
# class PostprocessStage(Stage):
#     """Applies document processors in order, e.g. dropping non-chart pictures."""
#
#     def __init__(self, processors: Sequence[DocumentProcessor]) -> None:
#         self.processors = tuple(processors)
#
#     def run(self, item: WorkItem) -> WorkItem:
#         document, notes = item.require_document(), dict(item.notes)
#         for processor in self.processors:
#             result = processor.process(document)
#             document = result.document
#             notes[processor.name] = result.notes
#         return replace(item, document=document, notes=notes)


class WriteStage(Stage):
    """Saves the lossless DoclingDocument JSON; serializations and visualizations are derived from it on demand."""

    def __init__(self, out_dir: Path) -> None:
        self.out_dir = out_dir

    def run(self, item: WorkItem) -> WorkItem:
        return replace(item, outputs=(save_document(item.require_document(), self.out_dir),))
