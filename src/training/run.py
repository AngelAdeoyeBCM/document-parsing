"""Train every trial of a config with k-fold cross-validation by document, logging each to MLflow.

outputs/training/<name>/<trial>/
  config.yaml      what the trial trains with
  folds.json       hash_id -> fold; a fold's model trains on every other fold's documents
  fold_K/          Trainer output; its checkpoint-* are removed once best/ is saved
  fold_K/best/     the fold's best model and processor (Hugging Face format: Docling and `model:` load it)
  fold_K/metrics.json  the best model's scores on the fold's documents
  cv.json          mean and standard deviation of each score over the folds

MLflow: experiment ``training/<task>/<name>``; one parent run per trial (config as params, ``cv/<m>_mean``,
``cv/<m>_std`` and a description with each fold's scores), one nested run per fold with the Trainer's curves.
A finished fold is skipped and an interrupted one resumes from its last checkpoint, so a run can be repeated, or
split over GPUs with ``--trial``/``--fold``.
"""

from __future__ import annotations

import json
import logging
import shutil
import statistics
import subprocess
from collections.abc import Iterable, Mapping
from pathlib import Path

import yaml

from experiments.spec import flatten
from experiments.tracking import KIND, NOTE

from .checkpoints import BEST, FOLDS_FILE, last_checkpoint
from .config import TrainConfig
from .folds import assign_folds
from .tasks import Task, make_task

logger = logging.getLogger(__name__)

CAVEAT = (
    'Each fold model is scored on documents it never trained on. Trials are picked on the same folds that score '
    "them, so the best trial's CV score is a little optimistic."
)


def run(config: TrainConfig, trial: int | None = None, fold: int | None = None) -> None:
    task = make_task(config.task, config.data, config.task_options)
    documents = task.documents()
    documents = dict(sorted(documents.items())[: config.limit]) if config.limit else documents
    folds = assign_folds(documents, config.folds, config.seed)
    for index, trial_config in enumerate(config.trials()):
        if trial is None or index == trial:
            train_trial(trial_config, task, folds, range(config.folds) if fold is None else [fold])


def train_trial(config: TrainConfig, task: Task, folds: Mapping[str, int], which: Iterable[int]) -> None:
    import mlflow

    trial_dir = config.trial_dir
    _claim(trial_dir, config, folds)
    mlflow.set_experiment(f'training/{config.task}/{config.name}')
    with mlflow.start_run(run_id=_parent_run(config, task)) as parent:
        for k in which:
            fold_dir = trial_dir / f'fold_{k}'
            if (fold_dir / BEST).is_dir():
                logger.info('%s: fold %d is done, skipped', config.trial_name, k)
                continue
            eval_ids = sorted(h for h, f in folds.items() if f == k)
            train_ids = sorted(h for h, f in folds.items() if f != k)
            logger.info(
                '%s: fold %d, %d train and %d eval documents', config.trial_name, k, len(train_ids), len(eval_ids)
            )
            with mlflow.start_run(run_name=f'fold_{k}', nested=True, tags={'fold': str(k), 'trial': config.trial_name}):
                metrics = train_fold(config, task, fold_dir, train_ids, eval_ids)
            logger.info('%s: fold %d %s', config.trial_name, k, _format(metrics, config.metric))
        _summarise(config, task, parent.info.run_id)


def train_fold(config: TrainConfig, task: Task, fold_dir: Path, train_ids: list[str], eval_ids: list[str]) -> dict:
    """Train one fold under the active MLflow run; saves ``best/`` and returns its eval scores."""
    from transformers import Trainer, TrainingArguments

    built = task.build(config.model, train_ids, eval_ids)
    defaults = {
        'eval_strategy': 'epoch',
        'save_strategy': 'epoch',
        'logging_steps': 10,
        'save_total_limit': 2,
        'load_best_model_at_end': True,
        'metric_for_best_model': config.metric,
        'report_to': ['mlflow'],  # logs into the active (fold) run, which it neither starts nor ends
        'seed': config.seed,
    }
    args = TrainingArguments(output_dir=str(fold_dir), **{**defaults, **built.args, **config.trainer})
    trainer = (built.trainer_cls or Trainer)(
        model=built.model,
        args=args,
        train_dataset=built.train,
        eval_dataset=built.eval,
        data_collator=built.collator,
        compute_metrics=built.compute_metrics,
        processing_class=built.processor,
    )
    trainer.train(resume_from_checkpoint=last_checkpoint(fold_dir))
    metrics = trainer.evaluate()  # the best checkpoint, reloaded at the end of training
    trainer.save_model(str(fold_dir / BEST))  # with the processor (processing_class)
    (fold_dir / 'metrics.json').write_text(json.dumps(metrics, indent=1), encoding='utf-8')
    for checkpoint in fold_dir.glob('checkpoint-*'):
        shutil.rmtree(checkpoint)  # best/ holds what is kept; a finished fold never resumes
    return metrics


