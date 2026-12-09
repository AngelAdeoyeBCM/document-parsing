from __future__ import annotations

from collections import Counter
from pathlib import Path
from xml.etree import ElementTree

from annotation import revisions
from annotation.corrections import Box, Page, _point_on, _points
from annotation.revisions import (
    Revision,
    Sheet,
    _attribute,
    _link,
    brand_marks,
    chart_titles,
    column_links,
    duplicate_boxes,
    empty_headers,
    figure_links,
    figure_types,
    header_paragraphs,
    link_order,
    margin_logos,
    non_figure_pictures,
    panel_subcaptions,
    read_lines,
    section_levels,
    split_charts,
    tight_pictures,
    watermarks,
)

Rect = tuple[float, float, float, float]


def _sheet(image: Path | None = None, page: int = 1) -> Sheet:
    """An empty 800 x 1000 page of document ab."""
    element = ElementTree.Element('image', name=f'doc_ab_page_{page:06d}.png', width='800', height='1000')
    return Sheet(Page(element, []), None, image)  # type: ignore[arg-type]


def _box(sheet: Sheet, label: str, rect: Rect, text: str = '', layer: str = 'BODY', type: str = '') -> Box:
    box = Box(ElementTree.SubElement(sheet.page.image, 'box', label=label), text)
    box.rect, box.layer = rect, layer
    if type:
        ElementTree.SubElement(box.element, 'attribute', name='type').text = type
    sheet.page.boxes.append(box)
    return box


def _line(sheet: Sheet, label: str, *boxes: Box) -> None:
    points = _points([_point_on(sheet.page, box) for box in boxes])
    ElementTree.SubElement(sheet.page.image, 'polyline', label=label, points=points)


def _lines(sheet: Sheet, label: str) -> list[list[Box]]:
    return [boxes for line, boxes in read_lines(sheet.page) if line.get('label') == label]


def _twice(revise: Revision, sheet: Sheet, document: list[Sheet] | None = None) -> int:
    """How many changes the revision makes, checking that a second run makes none."""
    first = revise(sheet, document or [sheet])
    assert revise(sheet, document or [sheet]) == Counter()
    return first.total()


def _image(tmp_path: Path, *rects: Rect) -> Path:
    """A white page image with the rectangles inked black."""
    from PIL import Image, ImageDraw

    image = Image.new('L', (800, 1000), 255)
    for rect in rects:
        ImageDraw.Draw(image).rectangle(rect, fill=0)
    image.save(tmp_path / 'page.png')
    return tmp_path / 'page.png'


def test_watermarks_become_page_footers_off_the_reading_order() -> None:
    sheet = _sheet()
    header = _box(sheet, 'page_header', (50, 20, 750, 40), 'Global Research')
    mark = _box(sheet, 'text', (50, 950, 750, 970), 'This document is being provided for the exclusive use of A')
    body = _box(sheet, 'text', (50, 100, 750, 200), 'Markets were prepared for the worst.')  # not at the start
    _line(sheet, 'reading_order', header, body, mark)

    assert _twice(watermarks, sheet) == 1
    assert (mark.label, mark.layer, body.label) == ('page_footer', 'FURNITURE', 'text')
    assert _lines(sheet, 'reading_order') == [[header, body]]


def test_brand_marks_become_furniture_logos_drawn_as_on_the_other_pages() -> None:
    document = [_sheet(page=page) for page in (1, 2, 3)]
    for sheet in document[:2]:
        _box(sheet, 'picture', (40, 20, 200, 60), layer='FURNITURE', type='LOGO')
    sheet = document[2]
    mark = _box(sheet, 'page_header', (42, 22, 198, 58), 'J.P.Morgan')
    body = _box(sheet, 'text', (40, 300, 700, 400), 'Body')
    _line(sheet, 'reading_order', mark, body)

    assert _twice(brand_marks, sheet, document) == 1
    assert (mark.label, mark.layer, _attribute(mark, 'type'), mark.rect) == (
        'picture',
        'FURNITURE',
        'LOGO',
        (40, 20, 200, 60),
    )
    assert _lines(sheet, 'reading_order') == [[mark, body]]


