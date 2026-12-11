from __future__ import annotations

import json
import zipfile
from pathlib import Path
from xml.etree import ElementTree

import pytest
from docling_core.types.doc import BoundingBox, DocItemLabel, DoclingDocument, ProvenanceItem, Size

import annotation.cvat as cvat_module
from annotation import Workspace, collect, load_gold, prepare
from parsing.core import serialize


def test_docling_eval_cli_stubs_the_modules_docling_ibm_models_4_removed(monkeypatch) -> None:
    import sys

    from annotation.docling_eval_cli import REMOVED, _stub_removed_modules

    monkeypatch.setattr(sys, 'modules', dict(sys.modules))  # the stubs leave with the test
    _stub_removed_modules()
    from docling_ibm_models.layoutmodel.labels import LayoutLabels  # what docling-eval imports at start

    for path in REMOVED:
        assert path in sys.modules
    with pytest.raises(RuntimeError, match='docling-ibm-models < 4'):
        LayoutLabels()  # fails only when used


def test_tasks_lists_each_cvat_tasks_split(tmp_path: Path, capsys) -> None:
    from annotation.cli import main
    from evaluation import split

    source, truncated = 'ab' * 32, 'cd' * 32  # SHA-256 of the original and of the truncated copy
    workspace = Workspace(tmp_path)
    workspace.documents_file.write_text(
        json.dumps({source: _documents()['source-hash'] | {'truncated_hash': truncated}})
    )
    task = workspace.cvat / 'cvat_tasks' / 'task_00'
    task.mkdir(parents=True)
    for page in (1, 2):
        (task / f'doc_{truncated}_page_{page:06}.png').write_bytes(b'')
    assert main(['tasks', str(tmp_path)]) == 0
    assert capsys.readouterr().out.split() == ['task_00', split(source), '2', 'pages', 'from', '1', 'documents']


def _documents(pages: list[int] | None = None) -> dict[str, dict]:
    """A dataset's documents.json with one document, as `pipeline dataset` writes it."""
    entry = {
        'source': 'bnp/note.pdf',
        'pages': pages or [1, 2],
        'skipped': [3],
        'stratum': {'length': 'short', 'density': 'typical', 'imagery': 'text'},
        'truncated_hash': 'truncated-hash',
    }
    return {'source-hash': entry}


