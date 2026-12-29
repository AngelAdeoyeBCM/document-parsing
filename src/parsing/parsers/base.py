from __future__ import annotations

import sys
import time
from abc import ABC, abstractmethod
from dataclasses import asdict, dataclass
from importlib import metadata
from pathlib import Path
from types import MappingProxyType
from typing import ClassVar

from docling_core.types.doc import DoclingDocument

from inventory import PdfSource

from ..core import ParsedDocument, ParserInfo

PageRange = tuple[int, int]  # first and last page, 1-based and inclusive, as Docling's page_range
ALL_PAGES: PageRange = (1, sys.maxsize)  # Docling's DEFAULT_PAGE_RANGE


@dataclass(frozen=True, slots=True)
class ParserConfig:
    """Settings for one parser; each backend subclasses this with its own fields."""


class Parser(ABC):
    """Converts one PDF file into a DoclingDocument, timed and labelled with the parser that made it."""

    name: ClassVar[str]
    package: ClassVar[str]  # distribution whose version is recorded with the output
    config_cls: ClassVar[type[ParserConfig]] = ParserConfig

    def __init__(self, config: ParserConfig | None = None) -> None:
        config = config if config is not None else self.config_cls()
        if not isinstance(config, self.config_cls):
            raise TypeError(f'{type(self).__name__} expects {self.config_cls.__name__}, got {type(config).__name__}')
        self.config = config
        self.info = ParserInfo(self.name, metadata.version(self.package), MappingProxyType(asdict(config)))

    def parse(self, source: PdfSource, page_range: PageRange = ALL_PAGES) -> ParsedDocument:
        """Convert the source PDF's pages in ``page_range`` (1-based, inclusive); they keep their source numbers.

        Tail triage passes ``(1, last_kept)``, so skipped pages are never read by the models. Only the conversion is
        timed.
        """
        start = time.perf_counter()
        document = self._convert(source.path, page_range)
        return ParsedDocument(source=source, parser=self.info, document=document, seconds=time.perf_counter() - start)

    @abstractmethod
    def _convert(self, path: Path, page_range: PageRange) -> DoclingDocument:
        """The pages in ``page_range`` of the PDF at ``path`` as a DoclingDocument, numbered as in the PDF."""
