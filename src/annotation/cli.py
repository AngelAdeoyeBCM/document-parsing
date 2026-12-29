"""Gold-standard annotation of a dataset: CVAT tasks with Docling pre-annotations, then the ground truth.

0. pipeline dataset --directory <corpus> --database <inventory> --number N   sample and truncate the PDFs into
   data/annotation (pdfs/<hash_id>.pdf, documents.json, manifest.txt for the parse runs)
1. annotation prepare [dataset]   docling-eval parquet, Docling's pre-annotations, CVAT tasks
   annotation correct [dataset]   the pre-annotations corrected by rule, as task_XX_corrected.xml
2. In CVAT: create a project with <dataset>/cvat/cvat_description.json as raw labels, then
   annotation upload [dataset] --host <url> --project <id>   one task per cvat_tasks/task_XX/ image folder, with
   task_XX_corrected.xml as its annotations; correct boxes, labels, links and the reading-order line, and mark each
   job completed once checked
3. annotation pull [dataset]      the documents whose jobs are all completed, into cvat/cvat_annotations/zips/
   annotation collect [dataset]   the ground-truth parquet that `evaluation score` reads
   annotation text [dataset]      the boxes not transcribed from the page image yet (gold_text.py)

   annotation push [dataset] --revise <name>   a systematic revision of the annotations in CVAT (annotation/revisions.py)

Annotate on a rolling basis: complete jobs, pull and collect again. To fix a page seen in the gold visualizations,
``annotation where <hash>`` links to it in CVAT; reopen its job, fix it, complete it and pull again. To revise
documents still in progress in bulk, ``annotation pull --include-open`` and collect, find the errors in the
visualizations, then ``annotation push``. ``annotation
tasks`` says which split each task's documents are in, so the screening documents can be done first. The CVAT
commands read the server and project from --host and --project, or CVAT_HOST and CVAT_PROJECT.
"""

from __future__ import annotations

import argparse
import getpass
import json
import logging
import os
from collections import Counter
from collections.abc import Sequence
from pathlib import Path

from .cvat import PULLED, collect, prepare, pull, upload, where
from .workspace import Workspace

logger = logging.getLogger(__name__)

DEFAULT_WORKSPACE = Path('data/annotation')


def main(argv: Sequence[str] | None = None) -> int:
    args = _arguments().parse_args(argv)
    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(name)s: %(message)s')
    logging.getLogger('docling_core.types.doc.items.picture.picture').setLevel(
        logging.WARNING
    )  # quiet deprecated-annotations migration notice
    return args.handler(args)


