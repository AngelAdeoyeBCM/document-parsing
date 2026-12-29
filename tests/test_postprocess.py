from __future__ import annotations

from docling_core.types.doc import (
    BoundingBox,
    ContentLayer,
    CoordOrigin,
    DocItemLabel,
    DoclingDocument,
    PictureClassificationMetaField,
    PictureMeta,
    ProvenanceItem,
    Size,
)
from docling_core.types.doc.items.picture.meta import PictureClassificationPrediction

from inventory import PdfSource
from parsing.core import ParsedDocument, ParserInfo
from parsing.postprocess import ChartFilter, ParagraphRepair


def _picture(doc: DoclingDocument, caption: str, class_name: str, confidence: float) -> None:
    prov = ProvenanceItem(page_no=1, bbox=BoundingBox(l=10, t=100, r=200, b=10), charspan=(0, 0))
    text = doc.add_text(label=DocItemLabel.CAPTION, text=caption, prov=prov)
    picture = doc.add_picture(caption=text, prov=prov)
    picture.meta = PictureMeta(
        classification=PictureClassificationMetaField(
            predictions=[PictureClassificationPrediction(class_name=class_name, confidence=confidence)]
        )
    )


def test_chart_filter_drops_every_non_chart_and_keeps_their_captions(make_pdf) -> None:
    doc = DoclingDocument(name='x')
    doc.add_page(page_no=1, size=Size(width=600, height=800))
    _picture(doc, 'Fig 1: Copper balance', 'line_chart', 0.9)
    _picture(doc, 'Fig 2: Mislinked caption', 'logo', 0.95)
    _picture(doc, 'Unsure', 'photograph', 0.3)
    parsed = ParsedDocument(PdfSource.from_path(make_pdf('a.pdf', [['x']])), ParserInfo('docling', '0'), doc)

    result = ChartFilter().process(parsed)

    pictures = result.document.document.pictures
    assert len(pictures) == 1
    assert result.notes['pictures_dropped'] == {'logo': 1, 'photograph': 1}
    assert {t.text for t in result.document.document.texts} >= {
        'Fig 1: Copper balance',
        'Fig 2: Mislinked caption',
        'Unsure',
    }
    assert len(parsed.document.pictures) == 3


def _pages(count: int) -> DoclingDocument:
    doc = DoclingDocument(name='x')
    for page in range(1, count + 1):
        doc.add_page(page_no=page, size=Size(width=600, height=800))
    return doc


def _prov(page: int, left: float, right: float, top: float = 400, span: tuple[int, int] = (0, 0)) -> ProvenanceItem:
    box = BoundingBox(l=left, t=top, r=right, b=top - 20, coord_origin=CoordOrigin.BOTTOMLEFT)
    return ProvenanceItem(page_no=page, bbox=box, charspan=span)


def _joined(doc: DoclingDocument, text: str, *parts: tuple[ProvenanceItem, int]) -> None:
    """A text as Docling joins it: each later part's charspan starts one past the space before it."""
    first, *rest = parts
    item = doc.add_text(label=DocItemLabel.TEXT, text=text, prov=first[0])
    for prov, start in rest:
        item.prov.append(prov.model_copy(update={'charspan': (start, len(text))}))


def _body(result) -> list[tuple[str, str]]:
    doc = result.document.document
    layers = set(ContentLayer)
    return [(i.label.value, i.text) for i, _ in doc.iterate_items(included_content_layers=layers) if hasattr(i, 'text')]


