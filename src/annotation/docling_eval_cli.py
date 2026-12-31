"""Run docling-eval's command line (``python -m annotation.docling_eval_cli <docling-eval arguments>``).

docling-eval 1.4.2 imports ``docling_ibm_models.layoutmodel`` and ``docling_ibm_models.reading_order`` when its
command line starts, but docling-ibm-models 4, which Docling 2.153 requires, no longer has them. Only docling-eval's
pixel-layout and reading-order evaluators use them, and the annotation workflow (create-gt, create-eval with the
Docling provider, create-cvat) never runs either, so the missing modules are stubbed: any name imported from them
fails only when it is used.

docling-eval's Docling provider runs OCR, but the pre-annotations must match B0 (``do_ocr=False``): every sampled
document has an embedded text layer. docling-eval has no option for it, so OCR is switched off where Docling's PDF
pipeline is built.

docling-cvat-tools, which turns CVAT annotations into the gold (create-gt --benchmark CVAT), reads each page with the
PDF backend's ``load_page``, but Docling 2.153's threaded docling-parse backend only offers ``iter_pages`` and fails
every document. ``load_page`` is given back: the document's pages are parsed once, in order, and kept. It also
falls back to OCR for a page whose text it rates as poor, and that OCR (ocrmac) runs on macOS only, so on Linux the
whole document was dropped from the gold. The PDF's own text is always used instead, as everywhere else here.

The CVAT dataset builder counts documents from 1 but compares the count with the 0-based index range, so it
silently dropped the document whose name sorts last; its range is shifted by one to match.
"""

from __future__ import annotations

import importlib.util
import sys
import types
from typing import Any

REMOVED = ('docling_ibm_models.layoutmodel.labels', 'docling_ibm_models.reading_order.reading_order_rb')


def _unsupported(name: str) -> type:
    if name.startswith('__'):
        raise AttributeError(name)  # module internals (__file__, __path__) others inspect

    def fail(*_: object, **__: object) -> None:
        raise RuntimeError(f'{name} needs docling-ibm-models < 4; docling-eval evaluators using it are not supported')

    return type(name, (), {'__init__': fail})


def _stub_removed_modules() -> None:
    for path in REMOVED:
        package = path.rsplit('.', 1)[0]
        if importlib.util.find_spec(package) is not None:
            continue  # an older docling-ibm-models that still has it
        for name in (package, path):
            module = types.ModuleType(name)
            module.__getattr__ = _unsupported  # type: ignore[method-assign]  # PEP 562: any imported name
            sys.modules[name] = module


def _disable_ocr() -> None:
    from docling.pipeline.standard_pdf_pipeline import StandardPdfPipeline

    init = StandardPdfPipeline.__init__

    def no_ocr_init(self: StandardPdfPipeline, pipeline_options: Any) -> None:
        pipeline_options.do_ocr = False
        init(self, pipeline_options)

    StandardPdfPipeline.__init__ = no_ocr_init  # type: ignore[method-assign]


def _allow_load_page() -> None:
    from docling.backend.docling_parse_backend import ThreadedDoclingParseDocumentBackend

    def load_page(self: ThreadedDoclingParseDocumentBackend, page_no: int) -> Any:
        pages = self.__dict__.setdefault('_pages', None)
        if pages is None:
            pages = self.__dict__['_pages'] = list(self.iter_pages())
            pages.sort(key=lambda page: page.page_no)
        return pages[page_no]  # 0-based, as load_page has always been

    ThreadedDoclingParseDocumentBackend.load_page = load_page  # type: ignore[method-assign,assignment]


def _trust_text_layer() -> None:
    from docling.models.stages.page_preprocessing.page_preprocessing_model import PagePreprocessingModel

    PagePreprocessingModel.rate_text_quality = lambda *_: 1.0  # type: ignore[method-assign,assignment]


def _keep_last_document() -> None:
    from docling_eval.dataset_builders.cvat_dataset_builder import CvatDatasetBuilder

    indices = CvatDatasetBuilder.get_effective_indices

    def one_based(self: CvatDatasetBuilder, total_items: int) -> tuple[int, int]:
        begin, end = indices(self, total_items)
        return begin + 1, end + 1

    CvatDatasetBuilder.get_effective_indices = one_based  # type: ignore[method-assign]


if __name__ == '__main__':
    _stub_removed_modules()
    _disable_ocr()
    _allow_load_page()
    _trust_text_layer()
    _keep_last_document()
    from docling_eval.cli.main import app

    sys.argv[0] = 'docling-eval'
    app()
