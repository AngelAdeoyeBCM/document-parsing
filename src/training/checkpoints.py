"""Where a model is loaded from and where a fold resumes.

A model source is any of:
- a Hugging Face repo id, e.g. ``docling-project/docling-layout-heron``, used as is;
- a model folder holding ``config.json``: a fold's ``best/`` or a Trainer ``checkpoint-*``;
- a fold folder (``<trial>/fold_K``), meaning its ``best/``.
A trial folder holds one model per fold, so it is resolved per fold (``fold_model``), never here.
"""

from __future__ import annotations

import json
from pathlib import Path

BEST = 'best'
FOLDS_FILE = 'folds.json'


def resolve(source: str | Path) -> str:
    """The path or repo id to pass to ``from_pretrained``."""
    path = Path(source)
    if not path.exists():
        return str(source)  # a repo id
    if (path / BEST / 'config.json').is_file():
        return str(path / BEST)
    if (path / 'config.json').is_file():
        return str(path)
    if (path / FOLDS_FILE).is_file():
        raise ValueError(f'{path} is a trial folder with one model per fold: name a fold, e.g. {path / "fold_0"}')
    raise FileNotFoundError(f'{path} holds no model (no config.json, nor {BEST}/config.json)')


def fold_model(trial_dir: Path, hash_id: str) -> Path:
    """The best model of the fold that held ``hash_id`` out: the one that never trained on that document."""
    folds = json.loads((trial_dir / FOLDS_FILE).read_text(encoding='utf-8'))
    if hash_id not in folds:
        raise KeyError(f'{hash_id} is not in {trial_dir / FOLDS_FILE}: no fold model held it out')
    return trial_dir / f'fold_{folds[hash_id]}' / BEST


def last_checkpoint(fold_dir: Path) -> str | None:
    """The latest ``checkpoint-*`` in the fold's folder, to resume from; None to start afresh."""
    from transformers.trainer_utils import get_last_checkpoint

    return get_last_checkpoint(str(fold_dir)) if fold_dir.is_dir() else None
