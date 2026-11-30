from __future__ import annotations

from xml.etree import ElementTree

from annotation.corrections import (
    SOURCE,
    Box,
    Page,
    TextPage,
    absorb_axis_labels,
    add_chart_text,
    add_reading_order,
    classify_pictures,
    cut_out,
    drop_cell_boxes,
    link,
    mark_signatures,
    missing_captions,
    relabel,
    todo_list,
    trim_containers,
)

HEIGHT = 1000.0


def _page(*boxes: tuple[str, tuple[float, float, float, float], str], name: str = 'doc_ab_page_000001.png') -> Page:
    """A CVAT image holding ``boxes`` as (label, (x0, y0, x1, y1), text), in Docling's order."""
    image = ElementTree.Element('image', name=name, width='800', height=str(HEIGHT))
    page = Page(image, [])
    for z, (label, rect, text) in enumerate(boxes):
        box = Box(ElementTree.SubElement(image, 'box', label=label, z_order=str(z)), text)
        box.rect = rect
        page.boxes.append(box)
    return page


def _links(page: Page, label: str) -> list[tuple[str, str]]:
    """(from, to) labels of each ``label`` polyline, by the box each end lands on."""

    def at(point: str) -> str:
        x, y = map(float, point.split(','))
        hits = [b for b in page.boxes if b.rect[0] <= x <= b.rect[2] and b.rect[1] <= y <= b.rect[3]]
        return min(hits, key=lambda b: (b.rect[2] - b.rect[0]) * (b.rect[3] - b.rect[1])).text

    lines = [line.get('points', '').split(';') for line in page.image.iter('polyline') if line.get('label') == label]
    return [(at(points[0]), at(points[-1])) for points in lines]


def test_relabel_moves_furniture_and_names_captions_and_sources() -> None:
    page = _page(
        ('page_header', (50, 10, 300, 30), 'Weekly'),
        ('picture', (600, 10, 700, 60), ''),  # a logo in the top margin
        ('section_header', (50, 100, 700, 120), 'Figure 3: Prices rose'),
        ('text', (50, 130, 700, 150), 'Figure 3 shows that prices rose'),  # a reference, not a caption
        ('picture', (50, 160, 700, 500), ''),
        ('text', (50, 505, 700, 520), 'Source: Haver'),
        ('page_footer', (50, 950, 700, 970), 'Page 2'),
    )
    relabel(page)
    assert [(b.label, b.layer) for b in page.boxes] == [
        ('page_header', 'FURNITURE'),
        ('picture', 'FURNITURE'),
        ('caption', 'BODY'),
        ('text', 'BODY'),
        ('picture', 'BODY'),
        ('footnote', 'BODY'),
        ('page_footer', 'FURNITURE'),
    ]


def test_link_joins_captions_above_and_notes_below_to_their_chart() -> None:
    page = _page(
        ('caption', (50, 100, 380, 120), 'left caption'),
        ('caption', (420, 100, 750, 120), 'right caption'),
        ('picture', (50, 130, 380, 400), 'left chart'),
        ('picture', (420, 130, 750, 400), 'right chart'),
        ('text', (50, 405, 380, 420), '© 2026 Bank. No redistribution'),
        ('footnote', (50, 425, 380, 440), 'left source'),
        ('text', (420, 405, 750, 420), 'Note: rhs inverted. Source: Haver'),
        ('text', (50, 500, 750, 600), 'Body text after the charts.'),
    )
    link(page)
    assert sorted(_links(page, 'to_caption')) == [('left chart', 'left caption'), ('right chart', 'right caption')]
    assert set(_links(page, 'to_footnote')) == {
        ('left chart', '© 2026 Bank. No redistribution'),
        ('left chart', 'left source'),
        ('right chart', 'Note: rhs inverted. Source: Haver'),
    }
    assert page.boxes[-1].label == 'text'  # body text is not a note


def test_a_chart_boxed_over_its_caption_is_trimmed_off_it_and_linked() -> None:
    page = _page(('picture', (50, 100, 700, 500), 'chart'), ('caption', (50, 105, 700, 125), 'caption'))
    trim_containers(page)
    assert page.boxes[0].rect == (50, 127, 700, 500)
    link(page)
    assert _links(page, 'to_caption') == [('chart', 'caption')]


