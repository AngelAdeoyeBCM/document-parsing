"""From a dataset to CVAT and back: docling-eval's datasets, Docling's pre-annotations, the CVAT tasks, the gold."""

from __future__ import annotations

import importlib.util
import json
import logging
import os
import subprocess
import sys
import tempfile
import zipfile
from collections.abc import Collection, Iterator
from concurrent.futures import ProcessPoolExecutor
from itertools import repeat
from pathlib import Path
from typing import Any
from xml.etree import ElementTree

from .gold import fix_visualizations
from .viewer import paginate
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


def collect(workspace: Workspace, workers: int = 16) -> Path:
    """Turn the CVAT exports in ``cvat/cvat_annotations/zips`` into the ground-truth parquet; returns its folder.

    docling-eval renders the gold visualizations one document at a time, which took most of the run, so they are
    rendered here instead, ``workers`` documents at a time.
    """
    if not any(workspace.zips.glob('*.zip')):
        raise FileNotFoundError(f'no CVAT export in {workspace.zips}; export the annotations as a zip and put it there')
    tasks = place_exports(workspace.cvat, workspace.zips)
    logger.info('exported annotations of %d tasks: %s', len(tasks), ', '.join(tasks))
    for stale in (workspace.gold / 'gt_dataset' / 'test').glob('*.parquet'):
        stale.unlink()  # docling-eval leaves a past build's shards beside its own, doubling their documents
    _docling_eval(
        'create-gt', '--benchmark', 'CVAT', '--dataset-source', workspace.cvat, '--output-dir', workspace.gold,
        '--no-do-visualization',
    )  # fmt: skip
    parquet = _expect_parquet(workspace.gold / 'gt_dataset' / 'test')
    visualizations = workspace.gold / 'gt_dataset' / 'visualizations'
    logger.info('rendered %d gold visualizations', render_visualizations(parquet, visualizations, workers))
    paginate(visualizations)
    logger.info('hidden text taken out of %d items of the visualizations', fix_visualizations(workspace))
    return parquet


def render_visualizations(parquet: Path, folder: Path, workers: int) -> int:
    """Write each gold record's ``<document_id>_layout.html`` to ``folder``, as docling-eval's ``create-gt`` does,
    in ``workers`` processes. Returns how many records it rendered."""
    import pyarrow.parquet as pq

    columns = ['document_id', 'GroundTruthDocument', 'GroundTruthPictures', 'GroundTruthPageImages']
    folder.mkdir(parents=True, exist_ok=True)
    rows = (
        row
        for path in sorted(parquet.glob('*.parquet'))
        for batch in pq.ParquetFile(path).iter_batches(batch_size=1, columns=columns)  # one record's images at a time
        for row in batch.to_pylist()
    )
    with ProcessPoolExecutor(workers) as pool:
        return sum(1 for _ in pool.map(_render_visualization, rows, repeat(folder)))


def _render_visualization(row: dict[str, Any], folder: Path) -> None:
    """docling-eval's ``save_ground_truth_visualization`` for one parquet row."""
    from io import BytesIO

    from docling_core.types.doc import DoclingDocument
    from docling_eval.utils.utils import insert_images_from_pil
    from docling_eval.visualisation.visualisations import save_single_document_html
    from PIL import Image

    def images(column: str) -> list[Image.Image]:
        return [Image.open(BytesIO(image['bytes'])) for image in row[column] or []]

    document = insert_images_from_pil(
        DoclingDocument.model_validate_json(row['GroundTruthDocument']),
        images('GroundTruthPictures'),
        images('GroundTruthPageImages'),
    )
    save_single_document_html(folder / f'{row["document_id"]}.html', document, draw_reading_order=True)


def upload(cvat: Path, client: Any, project_id: int, only: Collection[str] = (), per_task: int = 1) -> list[str]:
    """Create CVAT tasks in the project from the ``cvat_tasks/task_XX`` folders: their page images, with
    ``task_XX_corrected.xml`` imported as the annotations. ``client`` is a logged-in ``cvat_sdk`` client.

    ``per_task`` folders go into each CVAT task, for an account that limits the number of tasks. Folders go in
    number order (task_99, task_100, ...) and a task is named after its first and last, e.g. ``task_00-task_34``.
    Its pages are in file-name order, so each document's pages stay together, in jobs of a
    folder's size; ``collect`` matches exported pages to their folder by name. Tasks the project already has (by
    name) are skipped, so an interrupted upload can run again with the same ``per_task``. Returns the names of the
    tasks created.
    """
    from cvat_sdk import models

    have = {task.name for task in client.tasks.list() if task.project_id == project_id}
    folders = [path for path in _task_folders(cvat) if path.name not in have and (not only or path.name in only)]
    tasks = [(name, group, images) for name, group, images in _cvat_tasks(folders, per_task) if name not in have]
    for folder in (folder for _, group, _ in tasks for folder in group):
        if not folder.with_name(f'{folder.name}_corrected.xml').is_file():
            raise FileNotFoundError(f'no {folder.name}_corrected.xml; run `annotation correct` first')
    created = []
    for name, group, images in tasks:
        logger.info('uploading %s (%d pages)', name, len(images))
        with tempfile.TemporaryDirectory() as scratch:
            annotations = Path(scratch) / f'{name}.xml'
            _merge_annotations(group, [image.name for image in images], annotations)
            client.tasks.create_from_data(
                spec=models.TaskWriteRequest(
                    name=name, project_id=project_id, segment_size=max(len(list(f.iterdir())) for f in group)
                ),
                resources=[str(image) for image in images],
                data_params={'image_quality': 95, 'sorting_method': 'lexicographical'},  # pages in order, legible
                annotation_path=str(annotations),
                annotation_format='CVAT 1.1',
            )
        created.append(name)
    return created