def test_prepare_needs_a_dataset_and_runs_docling_eval_in_order(tmp_path: Path, monkeypatch) -> None:
    workspace = Workspace(tmp_path / 'ws')
    outputs = {
        'PlainFiles': workspace.docling_eval / 'gt_dataset/test',
        'Docling': workspace.docling_eval / 'eval_dataset/test',
        'CVAT': workspace.gold / 'gt_dataset/test',
    }
    calls: list[list[str]] = []

    def fake_docling_eval(*args: object, gpu: str | None = None) -> None:
        calls.append([str(arg) for arg in args])
        for key, directory in outputs.items():
            if key in calls[-1] and not (key == 'PlainFiles' and calls[-1][0] == 'create-eval'):
                directory.mkdir(parents=True, exist_ok=True)
                (directory / 'shard_000000_000000.parquet').touch()
        if calls[-1][0] == 'create-cvat':  # docling-eval's label set: a default CVAT rejects, a label left out
            (workspace.cvat / 'cvat_tasks').mkdir(parents=True)
            picture_type = {
                'name': 'type',
                'input_type': 'select',
                'values': ['CHART', 'OTHER'],
                'default_value': 'main',
            }
            text = {
                'name': 'text',
                'attributes': [
                    {'name': 'content_layer', 'input_type': 'select', 'values': ['BODY'], 'default_value': 'BODY'}
                ],
            }
            (workspace.cvat / 'cvat_description.json').write_text(
                json.dumps([{'name': 'picture', 'attributes': [picture_type]}, text])
            )
            (workspace.cvat / 'cvat_tasks' / 'task_00_preannotate.xml').write_text(
                '<annotations><image><box label="text"/><box label="page_header"/></image></annotations>'
            )

    monkeypatch.setattr(cvat_module, '_docling_eval', fake_docling_eval)
    with pytest.raises(FileNotFoundError, match='pipeline dataset'):
        prepare(workspace)  # no dataset built in this folder yet
    assert calls == []

    workspace.root.mkdir()
    workspace.documents_file.write_text(json.dumps(_documents()))
    prepare(workspace)
    assert [call[0] for call in calls] == ['create-gt', 'create-eval', 'create-cvat']
    assert calls[0][calls[0].index('--dataset-source') + 1] == str(workspace.pdfs)  # the flat folder of PDFs
    assert calls[2][calls[2].index('--gt-dir') + 1] == str(outputs['Docling'])  # the folder holding the parquet
    assert calls[2][-2:] == ['--sliding-window', '1']
    labels = json.loads((workspace.cvat / 'cvat_description.json').read_text())
    assert labels[0]['attributes'][0]['default_value'] == 'OTHER'  # one of its values, so CVAT accepts it
    assert labels[2]['name'] == 'page_header' and labels[2]['attributes'] == labels[1]['attributes']  # as 'text' has

    with pytest.raises(FileNotFoundError, match='zips'):
        collect(workspace)
    workspace.zips.mkdir(parents=True)
    for task, page in (('task_00', 1), ('task_01', 2)):
        (workspace.cvat / 'cvat_tasks' / task).mkdir(parents=True)
        (workspace.cvat / 'cvat_tasks' / task / f'doc_ab_page_00000{page}.png').touch()
    export = '<annotations><image name="{}/doc_ab_page_00000{}.png"><box label="{}"/></image></annotations>'
    with zipfile.ZipFile(workspace.zips / 'project.zip', 'w') as files:  # one export holding both tasks' pages
        files.writestr('annotations.xml', export.format('images', 1, 'text') + '')
        files.writestr('more/annotations.xml', export.format('images', 2, 'table'))
    outputs['CVAT'].mkdir(parents=True)
    (outputs['CVAT'] / 'shard_000000_000001.parquet').touch()  # a past build's
    rendered: list[tuple[Path, int]] = []
    monkeypatch.setattr(
        cvat_module, 'render_visualizations', lambda parquet, _, workers: rendered.append((parquet, workers)) or 0
    )
    assert collect(workspace, workers=3) == outputs['CVAT']
    assert calls[-1][:3] == ['create-gt', '--benchmark', 'CVAT']
    assert [path.name for path in outputs['CVAT'].iterdir()] == ['shard_000000_000000.parquet']  # its own only
    assert calls[-1][-1] == '--no-do-visualization' and rendered == [(outputs['CVAT'], 3)]  # rendered in parallel
    written = sorted(path.name for path in (workspace.cvat / 'cvat_tasks').glob('*_set_A.xml'))
    assert written == ['task_00_set_A.xml', 'task_01_set_A.xml']  # where docling-eval reads the gold from
    page = ElementTree.parse(workspace.cvat / 'cvat_tasks' / 'task_01_set_A.xml').getroot().find('image')
    assert (page.get('name'), page.find('box').get('label')) == ('doc_ab_page_000002.png', 'table')


