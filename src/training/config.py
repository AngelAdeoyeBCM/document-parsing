"""A training config (YAML) and the trials its sweep expands to.

```yaml
name: heron_cv
task: layout                                  # see tasks.make_task
model: docling-project/docling-layout-heron   # HF repo id, a model folder, or a trial folder (its fold's best/)
data: data/annotation                         # annotation workspace
folds: {k: 5, seed: 0}
output: outputs/training
metric: map                                   # picks each fold's best checkpoint and ranks trials (eval_<metric>)
limit: 4                                      # optional: the first N documents only, for a smoke test
task_options: {freeze_backbone: false}        # passed to the task
trainer: {learning_rate: 5.0e-5, ...}         # passed verbatim to TrainingArguments
sweep: {learning_rate: [2.0e-5, 1.0e-4]}      # grid: each point is one trial of k fold runs
```
A trial's folder is named after the values the sweep sets plus a hash of its whole config, so changing any setting
gives a new folder instead of resuming a run trained under other settings.
"""

from __future__ import annotations

import hashlib
import itertools
import json
from collections.abc import Mapping
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from typing import Any

import yaml


@dataclass(frozen=True)
class TrainConfig:
    name: str
    task: str
    model: str
    data: Path
    output: Path = Path('outputs/training')
    folds: int = 5
    seed: int = 0
    metric: str = 'map'
    limit: int | None = None  # train on the first N documents only, for smoke tests
    task_options: Mapping[str, Any] = field(default_factory=dict)
    trainer: Mapping[str, Any] = field(default_factory=dict)
    sweep: Mapping[str, list[Any]] = field(default_factory=dict)
    changes: Mapping[str, Any] = field(default_factory=dict)  # what the sweep set on this trial

    @classmethod
    def load(cls, path: Path) -> TrainConfig:
        raw = yaml.safe_load(path.read_text(encoding='utf-8'))
        folds = raw.pop('folds', None) or {}
        return cls(
            **{key: value for key, value in raw.items() if key not in ('data', 'output')},
            data=Path(raw['data']),
            output=Path(raw.get('output', 'outputs/training')),
            folds=folds.get('k', 5),
            seed=folds.get('seed', 0),
        )

    def trials(self) -> list[TrainConfig]:
        """One config per point of the sweep grid, its values set on ``trainer``; the config itself without one."""
        keys = list(self.sweep)
        return [
            replace(self, trainer={**self.trainer, **changes}, sweep={}, changes=changes)
            for changes in (dict(zip(keys, values, strict=True)) for values in itertools.product(*self.sweep.values()))
        ]

    @property
    def settings(self) -> dict[str, Any]:
        """What the trial trains with, as written to its ``config.yaml``."""
        settings = asdict(self)
        settings.pop('sweep')
        return json.loads(json.dumps(settings, default=str))

    @property
    def trial_name(self) -> str:
        digest = hashlib.sha256(json.dumps(self.settings, sort_keys=True).encode()).hexdigest()[:6]
        label = ','.join(f'{_short(key)}={value}' for key, value in self.changes.items())
        return f'{label}_{digest}' if label else digest

    @property
    def trial_dir(self) -> Path:
        return self.output / self.name / self.trial_name


def _short(key: str) -> str:
    """``learning_rate`` -> ``lr``, ``num_train_epochs`` -> ``nte``: keeps trial names short but recognisable."""
    return key if '_' not in key else ''.join(part[0] for part in key.split('_'))
