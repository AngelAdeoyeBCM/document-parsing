"""Systematic corrections of the annotations already in CVAT: ``annotation push``.

A revision is a function of one page (``corrections.Page``: its boxes, with their text from the PDF, and its lines)
that changes it in place and returns how many of each change it made, nothing when there was nothing to change, so
running it twice changes nothing more. Add it to REVISIONS, then

  annotation push --revise <name>           exports every task and lists the pages it would change
  annotation push --revise <name> --apply   and replaces those tasks' annotations in CVAT

``--tasks`` limits it to some CVAT tasks; ``--documents`` to some documents' pages, named as ``annotation where``
takes them (gold visualizations, hashes or prefixes), e.g. the ones whose errors the visualizer showed.

Each task is exported whole, open jobs included, revised and imported back; the import replaces all of the task's
annotations, so edits made in CVAT while it runs are lost. Before importing, the task's export is saved to
``cvat_annotations/backups/<task>_<time>.xml``; to undo, import that file into the task in CVAT (Actions, Upload
annotations, CVAT 1.1). Jobs keep their state, so revised pages of completed jobs come in with the next pull.
Once the revisions are final, ``annotation clean-backups`` deletes the backups (``--keep-latest``: all but each task's
most recent).
"""

from __future__ import annotations

import logging
import tempfile
import time
import zipfile
from collections import Counter
from collections.abc import Callable, Collection, Sequence
from pathlib import Path
from typing import Any
from xml.etree import ElementTree

from .corrections import Page, read_page
from .cvat import _document, _value

logger = logging.getLogger(__name__)

Revision = Callable[[Page], Counter[str]]

REVISIONS: dict[str, Revision] = {}

BACKUPS = Path('cvat_annotations', 'backups')  # in cvat/: each task's export as it was before a push imported it


def push(
    cvat: Path,
    client: Any,
    project_id: int,
    host: str,
    revisions: Sequence[Revision],
    only: Collection[str] = (),
    apply: bool = False,
    documents: Collection[str] = (),
) -> list[tuple[str, str, Counter[str]]]:
    """Revise the annotations of the project's tasks (only those named in ``only``, and only the pages of the
    documents whose hash starts with one of ``documents``, if given) and, with ``apply``, import each changed task
    back into CVAT. Returns each changed page: its image name, its CVAT link, its changes."""

    def wanted(name: str) -> bool:
        return not documents or _document(Path(name).name).startswith(tuple(documents))

    changed = []
    pdfs: dict[str, Any] = {}
    stamp = time.strftime('%Y%m%d-%H%M%S')
    with tempfile.TemporaryDirectory() as scratch:
        for task in client.projects.retrieve(project_id).get_tasks():
            if (only and task.name not in only) or not any(wanted(frame.name) for frame in task.get_frames_info()):
                continue
            logger.info('exporting task %s', task.name)
            path = task.export_dataset(
                'CVAT for images 1.1', Path(scratch) / f'task_{task.id}.zip', include_images=False
            )
            with zipfile.ZipFile(path) as files:
                original = files.read('annotations.xml')
            root = ElementTree.fromstring(original)
            jobs = [job for job in task.get_jobs() if _value(job.type) == 'annotation']
            pages = []
            for image in (image for image in root.iter('image') if wanted(image.get('name', ''))):
                page, _ = read_page(image, cvat, pdfs)
                counts: Counter[str] = Counter()
                for revise in revisions:
                    counts += revise(page)
                if counts:
                    frame = int(image.get('id', 0))
                    job = next(job for job in jobs if job.start_frame <= frame <= job.stop_frame)
                    link = f'{host.rstrip("/")}/tasks/{task.id}/jobs/{job.id}?frame={frame}'
                    pages.append((Path(page.name).name, link, counts))
            changed += pages
            if pages and apply:
                backups = cvat / BACKUPS
                backups.mkdir(parents=True, exist_ok=True)
                (backups / f'{task.name}_{stamp}.xml').write_bytes(original)
                revised = Path(scratch) / f'task_{task.id}.xml'
                ElementTree.ElementTree(root).write(revised, encoding='utf-8', xml_declaration=True)
                logger.info('importing task %s: %d pages changed', task.name, len(pages))
                task.import_annotations('CVAT 1.1', str(revised))
    return changed


def clean_backups(cvat: Path, keep_latest: bool = False) -> tuple[int, int]:
    """Delete push's backups, ``<task>_<time>.xml``, or with ``keep_latest`` all but each task's most recent.
    Returns how many were deleted and how many kept."""
    by_task: dict[str, list[Path]] = {}
    for backup in sorted((cvat / BACKUPS).glob('*.xml')):  # a task's backups in time order
        by_task.setdefault(backup.stem.rsplit('_', 1)[0], []).append(backup)
    doomed = [path for paths in by_task.values() for path in (paths[:-1] if keep_latest else paths)]
    for path in doomed:
        path.unlink()
    return len(doomed), sum(map(len, by_task.values())) - len(doomed)