def test_load_gold_is_keyed_by_the_source_hash_and_keeps_its_page_numbers(tmp_path: Path) -> None:
    pa, pq = pytest.importorskip('pyarrow'), pytest.importorskip('pyarrow.parquet')
    workspace = Workspace(tmp_path / 'ws')
    workspace.root.mkdir()
    workspace.documents_file.write_text(json.dumps(_documents()))

    truth = DoclingDocument(name='source-hash')
    truth.add_page(page_no=2, size=Size(width=100, height=100))  # a tail-truncated copy keeps the source's numbers
    truth.add_text(DocItemLabel.TEXT, 'Prices rose.', prov=ProvenanceItem(
        page_no=2, bbox=BoundingBox(l=0, t=10, r=10, b=0), charspan=(0, 1)
    ))  # fmt: skip

    def shard(name: str, doc_ids: list[str]) -> None:
        path = workspace.gold / 'gt_dataset/test' / name
        path.parent.mkdir(parents=True, exist_ok=True)
        records = {
            'document_id': doc_ids,
            'GroundTruthDocument': [json.dumps(truth.export_to_dict())] * len(doc_ids),
            'BinaryDocument': [b'%PDF'] * len(doc_ids),
        }
        pq.write_table(pa.table(records), path)

    shard('shard_000000_000000.parquet', ['source-hash', 'unknown'])  # named by file stem; one matches nothing
    [(hash_id, document)] = load_gold(workspace).items()
    assert (hash_id, list(document.pages)) == ('source-hash', [2])
    assert serialize(document, 'body') == {2: 'Prices rose.'}

    shard('shard_000000_000001.parquet', ['truncated-hash'])  # named by the truncated file's content hash
    with pytest.raises(ValueError, match='twice'):  # ... which is the same document
        load_gold(workspace)
    (workspace.gold / 'gt_dataset/test/shard_000000_000000.parquet').unlink()
    assert list(load_gold(workspace)) == ['source-hash']
    assert load_gold(Workspace(tmp_path / 'empty')) == {}

    workspace.documents_file.write_text(json.dumps(_documents(pages=[1, 3, 4])))  # not the leading pages
    with pytest.raises(ValueError, match='not the leading pages'):
        load_gold(workspace)


def test_docling_eval_cli_gives_docling_parse_back_load_page(make_pdf, monkeypatch) -> None:
    from docling.backend.docling_parse_backend import ThreadedDoclingParseDocumentBackend
    from docling.datamodel.base_models import InputFormat
    from docling.datamodel.document import InputDocument

    from annotation.docling_eval_cli import _allow_load_page

    monkeypatch.setattr(ThreadedDoclingParseDocumentBackend, 'load_page', ThreadedDoclingParseDocumentBackend.load_page)
    _allow_load_page()  # docling-cvat-tools reads pages by number; the threaded backend only iterates them
    pdf = make_pdf('two.pdf', [['first page'], ['second page']])
    backend = InputDocument(
        path_or_stream=pdf, format=InputFormat.PDF, backend=ThreadedDoclingParseDocumentBackend
    )._backend
    page = backend.load_page(1)  # 0-based
    assert 'second page' in ' '.join(cell.text for cell in page.get_segmented_page().textline_cells)


def test_upload_creates_the_missing_tasks_with_their_corrected_annotations(tmp_path: Path, monkeypatch) -> None:
    import sys
    import types

    from annotation.cvat import _task_folders, upload

    monkeypatch.setitem(
        sys.modules, 'cvat_sdk', types.SimpleNamespace(models=types.SimpleNamespace(TaskWriteRequest=dict))
    )
    tasks = tmp_path / 'cvat' / 'cvat_tasks'
    for number, task in enumerate(('task_00', 'task_01', 'task_02', 'task_03')):
        (tasks / task).mkdir(parents=True)
        names = [f'doc_{"abcd"[number]}_page_00000{page}.png' for page in (2, 1)]
        for name in names:
            (tasks / task / name).touch()
        pages = ''.join(f'<image id="{9 - page}" name="{name}"/>' for page, name in enumerate(names))
        (tasks / f'{task}_corrected.xml').write_text(f'<annotations>{pages}</annotations>')
    created: list[dict] = []

    def create_from_data(**call: object) -> None:  # the merged annotations live only as long as the call
        pages = ElementTree.parse(str(call['annotation_path'])).getroot().iter('image')
        created.append(call | {'pages': [(page.get('id'), page.get('name')) for page in pages]})

    existing = [
        types.SimpleNamespace(name='task_00', project_id=7),
        types.SimpleNamespace(name='task_01', project_id=8),  # another project's
    ]
    client = types.SimpleNamespace(
        tasks=types.SimpleNamespace(list=lambda: existing, create_from_data=create_from_data)
    )
    assert upload(tmp_path / 'cvat', client, 7, per_task=2) == ['task_01-task_02', 'task_03']  # task_00 is there
    first = created[0]
    assert first['spec'] == {'name': 'task_01-task_02', 'project_id': 7, 'segment_size': 2}  # a job per folder
    names = ['doc_b_page_000001.png', 'doc_b_page_000002.png', 'doc_c_page_000001.png', 'doc_c_page_000002.png']
    assert [Path(image).name for image in first['resources']] == names
    assert first['pages'] == [(str(index), name) for index, name in enumerate(names)]  # numbered as CVAT will
    assert first['annotation_format'] == 'CVAT 1.1'

    existing.append(types.SimpleNamespace(name='task_01-task_02', project_id=7))
    created.clear()
    assert upload(tmp_path / 'cvat', client, 7, per_task=2) == ['task_03']  # run again: task_01-task_02 is there
    (tasks / 'task_03_corrected.xml').unlink()
    with pytest.raises(FileNotFoundError, match='annotation correct'):
        upload(tmp_path / 'cvat', client, 7, per_task=2)
    for folder in ('task_100', 'task_10', 'task_11'):
        (tasks / folder).mkdir()
    in_order = [folder.name for folder in _task_folders(tmp_path / 'cvat')]
    assert in_order[-3:] == ['task_10', 'task_11', 'task_100']  # by number, not by name