def test_figure_types_makes_pictures_in_a_figure_charts() -> None:
    sheet = _sheet()
    _box(sheet, 'caption', (50, 100, 750, 130), 'Figure 1: Rates')
    _box(sheet, 'picture', (50, 140, 350, 400), type='CHART')
    beside = _box(sheet, 'picture', (400, 140, 750, 400), type='OTHER')  # under the same caption
    _box(sheet, 'text', (50, 420, 750, 480), 'Body')
    alone = _box(sheet, 'picture', (50, 500, 350, 700), type='OTHER')  # text between it and the caption

    assert _twice(figure_types, sheet) == 1
    assert (_attribute(beside, 'type'), _attribute(alone, 'type')) == ('CHART', 'OTHER')


def test_non_figure_pictures_go_to_furniture_but_not_those_in_tables() -> None:
    sheet = _sheet()
    chart = _box(sheet, 'picture', (50, 100, 350, 400), type='CHART')
    photo = _box(sheet, 'picture', (400, 100, 750, 400), type='OTHER')
    logo = _box(sheet, 'picture', (50, 420, 150, 460), type='LOGO')
    _box(sheet, 'table', (50, 500, 750, 800))
    icon = _box(sheet, 'picture', (60, 510, 100, 540), type='PICTOGRAM')  # a table's content

    assert _twice(non_figure_pictures, sheet) == 2
    assert [box.layer for box in (chart, photo, logo, icon)] == ['BODY', 'FURNITURE', 'FURNITURE', 'BODY']
    assert [_attribute(box, 'type') for box in (photo, logo, icon)] == ['OTHER', 'LOGO', 'PICTOGRAM']


def test_split_charts_cuts_a_picture_at_its_gutters_but_not_a_chart_from_its_labels(tmp_path: Path) -> None:
    charts = [(100, 200, 250, 400), (300, 200, 450, 400), (500, 200, 650, 400)]
    labels = [(100, y, 160, y + 6) for y in range(500, 690, 20)]  # a column of category names beside its bars
    sheet = _sheet(_image(tmp_path, *charts, *labels, (200, 500, 400, 690)))
    caption = _box(sheet, 'caption', (90, 150, 660, 180), 'Figure 1: Three charts')
    three = _box(sheet, 'picture', (90, 190, 660, 410), type='CHART')
    bars = _box(sheet, 'picture', (90, 490, 410, 700), type='CHART')
    _line(sheet, 'reading_order', caption, three, bars)
    _line(sheet, 'to_caption', three, caption)

    assert _twice(split_charts, sheet) == 1
    pieces = [box for box in sheet.page.boxes if box.label == 'picture' and box is not bars]
    assert [box.rect for box in pieces] == [(x0, y0, x1 + 1, y1 + 1) for x0, y0, x1, y1 in charts]
    assert _lines(sheet, 'reading_order') == [[caption, *pieces, bars]]
    assert sorted(map(_link, _lines(sheet, 'to_caption')), key=lambda pair: pair[0].rect) == [
        (p, caption) for p in pieces
    ]


def test_tight_pictures_fits_a_chart_box_to_its_ink(tmp_path: Path) -> None:
    sheet = _sheet(_image(tmp_path, (200, 280, 350, 290), (200, 300, 400, 500)))  # a title over a chart
    chart = _box(sheet, 'picture', (210, 270, 460, 560), type='CHART')  # cuts into the chart's left side

    assert _twice(tight_pictures, sheet) == 1
    assert chart.rect == (198, 278, 403, 503)


def test_figure_links_links_every_chart_to_its_figures_caption_and_footnote() -> None:
    sheet = _sheet()
    caption = _box(sheet, 'caption', (50, 100, 750, 130), 'Figure 2: Rates')
    charts = [_box(sheet, 'picture', (x, 140, x + 200, 300), type='CHART') for x in (50, 280, 510)]
    note = _box(sheet, 'footnote', (50, 310, 750, 330), 'Source: X')
    _line(sheet, 'to_caption', charts[0], caption)

    assert _twice(figure_links, sheet) == 5
    assert {_link(boxes) for boxes in _lines(sheet, 'to_caption')} == {(chart, caption) for chart in charts}
    assert {_link(boxes) for boxes in _lines(sheet, 'to_footnote')} == {(chart, note) for chart in charts}


