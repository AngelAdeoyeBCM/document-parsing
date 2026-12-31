"""End-to-end inference: document-level tasks, compiled once into one schema, extracted many times."""

from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path
from typing import TYPE_CHECKING

from ..taxonomy.loader import TaskLoader
from ..taxonomy.schema import SchemaBuilder
from ..taxonomy.types import ClassificationTask, ExtractionTask

if TYPE_CHECKING:
    from gliner2.inference.engine import GLiNER2


class InferencePipeline:
    """Compile the given document-level tasks (entity types, themes) into one schema, then extract.

    Entity results are keyed by label display name; ``merge_extraction`` maps each back to its type.
    """

    def __init__(self, model: GLiNER2, task_paths: Iterable[Path]) -> None:
        self._model = model
        task_paths = list(task_paths)
        tasks = [TaskLoader.load(path) for path in task_paths]
        for path, task in zip(task_paths, tasks, strict=True):
            # Structured tasks run per claim span, not on the whole text.
            if not isinstance(task, ExtractionTask | ClassificationTask):
                raise TypeError(f'{path}: {task.id!r} is not a document-level task')
        self._schema = SchemaBuilder(model).build(tasks)

    def extract(self, text: str, **kwargs: object) -> dict:
        """Run extraction and classification for every compiled task against ``text``."""
        return self._model.extract(text, self._schema, **kwargs)