def test_pull_exports_only_documents_whose_jobs_are_all_completed_and_where_links_their_pages(tmp_path: Path) -> None:
    import types

    from annotation.cvat import PULLED, pull, where

    names = ['doc_a_page_000001.png', 'doc_a_page_000002.png', 'doc_b_page_000001.png', 'doc_b_page_000002.png']
    folder = tmp_path / 'cvat' / 'cvat_tasks' / 'task_00'
    folder.mkdir(parents=True)
    for name in names:
        (folder / name).touch()
    exported: list[int] = []

    def job(id: int, start: int, stop: int, state: str, type: str = 'annotation') -> types.SimpleNamespace:
        def export_dataset(format_name: str, filename: Path, include_images: bool) -> Path:
            exported.append(id)
            pages = ''.join(
                f'<image id="{f}" name="{names[f]}"><box label="text"/></image>' for f in range(start, stop + 1)
            )
            with zipfile.ZipFile(filename, 'w') as archive:
                archive.writestr('annotations.xml', f'<annotations><meta/>{pages}</annotations>')
            return filename

        return types.SimpleNamespace(
            id=id, start_frame=start, stop_frame=stop, state=state, type=type, export_dataset=export_dataset
        )

    jobs = [job(1, 0, 1, 'completed'), job(2, 2, 2, 'completed'), job(3, 3, 3, 'in progress')]
    task = types.SimpleNamespace(
        id=9,
        get_jobs=lambda: [*jobs, job(4, 0, 3, 'completed', 'ground_truth')],  # not an annotation job: ignored
        get_frames_info=lambda: [types.SimpleNamespace(name=f'task_00/{name}') for name in names],
    )
    client = types.SimpleNamespace(
        projects=types.SimpleNamespace(retrieve=lambda id: types.SimpleNamespace(get_tasks=lambda: [task]))
    )

    assert pull(tmp_path / 'cvat', client, 7) == (['a'], ['b'])  # b's second page is in a job still open
    assert exported == [1]  # job 2 holds only pages of b
    with zipfile.ZipFile(tmp_path / 'cvat' / 'cvat_annotations' / 'zips' / PULLED) as archive:
        pages = ElementTree.fromstring(archive.read('annotations.xml')).iter('image')
        assert [page.get('name') for page in pages] == names[:2]

    assert where(client, 7, 'https://app.cvat.ai/', ['b']) == [
        'doc_b_page_000001.png  completed    https://app.cvat.ai/tasks/9/jobs/2?frame=2',
        'doc_b_page_000002.png  in progress  https://app.cvat.ai/tasks/9/jobs/3?frame=3',
    ]
    assert where(client, 7, 'https://app.cvat.ai', ['b'], pages=[2]) == [
        'doc_b_page_000002.png  in progress  https://app.cvat.ai/tasks/9/jobs/3?frame=3'
    ]

    assert pull(tmp_path / 'cvat', client, 7, include_open=True) == (['a', 'b'], [])
    with zipfile.ZipFile(tmp_path / 'cvat' / 'cvat_annotations' / 'zips' / PULLED) as archive:
        pages = ElementTree.fromstring(archive.read('annotations.xml')).iter('image')
        assert [page.get('name') for page in pages] == names