PULLED = 'cvat_pull.zip'  # in cvat_annotations/zips; each pull replaces it


def pull(cvat: Path, client: Any, project_id: int, include_open: bool = False) -> tuple[list[str], list[str]]:
    """Export the project's finished documents into ``cvat_annotations/zips/cvat_pull.zip``, replacing the last pull.

    A document is finished when every page of it (every ``doc_<hash>_page_*`` image in ``cvat_tasks``) is in a job
    marked completed in CVAT; a document with any page still open is left out, so its annotations wait for the rest.
    ``include_open`` counts every page in CVAT as finished, whatever its job's state, to review and revise documents
    still in progress. Returns the finished documents' and the other documents' hashes.
    """
    pages = list(_pages(client, project_id))
    done = {name for _, job, _, name in pages if include_open or _value(job.state) == 'completed'}
    documents: dict[str, set[str]] = {}
    for image in (image for folder in _task_folders(cvat) for image in folder.iterdir()):
        documents.setdefault(_document(image.name), set()).add(image.name)
    finished = {document for document, names in documents.items() if names <= done}
    jobs = {job.id: job for _, job, _, name in pages if _document(name) in finished}
    root = ElementTree.Element('annotations')
    with tempfile.TemporaryDirectory() as scratch:
        for job in jobs.values():
            logger.info('exporting job %d', job.id)
            path = job.export_dataset('CVAT for images 1.1', Path(scratch) / f'job_{job.id}.zip', include_images=False)
            with zipfile.ZipFile(path) as files:
                for name in (name for name in files.namelist() if name.endswith('.xml')):
                    root.extend(
                        image
                        for image in ElementTree.fromstring(files.read(name)).iter('image')
                        if _document(Path(image.get('name', '')).name) in finished
                    )
    zips = cvat / 'cvat_annotations' / 'zips'
    zips.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(zips / PULLED, 'w') as archive:
        archive.writestr('annotations.xml', ElementTree.tostring(root, encoding='unicode'))
    return sorted(finished), sorted(set(documents) - finished)


def where(client: Any, project_id: int, host: str, hashes: Collection[str], pages: Collection[int] = ()) -> list[str]:
    """A line per page of the documents whose hash starts with one of ``hashes`` (only ``pages``, if given): the
    page, its job's state and its CVAT link."""
    return [
        f'{name}  {_value(job.state):<11}  {host.rstrip("/")}/tasks/{task.id}/jobs/{job.id}?frame={frame}'
        for task, job, frame, name in _pages(client, project_id)
        if _document(name).startswith(tuple(hashes)) and (not pages or _page(name) in pages)
    ]


def _pages(client: Any, project_id: int) -> Iterator[tuple[Any, Any, int, str]]:
    """Each page in the project's tasks: its task, its annotation job, its frame number and its image's file name."""
    for task in client.projects.retrieve(project_id).get_tasks():
        jobs = [job for job in task.get_jobs() if _value(job.type) == 'annotation']  # not ground-truth jobs
        for frame, info in enumerate(task.get_frames_info()):
            job = next(job for job in jobs if job.start_frame <= frame <= job.stop_frame)
            yield task, job, frame, Path(info.name).name


def _document(image_name: str) -> str:
    """The truncated PDF's hash in a page image's name, ``doc_<hash>_page_<n>.png``."""
    return image_name.split('_')[1]


def _page(image_name: str) -> int:
    """The page number in a page image's name, ``doc_<hash>_page_<n>.png``: the source PDF's page number."""
    return int(Path(image_name).stem.rsplit('_', 1)[1])


def _value(enum: Any) -> str:
    """A cvat_sdk enum's string (job state, job type)."""
    return str(getattr(enum, 'value', enum))


def frames(cvat: Path, per_task: int = 1) -> dict[str, tuple[str, str, int]]:
    """Where ``annotation upload --per-task`` puts each page: image name -> (CVAT task, folder, frame number)."""
    return {
        image.name: (name, image.parent.name, frame)
        for name, _, images in _cvat_tasks(_task_folders(cvat), per_task)
        for frame, image in enumerate(images)
    }


def _task_folders(cvat: Path) -> list[Path]:
    """The ``cvat_tasks/task_XX`` folders in number order (task_99 before task_100): the order ``upload`` groups them in."""
    folders = [path for path in (cvat / 'cvat_tasks').glob('task_*') if path.is_dir()]
    return sorted(
        folders, key=lambda path: (int(n) if (n := path.name.removeprefix('task_')).isdigit() else -1, path.name)
    )


def _cvat_tasks(folders: list[Path], per_task: int) -> Iterator[tuple[str, list[Path], list[Path]]]:
    """Each CVAT task the folders make, ``per_task`` at a time: its name, its folders, its pages in frame order."""
    for start in range(0, len(folders), per_task):
        group = folders[start : start + per_task]
        name = group[0].name if len(group) == 1 else f'{group[0].name}-{group[-1].name}'
        yield (
            name,
            group,
            sorted((image for folder in group for image in folder.iterdir()), key=lambda image: image.name),
        )


def _merge_annotations(folders: list[Path], names: list[str], path: Path) -> None:
    """One CVAT XML of the folders' corrected annotations, each page numbered by its place in ``names``."""
    frame = {name: index for index, name in enumerate(names)}
    root = ElementTree.Element('annotations')
    for folder in folders:
        for image in ElementTree.parse(folder.with_name(f'{folder.name}_corrected.xml')).getroot().iter('image'):
            image.set('id', str(frame[image.get('name', '')]))
            root.append(image)
    root[:] = sorted(root, key=lambda image: int(image.get('id', 0)))
    ElementTree.ElementTree(root).write(path, encoding='utf-8', xml_declaration=True)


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