def _claim(trial_dir: Path, config: TrainConfig, folds: Mapping[str, int]) -> None:
    """Bind the trial folder to its folds: new gold changes them, and folds trained on other splits must not mix."""
    path = trial_dir / FOLDS_FILE
    if path.is_file() and json.loads(path.read_text(encoding='utf-8')) != dict(folds):
        raise ValueError(f'{trial_dir} was trained on other folds (the gold changed?): move it away to start afresh')
    trial_dir.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(dict(sorted(folds.items())), indent=1), encoding='utf-8')
    (trial_dir / 'config.yaml').write_text(yaml.safe_dump(config.settings, sort_keys=False), encoding='utf-8')


def _parent_run(config: TrainConfig, task: Task) -> str:
    """The trial's MLflow run: the existing one, so folds run apart still nest under it, else a new one."""
    import mlflow

    client = mlflow.MlflowClient()
    experiment = mlflow.get_experiment_by_name(f'training/{config.task}/{config.name}')
    client.set_experiment_tag(experiment.experiment_id, *KIND)
    trial_dir = config.trial_dir.as_posix()
    for old in client.search_runs([experiment.experiment_id], f"tags.trial_dir = '{trial_dir}'"):
        return old.info.run_id
    tags = {
        'task': config.task,
        'base_model': config.model,
        'trial_dir': trial_dir,
        'folds': str(config.folds),
        'git_commit': _git_commit(),
        **{key: str(value) for key, value in task.summary().items()},
        NOTE: _description(config, task, {}),
    }
    run = client.create_run(experiment.experiment_id, run_name=config.trial_name, tags=tags)
    for key, value in flatten(config.settings).items():
        client.log_param(run.info.run_id, key, str(value)[:6000])
    return run.info.run_id


def _summarise(config: TrainConfig, task: Task, run_id: str) -> None:
    """Write ``cv.json`` and log the CV scores once every fold has finished; update the description either way."""
    import mlflow

    scores = {}
    for k in range(config.folds):
        path = config.trial_dir / f'fold_{k}' / 'metrics.json'
        if path.is_file():
            scores[k] = {m.removeprefix('eval_'): v for m, v in json.loads(path.read_text(encoding='utf-8')).items()}
    client = mlflow.MlflowClient()
    client.set_tag(run_id, NOTE, _description(config, task, scores))
    if len(scores) < config.folds:
        logger.info('%s: %d of %d folds done', config.trial_name, len(scores), config.folds)
        return
    cv = {}
    for name in scores[0]:
        values = [s[name] for s in scores.values() if isinstance(s.get(name), (int, float))]
        if len(values) == config.folds:
            cv[name] = {'mean': statistics.fmean(values), 'std': statistics.stdev(values) if len(values) > 1 else 0.0}
    (config.trial_dir / 'cv.json').write_text(json.dumps(cv, indent=1), encoding='utf-8')
    mlflow.log_metrics({f'cv/{name}_{stat}': value for name, stats in cv.items() for stat, value in stats.items()})
    logger.info('%s: CV %s = %.4f ± %.4f', config.trial_name, config.metric, *cv[config.metric].values())


def _description(config: TrainConfig, task: Task, scores: Mapping[int, Mapping[str, float]]) -> str:
    changes = ', '.join(f'`{key}={value}`' for key, value in config.changes.items()) or 'none (the config as written)'
    lines = [
        (
            f'Fine-tunes `{config.model}` ({config.task}) on the gold with {config.folds}-fold cross-validation by '
            f'document. Trial `{config.trial_name}` of `{config.name}`; sweep values: {changes}.'
        ),
        '',
        CAVEAT,
    ]
    columns = [config.metric, *(m for m in task.report if m != config.metric)]
    if scores:
        rows = [[f'fold {k}', *(_cell(s.get(c)) for c in columns)] for k, s in sorted(scores.items())]
        if len(scores) == config.folds:
            rows.append(['**mean**', *(_cell(_mean(scores, c)) for c in columns)])
        lines += ['', '| | ' + ' | '.join(columns) + ' |', '|' + ' --- |' * (len(columns) + 1)]
        lines += ['| ' + ' | '.join(row) + ' |' for row in rows]
    return '\n'.join(lines)


def _mean(scores: Mapping[int, Mapping[str, float]], name: str) -> float | None:
    values = [s[name] for s in scores.values() if name in s]
    return statistics.fmean(values) if len(values) == len(scores) else None


def _cell(value: float | None) -> str:
    return '' if value is None else f'{value:.3f}'


def _format(metrics: Mapping[str, float], metric: str) -> str:
    return f'{metric} = {metrics.get(f"eval_{metric}", float("nan")):.4f}'


def _git_commit() -> str:
    try:
        return subprocess.run(['git', 'rev-parse', 'HEAD'], capture_output=True, text=True, check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return ''