def test_push_imports_only_tasks_a_revision_changed_after_backing_them_up(tmp_path: Path) -> None:
    import types
    from collections import Counter

    from pypdf import PdfWriter

    from annotation.revisions import push

    cvat = tmp_path / 'cvat'
    (cvat / 'cvat_bins').mkdir(parents=True)
    writer = PdfWriter()
    writer.add_blank_page(100, 100)
    writer.write(cvat / 'cvat_bins' / 'a.pdf')
    exported = {
        'task_00': '<box label="text" xtl="0" ytl="0" xbr="9" ybr="9"/>',
        'task_01': '<box label="footnote" xtl="0" ytl="0" xbr="9" ybr="9"/>',  # nothing to revise
    }
    imported: dict[str, str] = {}

    def task(id: int, name: str) -> types.SimpleNamespace:
        def export_dataset(format_name: str, filename: Path, include_images: bool) -> Path:
            image = (
                f'<image id="1" name="{name}/doc_a_page_000001.png" width="100" height="100">{exported[name]}</image>'
            )
            with zipfile.ZipFile(filename, 'w') as archive:
                archive.writestr('annotations.xml', f'<annotations><meta/>{image}</annotations>')
            return filename

        def import_annotations(format_name: str, filename: str) -> None:
            imported[name] = Path(filename).read_text(encoding='utf-8')

        job = types.SimpleNamespace(id=5, type='annotation', start_frame=0, stop_frame=1)
        return types.SimpleNamespace(
            id=id,
            name=name,
            get_jobs=lambda: [job],
            get_frames_info=lambda: [types.SimpleNamespace(name=f'{name}/doc_a_page_000001.png')],
            export_dataset=export_dataset,
            import_annotations=import_annotations,
        )

    client = types.SimpleNamespace(
        projects=types.SimpleNamespace(
            retrieve=lambda id: types.SimpleNamespace(get_tasks=lambda: [task(9, 'task_00'), task(10, 'task_01')])
        )
    )

    def to_footnote(sheet, document) -> Counter[str]:
        assert sheet in document  # with the document's other pages
        counts: Counter[str] = Counter()
        for box in sheet.page.boxes:
            if box.label == 'text':
                box.label = 'footnote'
                counts['text to footnote'] += 1
        return counts

    expected = [
        ('doc_a_page_000001.png', 'https://app.cvat.ai/tasks/9/jobs/5?frame=1', Counter({'text to footnote': 1}))
    ]
    assert push(cvat, client, 7, 'https://app.cvat.ai/', [to_footnote]) == expected
    assert imported == {} and not (cvat / 'cvat_annotations').exists()  # a dry run imports and saves nothing

    assert push(cvat, client, 7, 'https://app.cvat.ai', [to_footnote], apply=True) == expected
    assert list(imported) == ['task_00'] and 'label="footnote"' in imported['task_00']
    assert 'task_00/doc_a_page_000001.png' in imported['task_00']  # the image's name as exported, for the import
    (backup,) = (cvat / 'cvat_annotations' / 'backups').iterdir()
    assert backup.name.startswith('task_00_') and 'label="text"' in backup.read_text(encoding='utf-8')

    assert push(cvat, client, 7, 'https://app.cvat.ai', [to_footnote], documents=['b']) == []  # a's pages untouched
    assert push(cvat, client, 7, 'https://app.cvat.ai', [to_footnote], documents=['a']) == expected


def test_clean_backups_deletes_all_or_all_but_each_tasks_latest(tmp_path: Path) -> None:
    from annotation.revisions import BACKUPS, clean_backups

    backups = tmp_path / BACKUPS
    backups.mkdir(parents=True)
    names = ['task_00_20261201-090000', 'task_00_20261203-090000', 'task_00-task_34_20261202-090000']
    for name in names:
        (backups / f'{name}.xml').touch()

    assert clean_backups(tmp_path, keep_latest=True) == (1, 2)
    assert sorted(path.stem for path in backups.iterdir()) == sorted(names[1:])
    assert clean_backups(tmp_path) == (2, 0) and not any(backups.iterdir())