def test_a_source_line_inside_the_bottom_of_a_chart_is_cut_out_as_a_footnote() -> None:
    page = _page(('picture', (50, 100, 700, 500), 'Source: Haver 1 2 3'))
    text = TextPage(None, 0, 1, 1)
    chart = [(c, (100 + 10 * i, 200, 108 + 10 * i, 210)) for i, c in enumerate('123')]
    source = [(c, (60 + 8 * i, 480, 66 + 8 * i, 492)) for i, c in enumerate('Source: Haver')]
    text.__dict__['chars'] = source + chart  # the text layer may list the source first
    assert cut_out(page, SOURCE, 'footnote', text)
    assert [(b.label, b.rect) for b in page.boxes] == [
        ('picture', (50, 100, 700, 478)),
        ('footnote', (60, 480, 162, 492)),
    ]
    assert not cut_out(page, SOURCE, 'footnote', text)  # done once only


def test_missing_captions_are_the_gaps_in_each_documents_numbering() -> None:
    page = _page(('caption', (0, 0, 10, 10), 'Figure 1: A'), ('caption', (0, 20, 10, 30), 'Figure 4. D'))
    assert missing_captions([page]) == [('ab', 'figure', 2), ('ab', 'figure', 3)]


def test_the_reading_order_line_lands_on_every_box_in_order() -> None:
    page = _page(
        ('text', (50, 100, 700, 150), 'first'),
        ('table', (50, 200, 700, 500), 'table'),
        ('text', (60, 210, 300, 240), 'cell'),  # inside the table: the line must find the table outside it
        ('text', (50, 600, 700, 650), 'last'),
    )
    add_reading_order(page)
    (line,) = page.image.iter('polyline')
    landed = []
    for point in line.get('points', '').split(';'):
        x, y = map(float, point.split(','))
        hits = [b for b in page.boxes if b.rect[0] - 5 <= x <= b.rect[2] + 5 and b.rect[1] - 5 <= y <= b.rect[3] + 5]
        landed.append(min(hits, key=lambda b: (b.rect[2] - b.rect[0]) * (b.rect[3] - b.rect[1])).text)
    assert landed == ['first', 'table', 'cell', 'last']


def test_a_subtitle_between_a_caption_and_its_chart_becomes_a_caption_of_the_chart() -> None:
    page = _page(
        ('caption', (50, 100, 700, 120), 'Figure 2: Payrolls'),
        ('text', (50, 122, 400, 138), "Change, SA, 000's"),
        ('picture', (50, 140, 700, 400), 'chart'),
    )
    link(page)
    assert page.boxes[1].label == 'caption'
    assert set(_links(page, 'to_caption')) == {('chart', 'Figure 2: Payrolls'), ('chart', "Change, SA, 000's")}


def test_unmarked_notes_above_a_source_line_are_footnotes_but_a_paragraph_is_not() -> None:
    page = _page(
        ('picture', (50, 100, 700, 400), 'chart'),
        ('text', (50, 405, 700, 420), 'Dashed line indicates consensus'),
        ('text', (50, 425, 700, 440), 'Source: Bloomberg'),
        ('text', (50, 450, 700, 470), 'A short line after the source'),  # no note follows it: body text
        ('picture', (50, 600, 700, 900), 'second chart'),
        ('text', (50, 905, 700, 980), 'A paragraph of body text that runs over several lines.'),
        ('text', (50, 982, 700, 995), 'Source: Haver'),
    )
    link(page)
    assert [box.label for box in page.boxes] == ['picture', 'footnote', 'footnote', 'text', 'picture', 'text', 'text']
    assert set(_links(page, 'to_footnote')) == {
        ('chart', 'Dashed line indicates consensus'),
        ('chart', 'Source: Bloomberg'),
    }


def test_a_row_of_axis_labels_under_a_chart_is_merged_into_it() -> None:
    page = _page(
        ('picture', (50, 100, 700, 400), 'chart'),
        ('caption', (40, 402, 710, 415), '2012 2013 2014 2015 2016'),
        ('text', (50, 420, 700, 435), 'Source: Haver'),
        ('text', (50, 500, 700, 515), 'Growth was 2.5% in 2024 and 2.1% in 2025.'),
    )
    absorb_axis_labels(page)
    assert (page.boxes[0].text, page.boxes[0].rect) == ('chart', (40, 100, 710, 415))
    assert [box.text for box in page.boxes[1:]] == ['Source: Haver', 'Growth was 2.5% in 2024 and 2.1% in 2025.']
    assert len(page.image.findall('box')) == 3