def _arguments() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog='annotation', description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    commands = parser.add_subparsers(required=True)

    preparing = commands.add_parser('prepare', help="build the dataset's CVAT tasks with Docling's pre-annotations")
    preparing.add_argument(
        'dataset', type=Path, nargs='?', default=DEFAULT_WORKSPACE, help='built by `pipeline dataset`'
    )
    preparing.add_argument(
        '--gpu', help='GPU to pre-annotate on, as nvidia-smi numbers it (default: the one with most memory free)'
    )
    preparing.set_defaults(handler=_prepare)

    correcting = commands.add_parser(
        'correct', help="correct Docling's pre-annotations by rule, into cvat_tasks/task_XX_corrected.xml"
    )
    correcting.add_argument('dataset', type=Path, nargs='?', default=DEFAULT_WORKSPACE)
    correcting.add_argument(
        '--per-task', type=int, default=1, help='as given to `upload`, so the to-do list names CVAT tasks and frames'
    )
    correcting.set_defaults(handler=_correct)

    uploading = commands.add_parser(
        'upload', help='create the CVAT tasks in a project: page images with the corrected pre-annotations'
    )
    uploading.add_argument('dataset', type=Path, nargs='?', default=DEFAULT_WORKSPACE)
    _cvat_arguments(uploading)
    uploading.add_argument('--tasks', nargs='*', default=(), help='only these tasks, e.g. task_00 task_01')
    uploading.add_argument(
        '--per-task', type=int, default=1, help='task folders per CVAT task, for an account that limits tasks'
    )
    uploading.set_defaults(handler=_upload)

    pulling = commands.add_parser('pull', help='export the documents whose CVAT jobs are all completed, for collect')
    pulling.add_argument('dataset', type=Path, nargs='?', default=DEFAULT_WORKSPACE)
    _cvat_arguments(pulling)
    pulling.add_argument(
        '--include-open', action='store_true', help='also documents with jobs still open, to review and revise them'
    )
    pulling.set_defaults(handler=_pull)

    from .revisions import REVISIONS

    pushing = commands.add_parser(
        'push',
        help='apply systematic revisions to the annotations in CVAT; lists the pages changed, imports with --apply',
    )
    pushing.add_argument('dataset', type=Path, nargs='?', default=DEFAULT_WORKSPACE)
    _cvat_arguments(pushing)
    pushing.add_argument(
        '--revise', nargs='+', required=True, choices=['all', *REVISIONS], help='revisions.REVISIONS, run in this order'
    )
    pushing.add_argument('--tasks', nargs='*', default=(), help='only these CVAT tasks, e.g. task_00 task_01')
    pushing.add_argument(
        '--documents', nargs='*', default=(), help="only these documents' pages, named as `where` takes them"
    )
    pushing.add_argument('--apply', action='store_true', help="replace the changed tasks' annotations in CVAT")
    pushing.set_defaults(handler=_push)

    auditing = commands.add_parser(
        'audit', help="the last pull's consistency per template, and the pages to fix by hand, into cvat/audit.txt"
    )
    auditing.add_argument('dataset', type=Path, nargs='?', default=DEFAULT_WORKSPACE)
    auditing.add_argument(
        '--revise', nargs='*', default=(), choices=['all', *REVISIONS], help='revise the pull in memory first, as push'
    )
    auditing.set_defaults(handler=_audit)

    cleaning = commands.add_parser('clean-backups', help="delete push's backups once its revisions are final")
    cleaning.add_argument('dataset', type=Path, nargs='?', default=DEFAULT_WORKSPACE)
    cleaning.add_argument('--keep-latest', action='store_true', help="keep each task's most recent backup")
    cleaning.set_defaults(handler=_clean_backups)

    finding = commands.add_parser('where', help="links to a document's pages in CVAT, with their jobs' states")
    finding.add_argument(
        'documents', nargs='+', help="gold visualizations (<hash>_layout.html), or the documents' hashes or prefixes"
    )
    finding.add_argument('--page', type=int, nargs='*', default=(), help='only these pages (rows in the visualization)')
    finding.add_argument('--dataset', type=Path, default=DEFAULT_WORKSPACE, help='the workspace holding cvat/')
    _cvat_arguments(finding)
    finding.set_defaults(handler=_where)

    collecting = commands.add_parser('collect', help='turn the CVAT exports into the ground-truth parquet')
    collecting.add_argument('dataset', type=Path, nargs='?', default=DEFAULT_WORKSPACE)
    collecting.add_argument(
        '--workers', type=int, default=16, help='processes rendering the gold visualizations (default: 16)'
    )
    collecting.set_defaults(handler=_collect)

    texting = commands.add_parser(
        'text', help='the gold boxes not transcribed from the page image yet, with a crop of each, into gold_review/'
    )
    texting.add_argument('dataset', type=Path, nargs='?', default=DEFAULT_WORKSPACE)
    texting.set_defaults(handler=_text)

    paging = commands.add_parser(
        'paginate', help='page navigation for gold visualizations made before collect added it'
    )
    paging.add_argument('dataset', type=Path, nargs='?', default=DEFAULT_WORKSPACE)
    paging.set_defaults(handler=_paginate)

    tasks = commands.add_parser('tasks', help="each CVAT task's split and page count, to annotate screening first")
    tasks.add_argument('dataset', type=Path, nargs='?', default=DEFAULT_WORKSPACE)
    tasks.set_defaults(handler=_tasks)
    return parser