def test_paginate_adds_the_page_navigation_once(tmp_path: Path) -> None:
    from annotation.viewer import MARK, paginate

    page = '<tr><td><img src="data:image/png;base64,AAAA"></td><td><div class="page"></div></td></tr>'
    html = f"<!DOCTYPE html><html><head></head><body><table class='single-view'><tbody>{page * 2}</tbody></table>"
    (tmp_path / f'{"ab" * 32}_layout.html').write_text(html + '</body></html>', encoding='utf-8')
    assert paginate(tmp_path) == 1
    assert paginate(tmp_path) == 0  # already there
    written = (tmp_path / f'{"ab" * 32}_layout.html').read_text(encoding='utf-8')
    assert written.count(MARK) == 1 and written.index(MARK) < written.index('<table')
    assert 'annotation where abababababab --page' in written


def test_hidden_link_text_comes_out_of_the_gold_text() -> None:
    from annotation.gold import _without

    def fix(gold: str, visible: str, hidden: str) -> str:
        return _without(gold, visible, set(hidden) - {' '})

    # as the gold read 1ba5c2b4's page 6, with the chart title the 'Figure 7' link hides set at 0.1 point
    assert (
        fix(
            "(see Figure 6The prsnc ad xt of USD/JPY ulk vi w' BO mg ).",
            '(see Figure 6).',
            'The presnc adxtofUSD/JPYbulkviw’BOmg',  # the PDF's curly apostrophe, docling's straight one
        )
        == '(see Figure 6).'
    )
    assert (
        fix(
            'Figure 7Risk Prema Shp to by cl groups the Risk Premia Sharpe ratios by asset classes.',
            'Figure 7groups the Risk Premia Sharpe ratios by asset classes.',
            'Risk PremiaShp rtiosby aetcls',
        )
        == 'Figure 7 groups the Risk Premia Sharpe ratios by asset classes.'
    )
    assert (
        fix(
            'performance in Figure 4 YTD Sharpe tios f k m vu bnc, shows the strong',
            'performance in Figure 4, shows the strong',
            ' YTDSharpe tiosfrk pemiavrsu mketbnchmark',
        )
        == 'performance in Figure 4, shows the strong'
    )
    assert fix('rates rise (Figure 15The saving o 50Y). It', 'rates rise (Figure 15). It', 'The savingo 50Y') == (
        'rates rise (Figure 15). It'
    )
    assert fix("we aren't really", 'we aren’t really', 'xyz') == "we aren't really"  # other differences stay


def test_gold_pictures_get_the_pdf_text_inside_them_that_no_other_item_holds(make_pdf) -> None:
    from docling_core.types.doc import CoordOrigin

    from annotation.gold import add_picture_text
    from parsing.core import serialize_elements

    pdf = make_pdf('chart.pdf', [['0 5 10 2020 2021', 'Source: Haver']])  # two lines, from 720 points up
    document = DoclingDocument(name='chart')
    document.add_page(page_no=1, size=Size(width=1224, height=1584))  # the gold's pages are at twice the PDF's size

    def box(top: float, bottom: float) -> ProvenanceItem:
        bbox = BoundingBox(l=100, t=top, r=1000, b=bottom, coord_origin=CoordOrigin.BOTTOMLEFT)
        return ProvenanceItem(page_no=1, bbox=bbox, charspan=(0, 0))

    picture = document.add_picture(prov=box(1470, 1380))  # both lines
    document.add_text(label=DocItemLabel.FOOTNOTE, text='Source: Haver', prov=box(1432, 1380), parent=picture)
    assert add_picture_text(document, pdf) == 1
    children = [child.resolve(document) for child in picture.children]
    assert [(child.label.value, child.text) for child in children] == [
        ('footnote', 'Source: Haver'),
        ('text', '0 5 10 2020 2021'),  # the footnote's line is the footnote's, not the chart's
    ]
    assert serialize_elements(document)['picture_text'] == {1: '0 5 10 2020 2021'}
    assert 1 not in serialize(document, 'body')  # nested in the picture: not body text
    assert add_picture_text(document, pdf) == 0  # once only