def _reading_order(page: Page) -> list[str]:
    """The text of each box the reading-order line lands on, in order."""
    (line,) = [line for line in page.image.iter('polyline') if line.get('label') == 'reading_order']
    landed = []
    for point in line.get('points', '').split(';'):
        x, y = map(float, point.split(','))
        hits = [b for b in page.boxes if b.rect[0] - 5 <= x <= b.rect[2] + 5 and b.rect[1] - 5 <= y <= b.rect[3] + 5]
        landed.append(min(hits, key=lambda b: (b.rect[2] - b.rect[0]) * (b.rect[3] - b.rect[1])).text)
    return landed


def test_an_author_block_in_the_side_column_is_furniture_read_after_the_body() -> None:
    page = _page(
        ('page_header', (50, 10, 300, 30), 'header'),
        ('text', (50, 100, 500, 300), 'A long first paragraph of the report, ' * 6),
        ('picture', (560, 100, 700, 130), 'logo'),
        ('section_header', (560, 140, 750, 160), 'Jane Doe, CFA'),
        ('list_item', (560, 162, 750, 200), 'jane.doe@bank.com +1-212-555 1234'),
        ('text', (50, 320, 500, 520), 'A long second paragraph of the report, ' * 6),
        ('page_footer', (50, 960, 300, 980), 'footer'),
    )
    relabel(page)
    mark_signatures(page)
    assert [(b.label, b.layer) for b in page.boxes[2:5]] == [
        ('picture', 'FURNITURE'),
        ('text', 'FURNITURE'),  # a name is not a section header
        ('text', 'FURNITURE'),
    ]
    assert page.boxes[1].layer == page.boxes[5].layer == 'BODY'
    add_reading_order(page)
    assert _reading_order(page) == [
        'header',
        page.boxes[1].text,
        page.boxes[5].text,
        'logo',
        'Jane Doe, CFA',
        'jane.doe@bank.com +1-212-555 1234',
        'footer',
    ]


def test_side_notes_are_read_beside_their_paragraph_and_figures_by_caption_number() -> None:
    page = _page(
        ('text', (50, 100, 500, 200), 'paragraph one'),
        ('text', (530, 100, 700, 150), 'side note one'),  # a narrow column of notes
        ('text', (50, 220, 500, 320), 'paragraph two'),
        ('text', (530, 220, 700, 270), 'side note two'),
        ('caption', (420, 400, 750, 415), 'Figure 1: Right'),  # figure 1 sits on the right
        ('picture', (420, 420, 750, 600), 'right chart'),
        ('footnote', (420, 605, 750, 620), 'Source: right'),
        ('caption', (50, 400, 380, 415), 'Figure 2: Left'),
        ('picture', (50, 420, 380, 600), 'left chart'),
        ('footnote', (50, 605, 380, 620), 'Source: left'),
    )
    link(page)
    add_reading_order(page)
    assert _reading_order(page) == [
        'paragraph one',
        'side note one',
        'paragraph two',
        'side note two',
        'Figure 1: Right',
        'right chart',
        'Source: right',
        'Figure 2: Left',
        'left chart',
        'Source: left',
    ]


def test_columns_of_like_width_are_read_one_after_the_other() -> None:
    page = _page(
        ('section_header', (50, 50, 750, 80), 'title'),
        ('text', (50, 100, 380, 200), 'left one'),
        ('text', (420, 100, 750, 200), 'right one'),
        ('text', (50, 220, 380, 320), 'left two'),
        ('text', (420, 220, 750, 320), 'right two'),
    )
    add_reading_order(page)
    assert _reading_order(page) == ['title', 'left one', 'left two', 'right one', 'right two']


def test_pictures_are_typed_and_body_pictures_that_are_not_charts_are_flagged() -> None:
    page = _page(
        ('picture', (50, 10, 200, 60), ''),  # a logo in the margin
        ('picture', (50, 200, 700, 500), '0 5 10 15 2020 2021 2022'),
        ('picture', (50, 600, 700, 900), ''),  # no axis numbers, and no page image to look at
    )
    relabel(page)
    flags = classify_pictures(page)
    types = [box.element.find("attribute[@name='type']").text for box in page.boxes]  # type: ignore[union-attr]
    assert types == ['LOGO', 'CHART', 'OTHER']
    assert len(flags) == 1 and 'marked OTHER' in flags[0]