def _prepare(args: argparse.Namespace) -> int:
    from experiments.device import free_gpus  # experiments imports pipeline, so not at module level

    workspace = Workspace(args.dataset)
    gpu = args.gpu or next((str(index) for index in free_gpus(0)), None)  # None if nvidia-smi sees none
    prepare(workspace, gpu)
    logger.info('CVAT tasks are in %s; see `annotation --help` for the steps in CVAT', workspace.cvat)
    return 0


def _correct(args: argparse.Namespace) -> int:
    from .corrections import correct

    cvat = Workspace(args.dataset).cvat
    for change, count in sorted(correct(cvat, args.per_task).items()):
        logger.info('%6d  %s', count, change)
    logger.info(
        'upload cvat_tasks/task_XX_corrected.xml to CVAT; what is left to do by hand: %s', cvat / 'corrections_todo.txt'
    )
    return 0


def _cvat_arguments(parser: argparse.ArgumentParser) -> None:
    project = os.environ.get('CVAT_PROJECT')
    parser.add_argument('--host', default=os.environ.get('CVAT_HOST', 'https://app.cvat.ai'), help='the CVAT server')
    parser.add_argument(
        '--project', type=int, default=project, required=not project, help='the project id, from its URL in CVAT'
    )
    parser.add_argument('--org', help="the organization's short name, if the project belongs to one")
    parser.add_argument('--user', help='CVAT user name; else the access token in CVAT_ACCESS_TOKEN')


def _client(args: argparse.Namespace):  # cvat_sdk Client; an optional dependency
    try:
        from cvat_sdk import make_client
    except ImportError:
        raise SystemExit('cvat-sdk is not installed: uv run --with cvat-sdk==2.84.0 python -m annotation ...')
    if args.user:
        client = make_client(args.host, credentials=(args.user, getpass.getpass(f'CVAT password for {args.user}: ')))
    elif token := os.environ.get('CVAT_ACCESS_TOKEN'):
        client = make_client(args.host, access_token=token)
    else:
        raise SystemExit('pass --user, or set CVAT_ACCESS_TOKEN to an access token made in CVAT')
    if args.org:
        client.organization_slug = args.org
    return client


def _upload(args: argparse.Namespace) -> int:
    with _client(args) as client:
        created = upload(Workspace(args.dataset).cvat, client, args.project, args.tasks, args.per_task)
    logger.info('created %d tasks in project %d: %s', len(created), args.project, ', '.join(created) or 'none')
    return 0


def _pull(args: argparse.Namespace) -> int:
    workspace = Workspace(args.dataset)
    with _client(args) as client:
        finished, open_ = pull(workspace.cvat, client, args.project, args.include_open)
    logger.info('%d documents pulled, %d left out: %s', len(finished), len(open_), workspace.zips / PULLED)
    if open_:
        logger.info('left out (a page not in a completed job; see `annotation where`): %s', ', '.join(open_))
    if args.include_open:
        logger.warning('this pull holds unchecked pages; pull again without --include-open before the final collect')
    others = [path.name for path in workspace.zips.glob('*.zip') if path.name != PULLED]
    if others:
        logger.warning('collect also reads these older exports, which may hold unchecked pages: %s', others)
    return 0


def _push(args: argparse.Namespace) -> int:
    from .revisions import REVISIONS, push

    cvat = Workspace(args.dataset).cvat
    revisions = list(REVISIONS.values()) if 'all' in args.revise else [REVISIONS[name] for name in args.revise]
    documents = _hashes(args.documents, cvat) if args.documents else ()
    with _client(args) as client:
        changed = push(cvat, client, args.project, args.host, revisions, args.tasks, args.apply, documents)
    report = cvat / 'push_changes.txt'
    lines = [
        f'{name}  {link}  ' + ', '.join(f'{n} {what}' for what, n in sorted(c.items())) for name, link, c in changed
    ]
    report.write_text(''.join(f'{line}\n' for line in lines), encoding='utf-8')
    for what, count in sorted(sum((c for *_, c in changed), Counter()).items()):
        logger.info('%6d  %s', count, what)
    verb = 'changed in CVAT' if args.apply else 'would change; run again with --apply to import'
    logger.info('%d pages %s: %s', len(changed), verb, report)
    return 0