def test_reviewed_gold_text_replaces_the_boxs_text_and_only_that_box(tmp_path: Path) -> None:
    from annotation.gold_text import REVIEWED, apply_reviewed, key, reviewed

    document = DoclingDocument(name='doc')
    document.add_page(page_no=1, size=Size(width=100, height=100))
    boxes = [BoundingBox(l=10, t=90, r=50, b=80), BoundingBox(l=10, t=70, r=50, b=60)]
    for text, box in zip(('Figure 1. A Figure 2. B', 'Figure 2. B'), boxes, strict=True):
        document.add_text(DocItemLabel.CAPTION, text, prov=ProvenanceItem(page_no=1, bbox=box, charspan=(0, 1)))
    first = document.texts[0]
    (tmp_path / REVIEWED).write_text(
        json.dumps({'doc': 'h', 'page': 1, 'box': list(key('h', first)[2]), 'text': 'Figure 1. A'}) + '\n'
    )

    assert apply_reviewed('h', document, reviewed(Workspace(tmp_path))) == (1, 2)
    assert [item.text for item in document.texts] == ['Figure 1. A', 'Figure 2. B']


def test_reviewed_gold_text_follows_a_box_tightened_in_cvat(tmp_path: Path) -> None:
    from annotation.gold_text import REVIEWED, apply_reviewed, reviewed

    document = DoclingDocument(name='doc')
    document.add_page(page_no=1, size=Size(width=100, height=100))
    document.add_text(
        DocItemLabel.TEXT,
        'draft',
        prov=ProvenanceItem(page_no=1, bbox=BoundingBox(l=10, t=89, r=50, b=61), charspan=(0, 1)),
    )
    (tmp_path / REVIEWED).write_text(
        json.dumps({'doc': 'h', 'page': 1, 'box': [10, 90, 50, 60], 'text': 'kept'}) + '\n'
    )

    assert apply_reviewed('h', document, reviewed(Workspace(tmp_path))) == (1, 1)
    assert document.texts[0].text == 'kept'


def test_transcriptions_follow_a_box_inside_them_but_not_a_split_or_merged_one() -> None:
    from annotation.gold_text import matches

    texts = {
        ('h', 1, (10, 10, 200, 50)): 'loose line',
        ('h', 1, (10, 100, 200, 140)): 'two halves',
        ('h', 1, (10, 200, 200, 220)): 'first',
        ('h', 1, (10, 222, 200, 242)): 'second',
    }
    tight, halves, merged = ('h', 1, (12, 22, 190, 38)), [('h', 1, (10, 100, 200, 119)), ('h', 1, (10, 121, 200, 140))], ('h', 1, (10, 200, 200, 242))  # fmt: skip

    assert matches(texts, [tight, *halves, merged]) == {tight: 'loose line'}


def test_transcriptions_are_merged_into_gold_text_once(tmp_path: Path) -> None:
    from annotation.gold_text import REVIEW, REVIEWED, merge_transcriptions, reviewed

    folder = tmp_path / REVIEW
    (folder / 'out').mkdir(parents=True)
    boxes = [{'doc': 'h', 'page': 1, 'box': [1.0, 2.0, 3.0, float(n)], 'image': f'h/p001_{n}.png', 'draft': d}
             for n, d in enumerate(('right', 'infla- tion'))]  # fmt: skip
    (folder / 'todo.jsonl').write_text(''.join(json.dumps(box) + '\n' for box in boxes))
    (folder / 'out' / 'h.jsonl').write_text(
        json.dumps({'image': 'h/p001_0.png', 'ok': True})
        + '\n'
        + json.dumps({'image': 'h/p001_1.png', 'text': 'inflation'})
    )

    assert merge_transcriptions(Workspace(tmp_path)) == 2
    assert sorted(reviewed(Workspace(tmp_path)).values()) == ['inflation', 'right']
    assert (tmp_path / REVIEWED).read_text().count('\n') == 2
