from __future__ import annotations

from collections import Counter
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from xml.etree import ElementTree

from annotation import revisions
from annotation.corrections import Box, Page, _point_on, _points
from annotation.revisions import (
    Revision,
    Row,
    Sheet,
    _attribute,
    _link,
    bar_titles,
    brand_marks,
    caption_subtitles,
    chart_tables,
    chart_titles,
    column_links,
    duplicate_boxes,
    empty_headers,
    figure_links,
    figure_types,
    flat_levels,
    furniture_order,
    furniture_zones,
    hidden_boxes,
    lead_ins,
    link_order,
    list_items,
    margin_logos,
    margin_marks,
    non_figure_pictures,
    notes_to_footnotes,
    page_footnotes,
    page_one,
    panel_subcaptions,
    paragraphs,
    photos,
    read_lines,
    reading_order_last,
    reading_order_orphans,
    repeated_labels,
    split_authors,
    split_blocks,
    split_charts,
    table_pictures,
    text_marks,
    tight_pictures,
    tight_text,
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
    mark = _box(sheet, 'page_header', (42, 22, 198, 58), 'M')  # no text layer: a logo
    body = _box(sheet, 'text', (40, 300, 700, 400), 'Body')
    _line(sheet, 'reading_order', mark, body)
    for other in document:
        _box(other, 'page_header', (600, 22, 700, 58), 'J P M O R G A N')  # a word: stays a header (text-marks)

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
    note = _box(sheet, 'footnote', (72, 410, 218, 420), 'Source: BIS')
    redrawn = _box(sheet, 'footnote', (71, 410, 219, 422), 'Source: BIS')  # drawn again over it
    _line(sheet, 'reading_order', caption, chart, note, text)
    _line(sheet, 'to_caption', chart, caption)

    assert _twice(duplicate_boxes, sheet) == 2
    assert redrawn not in sheet.page.boxes and note in sheet.page.boxes
    assert twin not in sheet.page.boxes and twin.element not in list(sheet.page.image)
    assert _lines(sheet, 'reading_order') == [[caption, chart, note, text]]
    assert all(box in sheet.page.boxes for box in loose)  # neither on a line: which to keep is for a person


def test_empty_headers_become_logos_but_not_page_numbers_or_words() -> None:
    sheet = _sheet()
    mark = _box(sheet, 'page_header', (50, 20, 300, 45), 'M', 'FURNITURE')
    country = _box(sheet, 'page_header', (400, 20, 450, 45), 'US', 'FURNITURE')
    number = _box(sheet, 'page_footer', (700, 960, 720, 975), '17', 'FURNITURE')
    line = _box(sheet, 'page_header', (50, 60, 200, 70), '', 'FURNITURE')  # a line of type with no text layer

    assert _twice(empty_headers, sheet) == 1
    assert (mark.label, mark.layer, _attribute(mark, 'type')) == ('picture', 'FURNITURE', 'LOGO')
    assert (country.label, number.label, line.label) == ('page_header', 'page_footer', 'page_header')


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


def test_paragraphs_merge_blocks_but_not_past_a_marker_and_read_stacked_boxes_down() -> None:
    sheet = _sheet()
    logo = _box(sheet, 'page_header', (50, 20, 200, 35), 'J.P. Morgan')
    title = _box(sheet, 'page_header', (450, 20, 611, 35), 'Global Markets Strategy')
    date = _box(sheet, 'page_header', (450, 37, 555, 52), '01 October 2026')
    left = _box(sheet, 'text', (50, 100, 380, 300), 'Body')
    right = _box(sheet, 'text', (420, 100, 750, 500), 'Body')
    below = _box(sheet, 'text', (50, 320, 380, 500), 'Body')  # the left column's next paragraph
    note = _box(sheet, 'footnote', (50, 820, 700, 835), 'Source: Bloomberg, J.P. Morgan')
    rest = _box(sheet, 'footnote', (50, 837, 200, 852), 'estimates')
    other = _box(sheet, 'footnote', (50, 854, 200, 869), 'Note: annual')  # a new note
    author = _box(sheet, 'text', (500, 900, 700, 915), 'Jane Doe')
    email = _box(sheet, 'text', (500, 917, 700, 930), 'jane.doe@bank.com')
    phone = _box(sheet, 'text', (500, 932, 720, 945), '+44 20 1234 5678')
    _line(sheet, 'reading_order', logo, title, left, right, below, date, note, rest, other, author, email, phone)

    assert _twice(paragraphs, sheet) == 5
    assert sheet.page.boxes == [logo, title, left, right, below, note, other, author]
    assert (title.rect, title.text) == ((450, 20, 611, 52), 'Global Markets Strategy 01 October 2026')
    assert (author.rect, author.text) == ((500, 900, 720, 945), 'Jane Doe jane.doe@bank.com +44 20 1234 5678')
    assert note.text == 'Source: Bloomberg, J.P. Morgan estimates'
    assert _lines(sheet, 'reading_order') == [[logo, title, left, below, right, note, other, author]]


def test_flat_levels_put_every_section_header_at_level_1() -> None:
    sheet = _sheet()
    headers = [_box(sheet, 'section_header', (50, y, 750, y + 20), 'Rates') for y in (100, 200)]
    ElementTree.SubElement(headers[0].element, 'attribute', name='level').text = '3'

    assert _twice(flat_levels, sheet) == 2
    assert [_attribute(box, 'level') for box in headers] == ['1', '1']


def test_hidden_boxes_delete_invisible_text_over_blank_paper_only(tmp_path: Path, monkeypatch) -> None:
    sheet = _sheet(_image(tmp_path, (400, 500, 700, 520), (50, 300, 300, 320)))
    sizes = {'hidden': [0.1, 0.1], 'white': [9.0], 'over ink': [0.1], 'visible': [9.0, 0.1], 'Prepared for J': [9.0]}
    monkeypatch.setattr(revisions, '_sizes', lambda text, box: sizes[box.text])
    hidden = _box(sheet, 'text', (50, 100, 300, 120), 'hidden')
    white = _box(sheet, 'footnote', (400, 811, 447, 822), 'white')  # a date set in white under a table
    kept = [_box(sheet, 'text', (400, 500, 700, 520), 'over ink'), _box(sheet, 'text', (50, 300, 300, 320), 'visible')]
    mark = _box(sheet, 'page_footer', (10, 200, 30, 800), 'Prepared for J')  # a watermark in a grey too light
    _line(sheet, 'reading_order', hidden, white, *kept)

    assert _twice(hidden_boxes, sheet) == 2
    assert sheet.page.boxes == [*kept, mark] and _lines(sheet, 'reading_order') == [kept]


def test_table_pictures_delete_pictures_inside_tables() -> None:
    sheet = _sheet()
    table = _box(sheet, 'table', (50, 100, 750, 500))
    _box(sheet, 'picture', (60, 110, 100, 140), type='OTHER')
    chart = _box(sheet, 'picture', (50, 600, 750, 900), type='CHART')

    assert _twice(table_pictures, sheet) == 1
    assert sheet.page.boxes == [table, chart]


def test_watermarks_read_a_vertical_one_backwards() -> None:
    sheet = _sheet()
    mark = _box(sheet, 'text', (10, 200, 30, 800), 'moc.knab@enaj fo esu evisulcxe eht roF')

    assert _twice(watermarks, sheet) == 1
    assert (mark.label, mark.layer) == ('page_footer', 'FURNITURE')


def test_furniture_zones_label_by_where_a_box_sits_against_the_main_content() -> None:
    document = [_sheet(page=page) for page in (1, 2, 3)]
    for sheet in document[1:]:
        _box(sheet, 'page_header', (50, 20, 400, 40), 'Global Markets Strategy')
        _box(sheet, 'page_header', (450, 20, 750, 60), 'Jane Doe jane@bank.com')
        _box(sheet, 'text', (50, 200, 750, 600), 'Body')
    sheet = document[0]
    running = _box(sheet, 'text', (50, 20, 400, 40), 'Global Markets Strategy')  # body text, but a running header
    author = _box(sheet, 'text', (450, 20, 750, 60), 'Jane Doe jane@bank.com', layer='FURNITURE')  # above the content
    logo = _box(sheet, 'picture', (50, 950, 150, 980), type='OTHER')  # under the content
    title = _box(sheet, 'section_header', (50, 100, 600, 130), 'G10 FX fair value')
    side = _box(sheet, 'text', (600, 200, 750, 260), 'Click here to subscribe', layer='FURNITURE')  # beside the body
    _box(sheet, 'text', (50, 200, 550, 900), 'Body')
    number = _box(sheet, 'text', (380, 960, 420, 975), '1')
    date = _box(sheet, 'text', (450, 70, 560, 85), '15 May 2026')  # under the author, above the content
    mark = _box(sheet, 'page_footer', (10, 200, 30, 800), 'For the exclusive use of jane@bank.com', layer='FURNITURE')

    assert _twice(furniture_zones, sheet, document) == 6
    assert [(box.label, box.layer) for box in (running, author, side, number, title, mark, date)] == [
        ('page_header', 'FURNITURE'),
        ('page_header', 'FURNITURE'),
        ('text', 'BODY'),
        ('page_footer', 'FURNITURE'),
        ('section_header', 'BODY'),
        ('page_footer', 'FURNITURE'),
        ('page_header', 'FURNITURE'),
    ]
    assert (logo.layer, _attribute(logo, 'type')) == ('FURNITURE', 'OTHER')


def test_repeated_labels_give_a_running_text_the_label_most_pages_have() -> None:
    document = [_sheet(page=page) for page in (1, 2, 3, 4)]
    text = 'US Fixed Income Weekly 12 May'
    boxes = [_box(sheet, 'page_header', (50, 20, 400, 40), text, layer='FURNITURE') for sheet in document[:3]]
    odd = _box(document[3], 'text', (50, 22, 400, 42), 'US Fixed Income Weekly 19 May')

    assert sum(_twice(repeated_labels, sheet, document) for sheet in document) == 1
    assert {(box.label, box.layer) for box in [*boxes, odd]} == {('page_header', 'FURNITURE')}


def test_chart_titles_fold_a_subtitle_set_well_clear_over_blank_paper(tmp_path: Path) -> None:
    sheet = _sheet(_image(tmp_path, (50, 300, 650, 500)))
    _box(sheet, 'caption', (50, 100, 600, 120), 'Exhibit 1: Output')
    subtitle = _box(sheet, 'caption', (50, 130, 600, 145), 'Electricity, % yoy')  # 15% of the page above the plot
    chart = _box(sheet, 'picture', (50, 280, 650, 500), type='CHART')

    assert _twice(chart_titles, sheet) == 1
    assert subtitle not in sheet.page.boxes and chart.rect == (50, 130, 650, 500)


def test_margin_marks_box_each_unboxed_mark_on_its_own(tmp_path: Path) -> None:
    from PIL import Image, ImageDraw

    logo, tagline, footer = (50, 20, 150, 60), (600, 30, 750, 50), (50, 950, 300, 965)
    image = Image.open(_image(tmp_path, (50, 120, 750, 800), (0, 990, 800, 993), (400, 900, 600, 910)))  # bar: no mark
    for mark in (logo, tagline, footer):
        ImageDraw.Draw(image).rectangle(mark, outline=0, width=3)  # marks are drawn lines, not solid ink
    ImageDraw.Draw(image).rectangle((300, 30, 450, 36), outline=0, width=2)  # a line of type with no text layer
    image.save(tmp_path / 'page.png')
    sheet = _sheet(tmp_path / 'page.png')
    sheet = replace(sheet, text=SimpleNamespace(text_in=lambda rect: 'Global Research' if rect[1] > 900 else ''))
    _box(sheet, 'text', (50, 100, 750, 800), 'Body')

    assert _twice(margin_marks, sheet) == 4
    added = [(box.label, box.layer, _attribute(box, 'type')) for box in sheet.page.boxes[1:]]
    logo = ('picture', 'FURNITURE', 'LOGO')
    assert added == [logo, ('page_header', 'FURNITURE', None), logo, ('page_footer', 'FURNITURE', None)]
    assert [box.rect for box in sheet.page.boxes[1:]] == [
        (48, 18, 153, 63),
        (298, 28, 453, 39),
        (598, 28, 753, 53),
        (48, 948, 303, 968),
    ]


def test_notes_to_footnotes_finds_sources_and_a_charts_notes() -> None:
    sheet = _sheet()
    _box(sheet, 'picture', (50, 100, 750, 400), type='CHART')
    note = _box(sheet, 'text', (50, 405, 750, 420), 'Note: data as of 12 May')
    source = _box(sheet, 'list_item', (50, 425, 750, 440), '• Source: Bloomberg')
    body = _box(sheet, 'text', (50, 600, 750, 700), 'Note: rates rose')  # far from any chart

    assert _twice(notes_to_footnotes, sheet) == 2
    assert [box.label for box in (note, source, body)] == ['footnote', 'footnote', 'text']


def test_tight_text_fits_a_box_to_its_visible_characters(monkeypatch) -> None:
    sheet = _sheet()
    sheet = replace(sheet, text=SimpleNamespace(sx=1.0))
    monkeypatch.setattr(revisions, '_visible', lambda text: [(50, 100, 60, 112), (62, 100, 300, 112)])
    loose = _box(sheet, 'text', (40, 90, 400, 140), 'Body')
    snug = _box(sheet, 'caption', (48, 98, 302, 114), 'Body')
    chart = _box(sheet, 'picture', (40, 90, 400, 140), type='CHART')

    assert _twice(tight_text, sheet) == 1
    assert (loose.rect, snug.rect, chart.rect) == ((49, 99, 301, 113), (48, 98, 302, 114), (40, 90, 400, 140))


def test_page_footnotes_link_a_chart_packs_one_note_to_every_chart() -> None:
    sheet = _sheet()
    charts = [_box(sheet, 'picture', (x, 100, x + 340, 400), type='CHART') for x in (50, 410)]
    own = _box(sheet, 'footnote', (410, 405, 750, 420), 'Note: annual')
    table = _box(sheet, 'table', (50, 450, 750, 800))
    note = _box(sheet, 'footnote', (50, 900, 750, 920), 'Source: Barclays Research')
    _line(sheet, 'to_footnote', charts[1], own)

    assert _twice(page_footnotes, sheet) == 2
    assert [_link(boxes) for boxes in _lines(sheet, 'to_footnote')] == [
        (charts[1], own),
        (charts[0], note),
        (table, note),
    ]


def test_page_footnotes_leave_a_page_with_text_alone() -> None:
    sheet = _sheet()
    _box(sheet, 'text', (50, 50, 750, 90), 'Body')
    _box(sheet, 'picture', (50, 100, 750, 400), type='CHART')
    _box(sheet, 'footnote', (50, 900, 750, 920), '1 As of May')

    assert _twice(page_footnotes, sheet) == 0


def test_page_footnotes_link_a_source_under_the_commentary_to_every_chart() -> None:
    sheet = _sheet()  # State Street: charts left, commentary right, one source at the page bottom
    charts = [_box(sheet, 'picture', (50, y, 450, y + 300), type='CHART') for y in (100, 450)]
    _box(sheet, 'text', (500, 100, 750, 740), 'Weekly Insights')
    note = _box(sheet, 'footnote', (500, 760, 750, 775), 'Source: State Street Global Markets')
    _box(sheet, 'page_footer', (50, 950, 300, 970), 'Information Classification General', layer='FURNITURE')

    assert _twice(page_footnotes, sheet) == 2
    assert [_link(boxes) for boxes in _lines(sheet, 'to_footnote')] == [(chart, note) for chart in charts]


def test_page_footnotes_leave_a_source_under_its_own_chart_alone() -> None:
    sheet = _sheet()
    _box(sheet, 'picture', (50, 100, 750, 400), type='CHART')
    _box(sheet, 'text', (50, 450, 750, 600), 'Body')
    _box(sheet, 'picture', (50, 620, 750, 880), type='CHART')
    _box(sheet, 'footnote', (50, 900, 750, 920), 'Source: X')

    assert _twice(page_footnotes, sheet) == 0


def test_figure_links_reach_tables_stacked_past_a_tables_own_footnote() -> None:
    sheet = _sheet()
    caption = _box(sheet, 'caption', (50, 100, 750, 120), 'Figure 14: Yield pick-up')
    tables = [_box(sheet, 'table', (50, y, 750, y + 100)) for y in (130, 260, 380)]
    _box(sheet, 'footnote', (50, 235, 200, 250), '^ Pickup relative to Germany')

    _twice(figure_links, sheet)
    assert {_link(boxes) for boxes in _lines(sheet, 'to_caption')} == {(table, caption) for table in tables}


def test_figure_links_stop_at_a_source_line_over_the_next_chart() -> None:
    sheet = _sheet()  # BNP: a column of charts, each with its own source, under one chart's title
    caption = _box(sheet, 'caption', (50, 100, 400, 120), 'FX Positioning Tracker')
    first = _box(sheet, 'picture', (50, 130, 750, 300), type='CHART')
    note = _box(sheet, 'footnote', (50, 310, 300, 325), 'Source: BNP Paribas')
    second = _box(sheet, 'picture', (50, 340, 750, 500), type='CHART')
    _box(sheet, 'footnote', (50, 510, 300, 525), 'Source: BNP Paribas')

    _twice(figure_links, sheet)
    assert {_link(boxes) for boxes in _lines(sheet, 'to_caption')} == {(first, caption)}
    assert (first, note) in {_link(boxes) for boxes in _lines(sheet, 'to_footnote')}
    assert all(_link(boxes)[0] is not second for boxes in _lines(sheet, 'to_caption'))


def test_paragraphs_do_not_read_a_paragraph_over_the_header_above_it() -> None:
    sheet = _sheet()
    upper = _box(sheet, 'text', (50, 100, 380, 400), 'Body')
    header = _box(sheet, 'section_header', (50, 420, 380, 440), 'Copper vs. Aluminium')
    lower = _box(sheet, 'text', (50, 460, 380, 700), 'Body')  # 60 apart: under STACK_GAP of either height
    _line(sheet, 'reading_order', upper, header, lower)

    assert _twice(paragraphs, sheet) == 0
    assert _lines(sheet, 'reading_order') == [[upper, header, lower]]


def test_reading_order_orphans_go_after_the_box_above_in_their_column() -> None:
    sheet = _sheet()
    header = _box(sheet, 'page_header', (50, 20, 750, 40), 'Global Research')
    left = [_box(sheet, 'text', (50, y, 380, y + 100), 'Body') for y in (100, 400)]
    right = _box(sheet, 'text', (420, 100, 750, 500), 'Body')
    chart = _box(sheet, 'picture', (50, 220, 380, 380), type='CHART')  # hand-added between the left paragraphs
    _box(sheet, 'page_footer', (10, 200, 30, 800), 'For the exclusive use of jane@bank.com', layer='FURNITURE')
    _line(sheet, 'reading_order', header, *left, right)

    assert _twice(reading_order_orphans, sheet) == 1
    assert _lines(sheet, 'reading_order') == [[header, left[0], chart, left[1], right]]


def test_chart_tables_cut_a_picture_back_off_the_table_under_its_charts() -> None:
    sheet = _sheet()
    picture = _box(sheet, 'picture', (50, 100, 750, 600), type='CHART')  # three charts and the table under them
    table = _box(sheet, 'table', (50, 300, 750, 580))
    _line(sheet, 'reading_order', picture, table)

    assert _twice(chart_tables, sheet) == 1
    assert (picture.rect, table.rect) == ((50, 100, 750, 298), (50, 300, 750, 580))
    assert _lines(sheet, 'reading_order') == [[picture, table]]


def test_split_charts_cuts_a_grid_of_charts_but_not_a_chart_from_its_title(tmp_path: Path) -> None:
    grid = [(100, 100, 250, 250), (300, 100, 450, 250), (100, 300, 250, 450), (300, 300, 450, 450)]
    titled = [(100, 600, 300, 610), (100, 640, 300, 800)]  # a title well above its chart
    pie = [(500, 600, 700, 800), *((730, y, 800, y + 10) for y in range(620, 780, 20))]  # and a pie with its legend
    sheet = _sheet(_image(tmp_path, *grid, *titled, *pie))
    four = _box(sheet, 'picture', (90, 90, 460, 460), type='CHART')
    one = _box(sheet, 'picture', (90, 590, 310, 810), type='CHART')
    legended = _box(sheet, 'picture', (490, 590, 810, 810), type='CHART')

    assert _twice(split_charts, sheet) == 1
    assert [box.rect for box in sheet.page.boxes if box not in (one, legended)] == [
        (x0, y0, x1 + 1, y1 + 1) for x0, y0, x1, y1 in grid
    ]
    assert four not in sheet.page.boxes and {one, legended} <= set(sheet.page.boxes)


def _text(monkeypatch, sheet: Sheet, *rows: tuple[Rect, str, float]) -> Sheet:
    """The sheet with a text layer of these lines (rectangle, text, bold share)."""
    found = [Row(*row) for row in rows]

    def inside(text, rect: Rect) -> tuple[Row, ...]:
        x0, y0, x1, y1 = rect
        return tuple(
            r for r in found if x0 <= (r.rect[0] + r.rect[2]) / 2 <= x1 and y0 <= (r.rect[1] + r.rect[3]) / 2 <= y1
        )

    monkeypatch.setattr(revisions, '_rows', inside)
    return replace(sheet, text=SimpleNamespace(sx=1.0))


def test_split_authors_gives_each_author_a_box(monkeypatch) -> None:
    sheet = _text(
        monkeypatch,
        _sheet(),
        ((50, 20, 250, 34), 'Jane Doe AC (1-212) 834-0000', 0.0),
        ((50, 38, 250, 52), 'jane.doe@bank.com', 0.0),
        ((50, 56, 250, 70), 'Bank Securities LLC', 0.0),
        ((50, 78, 250, 92), 'John Roe (1-212) 834-0001', 0.0),
        ((50, 96, 250, 110), 'john.roe@bank.com', 0.0),
        ((50, 114, 250, 128), 'Bank Securities LLC', 0.0),
    )
    block = _box(sheet, 'page_header', (48, 18, 252, 130), 'Jane Doe jane.doe@bank.com John Roe john.roe@bank.com')
    body = _box(sheet, 'text', (50, 300, 700, 400), 'Body')
    _line(sheet, 'reading_order', block, body)

    assert _twice(split_authors, sheet) == 1
    jane, john = sheet.page.boxes[:2]
    assert (jane.label, jane.rect, john.rect) == ('page_header', (49, 19, 251, 71), (49, 77, 251, 129))
    assert _lines(sheet, 'reading_order') == [[jane, john, body]]


def test_split_blocks_cut_notes_at_their_markers_and_footers_at_paragraphs(monkeypatch) -> None:
    sheet = _text(
        monkeypatch,
        _sheet(),
        ((50, 600, 500, 610), '© 2025 Bank Inc. No redistribution', 0.0),
        ((50, 612, 300, 622), 'Source: Bank Research', 0.0),
        ((50, 900, 700, 910), 'See page 9 for analyst certification', 0.0),
        ((50, 912, 700, 922), 'and important disclosures.', 0.0),
        ((50, 940, 300, 950), 'Completed: 1 May 2026', 0.0),
    )
    chart = _box(sheet, 'picture', (50, 300, 500, 590), type='CHART')
    notes = _box(sheet, 'footnote', (49, 599, 501, 623), '© 2025 Bank Inc. No redistribution Source: Bank Research')
    footer = _box(sheet, 'page_footer', (49, 899, 701, 951), 'See page 9 ... Completed: 1 May 2026', 'FURNITURE')
    _line(sheet, 'reading_order', chart, notes, footer)
    _line(sheet, 'to_footnote', chart, notes)

    assert _twice(split_blocks, sheet) == 2
    copyright, source, disclosure, completed = sheet.page.boxes[1:]
    assert (copyright.text, source.text) == ('© 2025 Bank Inc. No redistribution', 'Source: Bank Research')
    assert (disclosure.rect, completed.rect) == ((49, 899, 701, 923), (49, 939, 301, 951))
    assert _lines(sheet, 'reading_order') == [[chart, copyright, source, disclosure, completed]]
    assert sorted(boxes[1].text for boxes in _lines(sheet, 'to_footnote')) == sorted([copyright.text, source.text])


def test_text_marks_make_marks_with_words_page_headers() -> None:
    sheet = _sheet()
    word = _box(sheet, 'picture', (50, 20, 200, 50), 'J P M O R G A N', 'FURNITURE', 'LOGO')
    emblem = _box(sheet, 'picture', (600, 20, 650, 50), 'M', 'FURNITURE', 'LOGO')
    badge = _box(sheet, 'picture', (600, 300, 700, 350), 'Idea', 'FURNITURE', 'LOGO')  # level with the body
    _box(sheet, 'text', (50, 100, 550, 900), 'Body')

    assert _twice(text_marks, sheet) == 1
    assert (word.label, word.layer, _attribute(word, 'type')) == ('page_header', 'FURNITURE', None)
    assert (emblem.label, badge.label) == ('picture', 'picture')


def test_photos_are_typed_other(tmp_path: Path) -> None:
    from PIL import Image

    image = Image.new('L', (800, 1000), 255)
    image.paste(Image.linear_gradient('L').resize((100, 100)), (50, 50))  # a photo: every grey
    image.save(tmp_path / 'page.png')
    sheet = _sheet(tmp_path / 'page.png')
    photo = _box(sheet, 'picture', (50, 50, 150, 150), layer='FURNITURE', type='LOGO')
    logo = _box(sheet, 'picture', (400, 50, 500, 150), layer='FURNITURE', type='LOGO')  # blank: one grey

    assert _twice(photos, sheet) == 1
    assert (_attribute(photo, 'type'), _attribute(logo, 'type')) == ('OTHER', 'LOGO')


def test_bar_titles_caption_a_chart_with_no_caption_of_its_own() -> None:
    sheet = _sheet()
    bar = _box(sheet, 'section_header', (50, 100, 300, 115), 'Eurozone')
    chart = _box(sheet, 'picture', (50, 120, 380, 300), type='CHART')
    caption = _box(sheet, 'caption', (420, 100, 750, 115), 'Figure 1: Spreads')
    heading = _box(sheet, 'section_header', (420, 120, 750, 135), 'Spreads')
    other = _box(sheet, 'picture', (420, 140, 750, 300), type='CHART')
    _line(sheet, 'to_caption', other, caption)  # the chart has its caption

    assert _twice(bar_titles, sheet) == 1
    assert (bar.label, heading.label) == ('caption', 'section_header')
    assert _lines(sheet, 'to_caption') == [[other, caption], [chart, bar]]


def test_caption_subtitles_cut_a_plain_subtitle_out_of_a_bold_caption(monkeypatch, tmp_path: Path) -> None:
    from PIL import Image, ImageDraw

    image = Image.new('RGB', (800, 1000), 'white')
    ImageDraw.Draw(image).rectangle((30, 598, 38, 628), fill=(20, 60, 200))  # BofA's blue bar beside a caption
    image.save(tmp_path / 'page.png')
    sheet = _text(
        monkeypatch,
        _sheet(tmp_path / 'page.png'),
        ((50, 100, 600, 112), 'Exhibit 1: Large banks could see downside', 1.0),
        ((50, 114, 500, 126), 'EPS impact from a +120bp increase', 0.0),
        ((50, 400, 600, 412), 'Exhibit 2: Bold title', 1.0),
        ((50, 414, 600, 426), 'wrapping onto a second bold line', 0.95),
        ((50, 600, 600, 612), 'Exhibit 3: Inflation dynamics', 1.0),
        ((50, 614, 500, 626), 'PCE inflation measures', 0.0),
    )
    caption = _box(sheet, 'caption', (49, 99, 601, 127), 'Exhibit 1: Large banks could see downside EPS impact')
    chart = _box(sheet, 'picture', (50, 130, 600, 380), type='CHART')
    whole = _box(sheet, 'caption', (49, 399, 601, 427), 'Exhibit 2: Bold title wrapping onto a second bold line')
    barred = _box(sheet, 'caption', (49, 599, 601, 627), 'Exhibit 3: Inflation dynamics PCE inflation measures')
    _line(sheet, 'reading_order', caption, chart, whole)
    _line(sheet, 'to_caption', chart, caption)

    assert _twice(caption_subtitles, sheet) == 1
    title, subtitle = sheet.page.boxes[:2]
    assert (title.text, subtitle.text, subtitle.label) == (
        'Exhibit 1: Large banks could see downside',
        'EPS impact from a +120bp increase',
        'caption',
    )
    assert sorted(boxes[1].text for boxes in _lines(sheet, 'to_caption')) == [subtitle.text, title.text]
    assert whole in sheet.page.boxes and barred in sheet.page.boxes


def test_list_items_number_paragraphs_and_take_in_their_continuations() -> None:
    sheet = _sheet()
    numbered = _box(sheet, 'text', (60, 100, 700, 140), '1) Margins expand as costs fall')
    item = _box(sheet, 'list_item', (60, 200, 700, 240), '• Rates: we stay long')
    more = _box(sheet, 'text', (75, 250, 700, 290), 'We also add a steepener.')  # indented under it
    after = _box(sheet, 'text', (40, 300, 700, 340), 'Turning to FX, ...')  # back at the margin
    _line(sheet, 'reading_order', numbered, item, more, after)

    assert _twice(list_items, sheet) == 2
    assert (numbered.label, item.rect, item.text) == (
        'list_item',
        (60, 200, 700, 290),
        '• Rates: we stay long We also add a steepener.',
    )
    assert sheet.page.boxes == [numbered, item, after]
    assert _lines(sheet, 'reading_order') == [[numbered, item, after]]


def test_lead_ins_make_lead_in_lines_and_dated_headings_section_headers() -> None:
    sheet = _sheet()
    lead = _box(sheet, 'text', (50, 100, 300, 115), 'Key findings:')
    day = _box(sheet, 'text', (50, 200, 300, 215), 'Thursday 21 May')
    _box(sheet, 'section_header', (50, 300, 300, 315), 'Monday 18 May')
    body = _box(sheet, 'text', (50, 400, 700, 500), 'Markets rallied on Monday 18 May.')

    assert _twice(lead_ins, sheet) == 2
    assert (lead.label, day.label, body.label) == ('section_header', 'section_header', 'text')


def test_furniture_order_reads_headers_first_and_footers_last() -> None:
    sheet = _sheet()
    footer = _box(sheet, 'page_footer', (50, 950, 700, 970), 'See page 9 for analyst certification', 'FURNITURE')
    body = _box(sheet, 'text', (50, 100, 500, 900), 'Body')
    side = _box(sheet, 'text', (550, 100, 750, 400), 'Jane Doe jane@bank.com')
    title = _box(sheet, 'page_header', (500, 20, 750, 35), 'Global Markets Strategy')
    logo = _box(sheet, 'picture', (50, 20, 200, 60), layer='FURNITURE', type='LOGO')
    _line(sheet, 'reading_order', footer, body, title, side, logo)

    assert _twice(furniture_order, sheet) == 1
    assert _lines(sheet, 'reading_order') == [[logo, title, body, side, footer]]


def test_furniture_zones_make_one_off_author_blocks_and_contents_lists_body() -> None:
    sheet = _sheet()
    _box(sheet, 'section_header', (50, 100, 600, 130), 'Title')
    team = _box(sheet, 'page_footer', (50, 900, 300, 960), 'Jane Doe +44 20 1234 5678 jane@bank.com', 'FURNITURE')
    contents = _box(sheet, 'document_index', (600, 20, 750, 60), 'Contents 1 Outlook 3', 'FURNITURE')
    _box(sheet, 'text', (50, 200, 550, 850), 'Body')

    assert _twice(furniture_zones, sheet) == 2
    assert [(box.label, box.layer) for box in (team, contents)] == [('text', 'BODY'), ('document_index', 'BODY')]


def test_paragraphs_keep_stacked_authors_apart_but_merge_an_entity_line(monkeypatch) -> None:
    sheet = _text(
        monkeypatch,
        _sheet(),
        ((50, 20, 250, 34), 'Jane Doe (1-212) 834-0000', 0.0),
        ((50, 38, 250, 52), 'jane.doe@bank.com', 0.0),
        ((50, 60, 250, 74), 'John Roe (1-212) 834-0001', 0.0),
        ((800, 500, 900, 512), 'Ann Poe', 0.0),
        ((800, 524, 900, 536), 'ann.poe@bank.com', 0.0),
        ((800, 545, 900, 557), 'BCI, US', 0.0),
    )
    jane = _box(sheet, 'page_header', (49, 19, 251, 53), 'Jane Doe (1-212) 834-0000 jane.doe@bank.com')
    john = _box(sheet, 'page_header', (49, 59, 251, 75), 'John Roe (1-212) 834-0001')
    ann = _box(sheet, 'text', (799, 499, 901, 537), 'Ann Poe ann.poe@bank.com')
    where = _box(sheet, 'text', (799, 544, 901, 558), 'BCI, US')

    assert _twice(paragraphs, sheet) == 1
    assert sheet.page.boxes == [jane, john, ann]
    assert (ann.rect, ann.text) == ((799, 499, 901, 558), 'Ann Poe ann.poe@bank.com BCI, US')
    assert where not in sheet.page.boxes


def test_reading_order_last_puts_the_reading_order_line_after_the_links() -> None:
    sheet = _sheet()
    caption = _box(sheet, 'caption', (50, 100, 700, 115), 'Figure 1: Spreads')
    chart = _box(sheet, 'picture', (50, 120, 700, 400), type='CHART')
    _line(sheet, 'reading_order', caption, chart)
    _line(sheet, 'to_caption', chart, caption)  # drawn after it, as figure-links does

    assert _twice(reading_order_last, sheet) == 1
    assert [line.get('label') for line in sheet.page.image.findall('polyline')] == ['to_caption', 'reading_order']


def test_page_one_relabels_the_listed_boxes_and_cuts_a_kicker_off_its_title(monkeypatch) -> None:
    sheet = _text(
        monkeypatch, _sheet(), ((50, 100, 300, 110), 'WEEKLY KICKSTART', 0.0), ((50, 130, 250, 160), 'Quality', 0.0)
    )
    series = _box(sheet, 'section_header', (50, 20, 300, 40), 'FX Markets Weekly')
    title = _box(sheet, 'text', (50, 50, 300, 70), 'Heavy metal')
    both = _box(sheet, 'section_header', (50, 100, 300, 160), 'WEEKLY KICKSTART Quality')
    _line(sheet, 'reading_order', series, title, both)
    fixes = [(100, 30, 'section_header', 'text'), (100, 60, 'text', 'section_header')]
    monkeypatch.setitem(revisions.PAGE_ONE, 'ab', [*fixes, (100, 120, 'section_header', 'text+section_header')])

    assert _twice(page_one, sheet) == 3
    assert (series.label, title.label) == ('text', 'section_header')
    assert [(b.label, b.text) for b in _lines(sheet, 'reading_order')[0][2:]] == [
        ('text', 'WEEKLY KICKSTART'),
        ('section_header', 'Quality'),
    ]
    assert page_one(_sheet(page=2), [sheet, _sheet(page=2)]) == Counter()
