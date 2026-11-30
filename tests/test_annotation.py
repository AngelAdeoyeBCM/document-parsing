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
    assert collect(workspace) == outputs['CVAT']
    assert calls[-1][:3] == ['create-gt', '--benchmark', 'CVAT']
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
