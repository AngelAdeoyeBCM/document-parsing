from __future__ import annotations

from pathlib import Path

import pytest

from tagging.taxonomy.loader import TaskLoader
from tagging.taxonomy.types import ExtractionTask, LabelSpec, merge_extraction

CONFIGS = Path(__file__).parents[1] / 'configs'
EXTRACTION_FILES = sorted((CONFIGS / 'extraction').glob('*.yaml'))
TASK_FILES = EXTRACTION_FILES + sorted((CONFIGS / 'classification').glob('*.yaml'))
ENTITY_TYPES = {
    'person',
    'organization',
    'instrument',
    'macro_variable',
    'macro_indicator',
    'policy',
    'geography',
    'event',
}


def _extraction_tasks() -> dict[str, ExtractionTask]:
    tasks = [TaskLoader.load(path) for path in EXTRACTION_FILES]
    return {task.id: task for task in tasks}


@pytest.mark.parametrize('path', TASK_FILES, ids=lambda path: f'{path.parent.name}/{path.name}')
def test_every_task_loads_and_round_trips(path: Path, tmp_path: Path) -> None:
    task = TaskLoader.load(path)
    TaskLoader.save(task, tmp_path / path.name)
    assert TaskLoader.load(tmp_path / path.name) == task


def test_one_extraction_task_per_entity_type() -> None:
    tasks = _extraction_tasks()
    assert set(tasks) == ENTITY_TYPES
    assert all(isinstance(task, ExtractionTask) for task in tasks.values())


def test_extraction_tasks_merge_into_one_label_set() -> None:
    tasks = _extraction_tasks()
    merged = merge_extraction(list(tasks.values()))  # raises on a display name used by two types
    assert len(merged.active_labels) == sum(len(task.active_labels) for task in tasks.values())
    assert all(label.threshold is not None for label in merged.labels.values())
    assert merged.labels['organization.central_bank'].name == 'central bank'


def test_merge_rejects_a_display_name_shared_by_two_types() -> None:
    label = LabelSpec(name='other', description='Anything else.')
    first = ExtractionTask(id='person', version='1', labels={'other': label})
    second = ExtractionTask(id='organization', version='1', labels={'other': label})
    with pytest.raises(ValueError, match="'other' is in both 'person' and 'organization'"):
        merge_extraction([first, second])


def test_macro_families_are_shared() -> None:
    tasks = _extraction_tasks()
    assert set(tasks['macro_variable'].labels) == set(tasks['macro_indicator'].labels)


def test_every_active_theme_has_a_group() -> None:
    task = TaskLoader.load(CONFIGS / 'classification' / 'theme.yaml')
    assert all(label.group for label in task.labels.values() if label.is_active)


def test_invalid_label_is_reported_with_its_location() -> None:
    taxonomy = {'version': '1', 'id': 'x', 'type': 'extraction', 'labels': {'a': {'name': 'A', 'status': 'active'}}}
    ok, errors = TaskLoader.validate(taxonomy, 'x.yaml')
    assert not ok
    assert 'x.yaml: labels.a.description' in errors[0]
