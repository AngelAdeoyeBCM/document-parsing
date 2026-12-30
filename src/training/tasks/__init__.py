"""What a task (a model family and its data) gives the shared training run.

A task is built once per run, from the data folder and the config's ``task_options``, and then builds one model and
dataset pair per fold. Adding GLiNER means adding a task here; config, folds, checkpoints and logging stay as they are.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol


@dataclass
class Built:
    """One fold's model, processor and data, ready for a Trainer."""

    model: Any
    processor: Any  # saved beside the model, so the fold's best/ loads on its own
    train: Any  # torch Datasets
    eval: Any
    collator: Callable[[list[Any]], Any]
    compute_metrics: Callable[[Any], dict[str, float]]
    args: Mapping[str, Any] = field(default_factory=dict)  # TrainingArguments the task needs; the config's win
    trainer_cls: type | None = None  # None: transformers.Trainer


class Task(Protocol):
    report: tuple[str, ...]  # metrics shown per fold in the trial's description, after the config's metric

    def documents(self) -> dict[str, dict[str, Any]]:
        """hash_id -> dataset entry (``Dataset.documents()``) of the documents there is ground truth for."""

    def summary(self) -> dict[str, int]:
        """Counts tagged on each trial's MLflow run, e.g. gold documents and pages."""

    def build(self, model: str, train_ids: Iterable[str], eval_ids: Iterable[str]) -> Built: ...


def make_task(name: str, data: Path, options: Mapping[str, Any]) -> Task:
    if name == 'layout':
        from .layout import Layout

        return Layout(data, **options)
    raise ValueError(f'unknown task {name!r}; known: layout')