def test_figure_links_gives_side_by_side_charts_each_their_own_source() -> None:
    sheet = _sheet()
    caption = _box(sheet, 'caption', (50, 100, 350, 130), 'Figure 3: Two charts')
    left, right = (_box(sheet, 'picture', (x, 140, x + 300, 300), type='CHART') for x in (50, 450))
    notes = [_box(sheet, 'footnote', (x, 310, x + 150, 330), 'Source: X') for x in (50, 450)]

    assert _twice(figure_links, sheet) == 4
    assert {_link(boxes) for boxes in _lines(sheet, 'to_caption')} == {(left, caption), (right, caption)}
    assert {_link(boxes) for boxes in _lines(sheet, 'to_footnote')} == {(left, notes[0]), (right, notes[1])}


def test_panel_subcaptions_link_each_rows_title_to_its_panels_under_the_figure_caption() -> None:
    sheet = _sheet()
    exhibit = _box(sheet, 'caption', (50, 100, 750, 130), 'Exhibit 6: Utilization rates')
    first = _box(sheet, 'caption', (60, 140, 740, 155), 'China Ethylene Production')
    top = [_box(sheet, 'picture', (x, 160, x + 340, 350), type='CHART') for x in (50, 410)]
    second = _box(sheet, 'text', (60, 360, 740, 375), 'China Propylene Production')  # mislabelled
    bottom = [_box(sheet, 'picture', (x, 380, x + 340, 570), type='CHART') for x in (50, 410)]
    note = _box(sheet, 'footnote', (50, 580, 750, 600), 'Source: X')
    other = _box(sheet, 'caption', (50, 680, 750, 700), 'Exhibit 7: Money')
    subtitle = _box(sheet, 'caption', (50, 705, 200, 720), '% yoy')  # over one panel: the report's subtitle
    pair = [_box(sheet, 'picture', (x, 730, x + 340, 900), type='CHART') for x in (50, 410)]
    _line(sheet, 'to_caption', top[0], first)
    _line(sheet, 'to_caption', bottom[0], first)  # the next row's

    assert _twice(panel_subcaptions, sheet) == 1 + 3 + 1
    assert second.label == 'caption'
    expected = {(chart, first) for chart in top} | {(chart, second) for chart in bottom}
    assert {_link(boxes) for boxes in _lines(sheet, 'to_caption')} == expected

    figure_links(sheet, [sheet])
    links = {_link(boxes) for boxes in _lines(sheet, 'to_caption')}
    assert {(chart, exhibit) for chart in top + bottom} | {(chart, other) for chart in pair} <= links
    assert (pair[0], subtitle) not in links
    assert {_link(boxes) for boxes in _lines(sheet, 'to_footnote')} == {(chart, note) for chart in top + bottom}


def test_column_links_removes_links_to_the_next_columns_caption_or_footnote_only() -> None:
    sheet = _sheet()
    captions = [_box(sheet, 'caption', (x, 100, x + 300, 130), f'Figure {n}: Rates') for n, x in ((1, 50), (2, 450))]
    left, right = (_box(sheet, 'picture', (x, 140, x + 300, 300), type='CHART') for x in (50, 450))
    notes = [_box(sheet, 'footnote', (x, 310, x + 150, 330), 'Source: X') for x in (50, 450)]
    row = _box(sheet, 'picture', (450, 400, 750, 600), type='CHART')  # under figure 1's caption alone: no own one
    for chart, caption, note in ((left, captions[0], notes[0]), (right, captions[1], notes[1])):
        _line(sheet, 'to_caption', chart, caption)
        _line(sheet, 'to_footnote', chart, note)
    _line(sheet, 'to_footnote', right, notes[0])  # the wrong one
    _line(sheet, 'to_caption', row, captions[0])

    assert _twice(column_links, sheet) == 1
    assert {_link(boxes) for boxes in _lines(sheet, 'to_footnote')} == {(left, notes[0]), (right, notes[1])}
    assert (row, captions[0]) in {_link(boxes) for boxes in _lines(sheet, 'to_caption')}