def _audit(args: argparse.Namespace) -> int:
    from .audit import audit, load, report
    from .revisions import REVISIONS

    workspace = Workspace(args.dataset)
    revisions = list(REVISIONS.values()) if 'all' in args.revise else [REVISIONS[name] for name in args.revise]
    sheets, changes = load(workspace, revisions)
    for what, count in sorted(changes.items()):
        logger.info('%6d  %s', count, what)
    rows, todo = audit(workspace, sheets)
    text = report(rows, todo)
    (workspace.cvat / 'audit.txt').write_text(text, encoding='utf-8')
    print(text.split('\n\n')[0])
    logger.info('%d pages to fix by hand: %s', len(todo), workspace.cvat / 'audit.txt')
    return 0


def _clean_backups(args: argparse.Namespace) -> int:
    from .revisions import clean_backups

    removed, kept = clean_backups(Workspace(args.dataset).cvat, args.keep_latest)
    logger.info('deleted %d backups, kept %d', removed, kept)
    return 0


def _hashes(documents: Sequence[str], cvat: Path) -> set[str]:
    """The hashes naming the CVAT pages of documents given as gold visualizations, hashes or prefixes."""
    wanted = tuple(Path(document).name.removeprefix('doc_').split('_')[0] for document in documents)
    overview = cvat / 'cvat_overview.json'  # the gold's names -> the hashes naming the pages
    named = json.loads(overview.read_text(encoding='utf-8'))['doc_annotations'] if overview.is_file() else []
    return {*wanted, *(entry['doc_hash'] for entry in named if entry['doc_name'].startswith(wanted))}


def _where(args: argparse.Namespace) -> int:
    with _client(args) as client:
        lines = where(client, args.project, args.host, _hashes(args.documents, Workspace(args.dataset).cvat), args.page)
    print('\n'.join(lines) or f'no such page of {", ".join(args.documents)} in project {args.project}')
    return 0


def _collect(args: argparse.Namespace) -> int:
    logger.info('ground truth written to %s', collect(Workspace(args.dataset), args.workers))
    return 0


def _text(args: argparse.Namespace) -> int:
    from .gold import load_gold
    from .gold_text import REVIEW, REVIEWED, merge_transcriptions, write_review

    workspace = Workspace(args.dataset)
    logger.info('%d transcriptions added to %s', merge_transcriptions(workspace), workspace.root / REVIEWED)
    boxes, done, todo = write_review(workspace, load_gold(workspace))
    logger.info(
        '%d boxes with text, %d transcribed, %d to transcribe: %s; transcriptions go in %s',
        boxes, done, len(todo), workspace.root / REVIEW / 'todo.jsonl', workspace.root / REVIEW / 'out',
    )  # fmt: skip
    return 0


def _paginate(args: argparse.Namespace) -> int:
    from .viewer import paginate

    directory = Workspace(args.dataset).gold / 'gt_dataset' / 'visualizations'
    logger.info('added page navigation to %d visualizations in %s', paginate(directory), directory)
    return 0


def _tasks(args: argparse.Namespace) -> int:
    """CVAT names each page image ``doc_<hash>_page_<n>.<ext>``, the hash being the truncated PDF's."""
    from evaluation import split  # evaluation imports this package, so not at module level

    workspace = Workspace(args.dataset)
    source_of = {document['truncated_hash']: hash_id for hash_id, document in workspace.documents().items()}
    for task in sorted(path for path in workspace.cvat.glob('cvat_tasks/task_*') if path.is_dir()):
        pages = Counter(source_of.get(image.name.split('_')[1]) for image in task.glob('doc_*_page_*'))
        splits = '+'.join(sorted({split(hash_id) if hash_id else 'unknown' for hash_id in pages}))
        print(f'{task.name}  {splits:<14}  {sum(pages.values()):>3} pages from {len(pages)} documents')
    return 0