def test_text_boxes_inside_a_table_are_dropped() -> None:
    page = _page(
        ('table', (50, 100, 700, 400), 'table'),
        ('text', (60, 110, 200, 130), 'cell'),
        ('caption', (60, 380, 300, 395), 'Source: kept for trimming'),
        ('text', (50, 450, 700, 500), 'body'),
    )
    drop_cell_boxes(page)
    assert [box.text for box in page.boxes] == ['table', 'Source: kept for trimming', 'body']
    assert len(page.image.findall('box')) == 3


def test_a_grid_of_figures_is_read_in_caption_order() -> None:
    boxes = []
    for number, (x, y) in enumerate([(50, 100), (420, 100), (50, 500), (420, 500)], 1):
        boxes += [
            ('caption', (x, y, x + 330, y + 15), f'Figure {number}: chart {number}'),
            ('picture', (x, y + 20, x + 330, y + 300), f'chart {number}'),
        ]
    page = _page(*boxes)
    link(page)
    add_reading_order(page)
    assert _reading_order(page)[::2] == [f'Figure {n}: chart {n}' for n in (1, 2, 3, 4)]


class _TextLayer:
    """A stand-in for pypdfium2's text page: text only inside the given rectangles (PDF points, y upwards)."""

    def __init__(self, *areas: tuple[float, float, float, float, str]) -> None:
        self.areas = areas

    def get_text_bounded(self, left: float, bottom: float, right: float, top: float) -> str:
        found = [t for x0, y0, x1, y1, t in self.areas if left <= x0 and x1 <= right and bottom <= y0 and y1 <= top]
        return ' '.join(found)


def test_a_chart_with_text_gets_a_text_box_inside_it_that_stays_off_the_reading_order() -> None:
    page = _page(
        ('caption', (50, 80, 700, 95), 'Figure 1: Payrolls'),
        ('picture', (50, 100, 700, 400), 'chart'),
        ('caption', (50, 480, 700, 495), 'Figure 2: Prices'),
        ('picture', (50, 500, 700, 800), 'image chart'),  # an image: no text layer inside it
    )
    # page height 1000 at 1 pixel per point: the axis labels sit inside the first chart only
    text_page = TextPage(_TextLayer((100, 650, 300, 660, '0 5 10 2020 2021')), HEIGHT, 1, 1)
    add_chart_text(page, text_page)
    link(page)
    add_reading_order(page)
    assert [(box.label, box.text) for box in page.boxes][2] == ('text', '0 5 10 2020 2021')
    assert page.boxes[2].rect == (60, 110, 690, 390)
    assert '0 5 10 2020 2021' not in _reading_order(page)
    assert set(_links(page, 'to_caption')) == {('chart', 'Figure 1: Payrolls'), ('image chart', 'Figure 2: Prices')}


def test_the_todo_list_names_the_cvat_task_and_frame_of_each_item(tmp_path) -> None:
    from annotation.cvat import frames

    tasks = tmp_path / 'cvat_tasks'
    for folder, images in (
        ('task_00', ['doc_bb_page_000001.png', 'doc_bb_page_000002.png']),
        ('task_01', ['doc_aa_page_000001.png']),
    ):
        (tasks / folder).mkdir(parents=True)
        for image in images:
            (tasks / folder / image).touch()
    where = frames(tmp_path, per_task=2)  # one CVAT task, its pages in file-name order
    assert where['doc_aa_page_000001.png'] == ('task_00-task_01', 'task_01', 0)
    assert where['doc_bb_page_000002.png'] == ('task_00-task_01', 'task_00', 2)
    todo = [('doc_bb_page_000002.png', 'check the picture'), ('doc_bb', 'figure 3 not found'), ('doc_zz', 'gone')]
    assert todo_list(todo, where).splitlines() == [
        'task_00-task_01  frames 1-2  (task_00, doc_bb): figure 3 not found',
        'task_00-task_01  frame 2  (task_00, doc_bb page 2): check the picture',
        'doc_zz: gone',
    ]