def test_paragraph_repair_splits_a_main_column_from_its_sidebar_and_joins_it_overleaf(make_pdf) -> None:
    doc = _pages(2)
    main = 'Powell was pressed on why inflation comes down and the'
    side = 'We expect no change in the stance of policy.'
    _joined(doc, f'{main} {side}', (_prov(1, 40, 370, 60), 0), (_prov(1, 390, 550, 760), len(main) + 1))
    doc.add_text(label=DocItemLabel.TEXT, text='labour market looks fine.', prov=_prov(2, 40, 370, 760))
    parsed = ParsedDocument(PdfSource.from_path(make_pdf('a.pdf', [['x']])), ParserInfo('docling', '0'), doc)

    result = ParagraphRepair().process(parsed)

    assert _body(result) == [('text', f'{main} labour market looks fine.'), ('text', side)]
    paragraph = result.document.document.texts[0]
    assert [p.page_no for p in paragraph.prov] == [1, 2]
    assert paragraph.prov[1].charspan == (len(main) + 1, len(paragraph.text))
    assert result.notes['docling_joins_undone'] == 1
    assert result.notes['joined'] == {'page': 1}


def test_paragraph_repair_restores_and_rejoins_a_word_docling_dehyphenated(make_pdf) -> None:
    doc = _pages(2)
    first, second = 'Prices are still rising and so is infla-', 'tion in May.'
    text = first[:-1] + second
    _joined(doc, text, (_prov(1, 40, 370, 60), 0), (_prov(2, 40, 370, 760), len(first) + 1))
    parsed = ParsedDocument(PdfSource.from_path(make_pdf('a.pdf', [['x']])), ParserInfo('docling', '0'), doc)

    result = ParagraphRepair().process(parsed)

    assert _body(result) == [('text', text)]
    assert result.document.document.texts[0].prov[1].charspan == (len(first) - 1, len(text))


def test_paragraph_repair_relabels_sources_and_contact_lines_and_joins_across_them(make_pdf) -> None:
    doc = _pages(3)
    add = doc.add_text
    add(label=DocItemLabel.TEXT, text='Jane Doe (44-20) 7134-1504 jane.doe@bank.com', prov=_prov(1, 40, 370, 760))
    add(label=DocItemLabel.TEXT, text='Growth slowed sharply in the quarter as the', prov=_prov(2, 40, 370, 60))
    add(label=DocItemLabel.TEXT, text='Source: Bloomberg', prov=_prov(2, 40, 370, 30))
    add(label=DocItemLabel.TEXT, text='Jane Doe (44-20) 7134-1504 jane.doe@bank.com', prov=_prov(3, 40, 370, 780))
    add(label=DocItemLabel.TEXT, text='tariffs bit into demand.', prov=_prov(3, 40, 370, 700))
    parsed = ParsedDocument(PdfSource.from_path(make_pdf('a.pdf', [['x']])), ParserInfo('docling', '0'), doc)

    result = ParagraphRepair().process(parsed)

    assert _body(result) == [
        ('text', 'Jane Doe (44-20) 7134-1504 jane.doe@bank.com'),  # the first page's authors stay in the body
        ('text', 'Growth slowed sharply in the quarter as the tariffs bit into demand.'),
        ('footnote', 'Source: Bloomberg'),
        ('page_header', 'Jane Doe (44-20) 7134-1504 jane.doe@bank.com'),
    ]
    header = result.document.document.texts[3]
    assert header.content_layer == ContentLayer.FURNITURE
    assert result.notes['relabelled'] == {'footnote: source or note': 1, 'furniture: contact': 1}


def test_paragraph_repair_leaves_labels_alone_without_relabel(make_pdf) -> None:
    doc = _pages(2)
    doc.add_text(
        label=DocItemLabel.TEXT, text='Growth slowed sharply in the quarter as the', prov=_prov(1, 40, 370, 60)
    )
    doc.add_text(label=DocItemLabel.TEXT, text='Source: Bloomberg', prov=_prov(1, 40, 370, 30))
    doc.add_text(label=DocItemLabel.TEXT, text='tariffs bit into demand.', prov=_prov(2, 40, 370, 700))
    parsed = ParsedDocument(PdfSource.from_path(make_pdf('a.pdf', [['x']])), ParserInfo('docling', '0'), doc)

    result = ParagraphRepair(relabel=False).process(parsed)

    assert [label for label, _ in _body(result)] == ['text', 'text', 'text']
    assert result.notes['joined'] == {}
