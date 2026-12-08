"""Log a stage's experiments to MLflow: one MLflow experiment per experiment, one MLflow run per row.

The description of each experiment and run (``mlflow.note.content``) is the markdown from ``describe.py``.
Re-logging a run directory replaces its earlier MLflow run, so the table never shows duplicates. The overview
experiment holds one ``dashboard`` run whose artifacts are the charts of ``charts.py``, all in ``dashboard.html``.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime

from evaluation import EVALUATION_DIR

from .describe import (
    experiment_description,
    experiment_name,
    glossary,
    overview_name,
    run_description,
    scorecard,
    stage_overview,
)
from .results import CLEAN_STRATUM, ArmResult
from .spec import Experiment, Spec

NOTE = 'mlflow.note.content'  # rendered as the description in the MLflow UI
KIND = ('mlflow.experimentKind', 'custom_model_development')  # open in the UI's run table, not the GenAI view


def log_overview(spec: Spec, scorecard: Sequence[tuple[str, list[str]]] = ()) -> str:
    import mlflow  # optional dependency: only logging needs it

    experiment_id = mlflow.set_experiment(overview_name(spec)).experiment_id
    client = mlflow.MlflowClient()
    client.set_experiment_tag(experiment_id, *KIND)
    client.set_experiment_tag(experiment_id, 'stage', spec.stage)
    client.set_experiment_tag(experiment_id, NOTE, stage_overview(spec, scorecard))
    return experiment_id


def log_experiment(spec: Spec, experiment: Experiment, results: Sequence[ArmResult]) -> str:
    """Log every parsed row and the experiment's description; returns the MLflow experiment id."""
    import mlflow

    client = mlflow.MlflowClient()
    experiment_id = mlflow.set_experiment(experiment_name(spec, experiment)).experiment_id
    changed = spec.changed(experiment)
    for result in results:
        if result.status != 'ok':
            continue
        arm, run_dir = result.arm, result.arm.run_dir.as_posix()
        for old in client.search_runs([experiment_id], f"tags.run_dir = '{run_dir}'"):
            client.delete_run(old.info.run_id)
        options = arm.resolved_options()
        missing = 'n/a' if arm.role == 'reference' else 'default'
        tags = {
            'stage': spec.stage,
            'experiment': experiment.id,
            'role': arm.role,
            'row': arm.name,
            'run_dir': run_dir,
            NOTE: run_description(spec, experiment, result),
        }
        with mlflow.start_run(experiment_id=experiment_id, run_name=arm.name):
            mlflow.set_tags(tags | {f'verdict/{r["metric"]}': r['verdict'] for r in _overall(result)})
            mlflow.log_params({**result.params, **{f'iv.{key}': options.get(key, missing) for key in changed}})
            mlflow.log_metrics(_metrics(result))
            mlflow.log_artifacts(str(arm.run_dir / EVALUATION_DIR), artifact_path=EVALUATION_DIR)
            if (arm.run_dir / 'settings.json').is_file():
                mlflow.log_artifact(str(arm.run_dir / 'settings.json'))
            mlflow.log_dict(dict(arm.raw), 'config.yaml')
            if result.comparison:
                columns = list(result.comparison[0])
                mlflow.log_table({c: [row[c] for row in result.comparison] for c in columns}, 'comparison.json')
    client.set_experiment_tag(experiment_id, *KIND)
    client.set_experiment_tag(experiment_id, 'stage', spec.stage)
    client.set_experiment_tag(experiment_id, 'experiment', experiment.id)
    client.set_experiment_tag(experiment_id, NOTE, experiment_description(spec, experiment, results))
    return experiment_id


def log_dashboard(
    spec: Spec,
    experiments: Sequence[tuple[Experiment, Sequence[ArmResult]]],
    noise: dict[str, float] | None = None,
    seed: int = 0,
) -> str:
    """Replace the overview's ``dashboard`` run: the Docling-vs-pypdf scorecard, the scoreboard and each experiment's
    chart, as PNGs and as one page."""
    import mlflow

    from .charts import dashboard_html, experiment_chart, scoreboard
    from .results import best_levers, garble_sources, head_to_head

    card: list[tuple[str, list[str]]] = []
    status: list[tuple[str, object]] = []
    if spec.headline and spec.references and spec.reference_arms()[0].parsed and spec.base_arm().parsed:
        reference, docling = head_to_head(spec, seed, noise)
        card = scorecard(spec, reference, docling, best_levers(spec, experiments))
        params = docling.params
        status = [('Documents', params.get('documents')), ('Pages', params.get('pages')),
                  ('Gold pages', params.get('gold_pages')), ('Split', spec.split),
                  ('Updated', f'{datetime.now():%Y-%m-%d %H:%M}')]  # fmt: skip
    experiment_id = log_overview(spec, card)
    client = mlflow.MlflowClient()
    for old in client.search_runs([experiment_id], "tags.dashboard = 'true'"):
        client.delete_run(old.info.run_id)
    charts = {}
    for e, results in experiments:
        if any(r.comparison for r in results):
            charts[e.id] = (f'{e.id} · {e.title}', e.question, e.findings, experiment_chart(spec, e, results))
    charts['scoreboard'] = ('All levers against B0', spec.aim, '', scoreboard(spec, experiments))
    with mlflow.start_run(experiment_id=experiment_id, run_name='dashboard') as run:
        mlflow.set_tags({'dashboard': 'true', NOTE: 'Open **dashboard.html** under Artifacts.'})
        for name, (*_, figure) in charts.items():
            mlflow.log_figure(figure, f'{name}.png')
        garbling = garble_sources(spec, experiments)
        page = dashboard_html(spec, card, status, list(charts.values()), glossary(spec, spec.metrics), garbling)
        if garbling[1]:
            header, rows = garbling
            mlflow.log_table({c: [row[i] for row in rows] for i, c in enumerate(header)}, 'garbling.json')
        mlflow.log_text(page, 'dashboard.html')
    return run.info.run_id


def _metrics(result: ArmResult) -> dict[str, float]:
    """Means, then each metric's gain over the control (``gain/<m>``, positive = better; see results.py) and the
    same without the garbled documents (``gain_clean_text/<m>``)."""
    clean = [row for row in result.comparison if row['stratum'] == CLEAN_STRATUM]
    return (
        dict(result.means)
        | {f'gain/{row["metric"]}': row['gain'] for row in _overall(result)}
        | {f'gain_{CLEAN_STRATUM}/{row["metric"]}': row['gain'] for row in clean}
    )


def _overall(result: ArmResult) -> list[dict]:
    return [row for row in result.comparison if row['stratum'] == 'all']