def test_column_links_keeps_a_footnote_left_of_a_table_that_no_other_chart_is_over() -> None:
    sheet = _sheet()
    table = _box(sheet, 'table', (300, 100, 750, 500))
    notes = [_box(sheet, 'footnote', (50, 510, 290, 525), '© 2025 Bank'), _box(sheet, 'footnote', (50, 530, 750, 545))]
    for note in notes:
        _line(sheet, 'to_footnote', table, note)

    assert _twice(column_links, sheet) == 0


def test_chart_titles_folds_a_charts_own_titles_into_it_but_not_shared_or_table_ones() -> None:
    sheet = _sheet()
    _box(sheet, 'caption', (50, 100, 600, 120), 'Exhibit 1: Output')
    title = _box(sheet, 'caption', (200, 130, 500, 145), 'Electricity Output')  # centred over the plot
    chart = _box(sheet, 'picture', (50, 150, 650, 300), type='CHART')
    inner = _box(sheet, 'caption', (250, 160, 450, 175), 'Electricity, % yoy')  # inside it
    _box(sheet, 'caption', (50, 320, 600, 340), 'Exhibit 2: Money')
    subtitle = _box(sheet, 'caption', (50, 345, 600, 360), 'M1 and M2, % yoy')  # flush left
    flush = _box(sheet, 'picture', (50, 365, 650, 500), type='CHART')
    _box(sheet, 'caption', (50, 520, 750, 540), 'Exhibit 3: Rates')
    shared = _box(sheet, 'caption', (60, 545, 740, 560), 'Policy rates')  # over both panels: their subcaption
    for x in (50, 410):
        _box(sheet, 'picture', (x, 565, x + 340, 700), type='CHART')
    _box(sheet, 'caption', (50, 720, 750, 740), 'Exhibit 4: Fair value')
    tabled = _box(sheet, 'caption', (50, 745, 600, 760), 'Fair value of USD pairs')  # a table's
    _box(sheet, 'table', (50, 765, 750, 900))
    _line(sheet, 'to_caption', chart, title)

    assert _twice(chart_titles, sheet) == 3
    assert not {title, inner, subtitle} & set(sheet.page.boxes) and {shared, tabled} <= set(sheet.page.boxes)
    assert (chart.rect, flush.rect) == ((50, 130, 650, 300), (50, 345, 650, 500))
    assert _lines(sheet, 'to_caption') == []


def test_duplicate_boxes_drop_the_twin_on_no_line() -> None:
    sheet = _sheet()
    caption = _box(sheet, 'caption', (50, 80, 600, 95), 'Exhibit 1: Output')
    chart = _box(sheet, 'picture', (50, 100, 600, 400), type='CHART')
    twin = _box(sheet, 'table', (49, 99, 601, 401))
    text = _box(sheet, 'text', (50, 450, 600, 500), 'Body')
    loose = [_box(sheet, 'picture', (50, 600, 600, 900), type='CHART'), _box(sheet, 'table', (50, 600, 600, 900))]
    _line(sheet, 'reading_order', caption, chart, text)
    _line(sheet, 'to_caption', chart, caption)

    assert _twice(duplicate_boxes, sheet) == 1
    assert twin not in sheet.page.boxes and twin.element not in list(sheet.page.image)
    assert _lines(sheet, 'reading_order') == [[caption, chart, text]]
    assert all(box in sheet.page.boxes for box in loose)  # neither on a line: which to keep is for a person


def test_empty_headers_become_logos_but_not_page_numbers_or_words() -> None:
    sheet = _sheet()
    mark = _box(sheet, 'page_header', (50, 20, 300, 45), 'M', 'FURNITURE')
    country = _box(sheet, 'page_header', (400, 20, 450, 45), 'US', 'FURNITURE')
    number = _box(sheet, 'page_footer', (700, 960, 720, 975), '17', 'FURNITURE')

    assert _twice(empty_headers, sheet) == 1
    assert (mark.label, mark.layer, _attribute(mark, 'type')) == ('picture', 'FURNITURE', 'LOGO')
    assert (country.label, number.label) == ('page_header', 'page_footer')


