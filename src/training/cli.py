"""Fine-tune a model on the gold, one MLflow run per trial of the config's sweep.

    uv run training run configs/training/heron_cv.yaml               # every trial, every fold
    uv run training run configs/training/heron_cv.yaml --list        # the trials, their folders and progress
    CUDA_VISIBLE_DEVICES=1 uv run training run <config> --trial 0 --fold 2   # one fold, e.g. one per GPU

Repeat a command to carry on: finished folds are skipped and an interrupted fold resumes from its last checkpoint.
Review in MLflow under ``training/<task>/<name>``, sorted by ``cv/<metric>_mean``.
"""

from __future__ import annotations

import argparse
import logging
from collections.abc import Sequence
from pathlib import Path

from .checkpoints import BEST
from .config import TrainConfig


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog='training', description=__doc__, formatter_class=argparse.RawTextHelpFormatter
    )
    commands = parser.add_subparsers(required=True)
    run = commands.add_parser('run', help="train every trial of the config's sweep, k folds each")
    run.add_argument('config', type=Path, help='e.g. configs/training/heron_cv.yaml')
    run.add_argument('--trial', type=int, help='only this trial (its index in --list)')
    run.add_argument('--fold', type=int, help='only this fold')
    run.add_argument('--list', action='store_true', help='list the trials and how many folds each has finished')
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(name)s: %(message)s')
    logging.getLogger('docling_core.types.doc.items.picture.picture').setLevel(logging.WARNING)  # once per picture

    config = TrainConfig.load(args.config)
    if args.list:
        for index, trial in enumerate(config.trials()):
            done = sum((trial.trial_dir / f'fold_{k}' / BEST).is_dir() for k in range(trial.folds))
            print(f'{index}  {trial.trial_dir.as_posix()}  {done}/{trial.folds} folds')
        return 0
    from .run import run as train  # torch, transformers and mlflow load only to train

    train(config, args.trial, args.fold)
    return 0
