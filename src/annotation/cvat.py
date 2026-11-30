"""From a dataset to CVAT and back: docling-eval's datasets, Docling's pre-annotations, the CVAT tasks, the gold."""

from __future__ import annotations

import importlib.util
import json
import logging
import os
import subprocess
import sys
import zipfile
from pathlib import Path
from xml.etree import ElementTree

from .workspace import Workspace

logger = logging.getLogger(__name__)


def prepare(workspace: Workspace, gpu: str | None = None) -> None:
    """Make the dataset's parquet, Docling's pre-annotations and the CVAT tasks; the dataset must be built.

    ``gpu`` (an nvidia-smi index) is the GPU Docling pre-annotates on; None leaves the choice to Docling.
    """
    if not workspace.documents_file.is_file():
        raise FileNotFoundError(f'no dataset in {workspace.root}; build one first with `pipeline dataset`')
    _docling_eval(
        'create-gt', '--benchmark', 'PlainFiles', '--dataset-source', workspace.pdfs,
        '--output-dir', workspace.docling_eval,
    )  # fmt: skip
    _expect_parquet(workspace.docling_eval / 'gt_dataset' / 'test')
    _docling_eval(
        'create-eval', '--benchmark', 'PlainFiles', '--output-dir', workspace.docling_eval,
        '--prediction-provider', 'Docling', gpu=gpu,
    )  # fmt: skip
    predictions = workspace.docling_eval / 'eval_dataset' / 'test'
    _expect_parquet(predictions)
    _docling_eval(
        'create-cvat', '--output-dir', workspace.cvat, '--gt-dir', predictions,
        '--use-predictions', '--sliding-window', '1',  # one page per CVAT image
    )  # fmt: skip
    fix_label_set(workspace.cvat)


def fix_label_set(cvat: Path) -> None:
    """Make docling-eval's ``cvat_description.json`` one CVAT accepts, with every label the pre-annotations use.

    docling-eval gives the picture type the default 'main', which is not one of its values, and its pre-annotations
    use labels (page_header, page_footer, ...) the description leaves out; those get the attributes 'text' has.
    """
    description = cvat / 'cvat_description.json'
    labels = json.loads(description.read_text(encoding='utf-8'))
    for attribute in (attribute for label in labels for attribute in label['attributes']):
        if attribute['input_type'] == 'select' and attribute['default_value'] not in attribute['values']:
            attribute['default_value'] = 'OTHER' if 'OTHER' in attribute['values'] else attribute['values'][0]
    known = {label['name'] for label in labels}
    text = next(label for label in labels if label['name'] == 'text')
    used = {
        shape.get('label')
        for xml in cvat.glob('cvat_tasks/*_preannotate.xml')
        for shape in ElementTree.parse(xml).iter('box')
    }
    for name in sorted(used - known - {None}):
        labels.append({**text, 'name': name, 'color': '#E0E0E0'})
        logger.info('added the label %r, used by the pre-annotations, to %s', name, description)
    description.write_text(json.dumps(labels, indent=2), encoding='utf-8')


def collect(workspace: Workspace) -> Path:
    """Turn the CVAT exports in ``cvat/cvat_annotations/zips`` into the ground-truth parquet; returns its folder."""
    if not any(workspace.zips.glob('*.zip')):
        raise FileNotFoundError(f'no CVAT export in {workspace.zips}; export the annotations as a zip and put it there')
    tasks = place_exports(workspace.cvat, workspace.zips)
    logger.info('exported annotations of %d tasks: %s', len(tasks), ', '.join(tasks))
    _docling_eval(
        'create-gt', '--benchmark', 'CVAT', '--dataset-source', workspace.cvat, '--output-dir', workspace.gold
    )
    return _expect_parquet(workspace.gold / 'gt_dataset' / 'test')


def place_exports(cvat: Path, zips: Path) -> list[str]:
    """Write each task's exported pages to ``cvat_tasks/task_XX_set_A.xml``; returns the tasks written.

    docling-eval 1.4.2 builds the gold from those files, not from the export zips it is given. Each exported page
    goes to the task whose image folder holds it, whether a zip is one task's export or the whole project's; a page
    exported more than once keeps its latest export.
    """
    task_of = {
        image.name: task.name
        for task in (cvat / 'cvat_tasks').glob('task_*')
        if task.is_dir()
        for image in task.iterdir()
    }
    pages: dict[str, dict[str, ElementTree.Element]] = {}
    for archive in sorted(zips.glob('*.zip'), key=lambda path: path.stat().st_mtime):  # oldest first: the latest wins
        with zipfile.ZipFile(archive) as files:
            for name in (name for name in files.namelist() if name.endswith('.xml')):
                for image in ElementTree.fromstring(files.read(name)).iter('image'):
                    file_name = Path(image.get('name', '')).name
                    if file_name not in task_of:
                        raise ValueError(f'{archive.name}: page {file_name!r} is in no task of {cvat / "cvat_tasks"}')
                    image.set('name', file_name)
                    pages.setdefault(task_of[file_name], {})[file_name] = image
    for stale in (cvat / 'cvat_tasks').glob('task_*_set_A.xml'):
        stale.unlink()
    for task, images in sorted(pages.items()):
        root = ElementTree.Element('annotations')
        root.extend(images[name] for name in sorted(images))
        ElementTree.ElementTree(root).write(
            cvat / 'cvat_tasks' / f'{task}_set_A.xml', encoding='utf-8', xml_declaration=True
        )
    return sorted(pages)


def _docling_eval(*args: object, gpu: str | None = None) -> None:
    """docling-eval's command line, in this environment, through ``docling_eval_cli`` (see there for why)."""
    if sys.platform == 'win32':
        raise SystemExit(
            'docling-eval does not work on Windows: it stores image references as paths, which Windows writes with '
            "backslashes, then splits them on '/'. Run annotation prepare and collect on the Linux machine."
        )
    if importlib.util.find_spec('docling_eval') is None:
        raise SystemExit('docling-eval is not installed; install the annotation extra: uv sync --all-extras')
    logger.info('docling-eval %s%s', ' '.join(map(str, args)), f' on GPU {gpu}' if gpu is not None else '')
    env = None if gpu is None else {**os.environ, 'CUDA_DEVICE_ORDER': 'PCI_BUS_ID', 'CUDA_VISIBLE_DEVICES': gpu}
    subprocess.run([sys.executable, '-m', 'annotation.docling_eval_cli', *map(str, args)], check=True, env=env)


def _expect_parquet(directory: Path) -> Path:
    """docling-eval logs some failures without failing, so check that each step wrote its parquet."""
    if not any(directory.glob('*.parquet')):
        raise RuntimeError(f'docling-eval wrote no parquet to {directory}; see its log above')
    return directory