def test_link_order_puts_a_charts_captions_and_footnotes_in_reading_order() -> None:
    sheet = _sheet()
    exhibit = _box(sheet, 'caption', (50, 100, 600, 120), 'Exhibit 1: Output')
    subtitle = _box(sheet, 'caption', (50, 125, 600, 140), '% yoy')
    first, second = (_box(sheet, 'picture', (x, 150, x + 300, 400), type='CHART') for x in (50, 400))
    notes = [_box(sheet, 'footnote', (50, y, 600, y + 15), text) for y, text in ((410, 'Note: X'), (430, 'Source: Y'))]
    _line(sheet, 'reading_order', exhibit, subtitle, first, second, *notes)
    _line(sheet, 'to_footnote', first, notes[1])
    _line(sheet, 'to_caption', first, subtitle)  # drawn before the 'Exhibit 1' caption it follows
    _line(sheet, 'to_caption', second, exhibit)  # and the caption's link to the second chart before the first's
    _line(sheet, 'to_caption', first, exhibit)
    _line(sheet, 'to_footnote', first, notes[0])

    assert _twice(link_order, sheet) == 1
    assert [_link(boxes) for boxes in _lines(sheet, 'to_caption')] == [
        (first, exhibit),
        (second, exhibit),
        (first, subtitle),
    ]
    assert [_link(boxes) for boxes in _lines(sheet, 'to_footnote')] == [(first, notes[0]), (first, notes[1])]


def test_margin_logos_join_the_reading_order_after_whats_left_of_them() -> None:
    sheet = _sheet()
    mark = _box(sheet, 'picture', (50, 20, 300, 45), layer='FURNITURE', type='LOGO')
    badge = _box(sheet, 'picture', (700, 22, 750, 40), layer='FURNITURE', type='LOGO')
    body = _box(sheet, 'text', (50, 100, 750, 800), 'Body')
    _line(sheet, 'reading_order', mark, body)

    assert _twice(margin_logos, sheet) == 1
    assert _lines(sheet, 'reading_order') == [[mark, badge, body]]


def test_header_paragraphs_merges_a_header_block_and_an_authors_contact_lines() -> None:
    sheet = _sheet()
    header = _box(sheet, 'page_header', (50, 20, 300, 35), 'J.P. Morgan')
    below = _box(sheet, 'page_header', (50, 37, 300, 52), 'Global Research')
    body = _box(sheet, 'text', (50, 100, 750, 800), 'Body')
    author = _box(sheet, 'text', (500, 900, 700, 915), 'Jane Doe', 'FURNITURE')
    email = _box(sheet, 'text', (500, 917, 700, 930), 'jane.doe@bank.com', 'FURNITURE')
    phone = _box(sheet, 'text', (500, 932, 720, 945), '+44 20 1234 5678', 'FURNITURE')
    other = _box(sheet, 'text', (500, 950, 700, 965), 'John Roe', 'FURNITURE')  # the next author
    _line(sheet, 'reading_order', header, below, body, author, email, phone, other)

    assert _twice(header_paragraphs, sheet) == 3
    assert sheet.page.boxes == [header, body, author, other]
    assert (header.rect, header.text) == ((50, 20, 300, 52), 'J.P. Morgan Global Research')
    assert (author.rect, author.text) == ((500, 900, 720, 945), 'Jane Doe jane.doe@bank.com +44 20 1234 5678')
    assert _lines(sheet, 'reading_order') == [[header, body, author, other]]


def test_section_levels_rank_the_documents_header_styles(monkeypatch) -> None:
    styles = {'A': (20.0, False), 'B': (12.0, True), 'C': (12.0, False), 'D': (20.0, False)}
    monkeypatch.setattr(revisions, '_style', lambda text, box: styles[box.text])
    document = [_sheet(page=page) for page in (1, 2)]
    headers = [_box(document[0], 'section_header', (50, y, 750, y + 20), name) for y, name in ((100, 'A'), (200, 'B'))]
    headers += [_box(document[1], 'section_header', (50, y, 750, y + 20), name) for y, name in ((100, 'C'), (200, 'D'))]

    assert sum(_twice(section_levels, sheet, document) for sheet in document) == 4
    assert [_attribute(box, 'level') for box in headers] == ['1', '2', '3', '1']
