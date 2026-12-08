from __future__ import annotations

import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

from evaluation.score import EVALUATION_DIR, write_csv
from experiments import Spec
from experiments.describe import experiment_description, stage_overview
from experiments.results import ArmResult, _orient, evaluate, judge, noise_floor
from experiments.spec import MetricInfo


def _write_yaml(path: Path, raw: dict) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(raw), encoding='utf-8')
    return path


@pytest.fixture
def spec_path(tmp_path: Path) -> Path:
    def run_config(name: str, parser: dict) -> Path:
        raw = {
            'name': name,
            'input': {'directory': 'storage'},
            'output': (tmp_path / name).as_posix(),
            'parser': parser,
        }
        return _write_yaml(tmp_path / f'{name}.yaml', raw)

    base = run_config('b0', {'name': 'docling', 'options': {'do_ocr': False, 'layout_model': 'layout_heron_default'}})
    reference = run_config('p0', {'name': 'pypdf'})
    return _write_yaml(
        tmp_path / 'spec.yaml',
        {
            'stage': '1.1',
            'title': 'Text-only extraction',
            'hypothesis': 'Docling body text is cleaner than pypdf.',
            'targets': {'C': 'Body text'},
            'headline': ['body.loss'],
            'base_config': base.as_posix(),
            'references': [reference.as_posix()],
            'output': (tmp_path / 'stage').as_posix(),
            'configs': (tmp_path / 'configs').as_posix(),
            'metrics': {'body.loss': {'label': 'Loss rate', 'target': 'C', 'gold': True}, 'layout.f1': {'target': 'B', 'better': 'higher'}},
            'experiments': [
                {'id': 'E1', 'title': 'Backend', 'variants': {'pypdfium2': {'backend': 'pypdfium2'}}, 'metrics': ['body.loss']},
                {
                    'id': 'E2',
                    'title': 'Assemble and tables',
                    'variants': {
                        'separators': {'use_reading_order_separators': False},
                        'no_tables': {'overrides': {'do_table_structure': False}},
                    },
                    'metrics': ['body.loss'],
                },
                {'id': 'E8', 'title': 'Validate', 'split': 'holdout', 'variants': {'best': {'from': 'E1.pypdfium2'}}},
            ],
        },
    )  # fmt: skip


def test_variants_change_options_on_the_current_best(spec_path: Path) -> None:
    spec = Spec.load(spec_path)
    e1, e2, e8 = spec.experiments
    assert spec.control(e1).name == 'b0' and spec.best_from(e1) is None
    pypdfium2 = spec.variant(e1, 'pypdfium2')
    assert pypdfium2.options == {'do_ocr': False, 'layout_model': 'layout_heron_default', 'backend': 'pypdfium2'}
    assert pypdfium2.run_dir.parent == spec.output and pypdfium2.run_dir.name.startswith('e1_pypdfium2_')
    assert spec.changed(e1) == ['backend']
    assert spec.split_of(e8) == 'holdout' and spec.split_of(e1) == 'screen'
    assert spec.variant(e8, 'best').run_dir == pypdfium2.run_dir  # reuses E1's run
    assert [arm.role for arm in spec.arms(e2)] == ['reference', 'control', 'variant', 'variant']

    raw = yaml.safe_load(spec_path.read_text(encoding='utf-8'))
    raw['experiments'][0]['winner'] = 'pypdfium2'
    spec_path.write_text(yaml.safe_dump(raw), encoding='utf-8')
    spec = Spec.load(spec_path)
    e1, e2, _ = spec.experiments
    assert spec.control(e2).run_dir == pypdfium2.run_dir and spec.best_from(e2) == e1  # E1's winner is E2's control
    no_tables = spec.variant(e2, 'no_tables')
    assert no_tables.options['backend'] == 'pypdfium2' and no_tables.options['overrides.do_table_structure'] is False
    assert set(spec.changed(e2)) == {'use_reading_order_separators', 'overrides.do_table_structure'}
    other = spec.variant(e2, 'separators')
    assert other.run_dir != no_tables.run_dir and 'overrides.do_table_structure' not in other.options


def test_control_base_ignores_winners_and_a_named_control_waits_for_its_winner(spec_path: Path) -> None:
    from experiments import NoWinnerYet
    from experiments.cli import _ready

    raw = yaml.safe_load(spec_path.read_text(encoding='utf-8'))
    raw['experiments'][1]['control'] = 'base'
    raw['experiments'][2]['control'] = 'E1'
    spec_path.write_text(yaml.safe_dump(raw), encoding='utf-8')
    spec = Spec.load(spec_path)
    e1, e2, e8 = spec.experiments
    with pytest.raises(NoWinnerYet):
        spec.control(e8)
    assert _ready(spec, []) == [e1, e2]  # E8 waits for E1's winner
    before = spec.variant(e2, 'separators').run_dir

    raw['experiments'][0]['winner'] = 'pypdfium2'
    spec_path.write_text(yaml.safe_dump(raw), encoding='utf-8')
    spec = Spec.load(spec_path)
    e1, e2, e8 = spec.experiments
    assert spec.control(e2).name == 'b0' and spec.variant(e2, 'separators').run_dir == before  # runs stay valid
    assert spec.control(e8).run_dir == spec.variant(e1, 'pypdfium2').run_dir and spec.best_from(e8) == e1


def _row(metric: str, diff: float, low: float, high: float, stratum: str = 'all') -> dict[str, str]:
    counts = {'higher': '1', 'equal': '0', 'lower': '2'}
    return {'metric': metric, 'stratum': stratum, 'documents': '2', 'pages': '3', 'diff': diff, 'low': low, 'high': high} | counts  # fmt: skip


def test_differences_become_gains_where_positive_is_better() -> None:
    loss = _orient(_row('body.loss', -0.02, -0.03, -0.01), MetricInfo('body.loss', 'Loss'), 0.1)
    assert loss['gain'] == pytest.approx(2.0) and (loss['low'], loss['high']) == pytest.approx((1.0, 3.0))
    assert loss['verdict'] == 'better'
    assert _orient(_row('body.loss', 0.0, -0.01, 0.01), MetricInfo('body.loss', 'Loss'), 0.1)['verdict'] == 'same'
    f1 = _orient(_row('layout.f1', -0.1, -0.2, -0.05), MetricInfo('layout.f1', 'F1', better='higher'), 0.8)
    assert f1['gain'] == pytest.approx(-10.0) and f1['verdict'] == 'worse'
    time = _orient(_row('seconds', 0.5, 0.25, 0.75), MetricInfo('seconds', 'Time', unit='seconds'), 2.0)
    assert time['gain'] == pytest.approx(-25.0) and (time['low'], time['high']) == pytest.approx((-37.5, -12.5))


def test_gains_inside_the_noise_floor_are_the_same() -> None:
    def result(role: str, *rows: dict) -> ArmResult:
        return ArmResult(arm=SimpleNamespace(role=role), status='ok', comparison=list(rows))

    def gain(gain: float, low: float, high: float, stratum: str = 'all') -> dict:
        return {'metric': 'body.loss', 'stratum': stratum, 'gain': gain, 'low': low, 'high': high}

    rerun = [
        result('variant', gain(0.3, -0.2, 0.8), gain(5.0, -9.0, 9.0, 'tables')),
        result('reference', gain(9, 8, 10)),
    ]
    assert noise_floor(rerun) == {'body.loss': 0.8}  # the re-run's overall interval only
    results = [result('variant', gain(0.6, 0.1, 1.1), gain(2.0, 1.0, 3.0), gain(-2.0, -3.0, -1.0))]
    judge(results, noise_floor(rerun))
    assert [row['verdict'] for row in results[0].comparison] == ['same', 'better', 'worse']


def _fake_run(run_dir: Path, loss: list[float], config: dict) -> None:
    """A parsed and scored run: run.jsonl, then evaluation files written after it."""
    run_dir.mkdir(parents=True, exist_ok=True)
    record = {'status': 'ok', 'parser': {'name': 'docling', 'config': config}}
    (run_dir / 'run.jsonl').write_text(json.dumps(record) + '\n', encoding='utf-8')
    rows = [{'doc_id': d, 'page': 1, 'split': 'screen', 'body.loss': v} for d, v in zip('abc', loss, strict=True)]
    write_csv(rows, run_dir / EVALUATION_DIR / 'pages.csv')
    mean = sum(loss) / len(loss)
    metrics = {'body.loss': mean, 'screen/body.loss': mean, 'screen/body.leak': 0.05}
    (run_dir / EVALUATION_DIR / 'metrics.json').write_text(json.dumps(metrics), encoding='utf-8')
    (run_dir / EVALUATION_DIR / 'params.json').write_text(json.dumps({'run': run_dir.name}), encoding='utf-8')


def test_runs_scored_before_the_gold_changed_are_scored_again(spec_path: Path) -> None:
    spec = Spec.load(spec_path)
    e1 = spec.experiments[0]
    arms = [spec.reference_arms()[0], spec.control(e1), spec.variant(e1, 'pypdfium2')]
    for arm in arms:
        _fake_run(arm.run_dir, [0.3, 0.3, 0.3], {})
        os.utime(arm.run_dir / 'run.jsonl', (1000, 1000))
        os.utime(arm.run_dir / EVALUATION_DIR / 'metrics.json', (2000, 2000))  # scored after parsing

    scored: list[Path] = []
    evaluate(spec, e1, score=scored.append, gold_time=1500)  # gold older than every score
    assert scored == []
    evaluate(spec, e1, score=scored.append, gold_time=3000)  # gold collected since
    assert scored == [arm.run_dir for arm in arms]


def test_log_experiment_to_mlflow(spec_path: Path, tmp_path: Path, monkeypatch) -> None:
    mlflow = pytest.importorskip('mlflow')
    from experiments.tracking import log_dashboard, log_experiment

    spec = Spec.load(spec_path)
    e1 = spec.experiments[0]
    control, variant = spec.control(e1), spec.variant(e1, 'pypdfium2')
    _fake_run(spec.reference_arms()[0].run_dir, [0.5, 0.5, 0.5], {})
    _fake_run(control.run_dir, [0.3, 0.3, 0.3], {'backend': 'docling_parse', 'do_ocr': False})
    _fake_run(variant.run_dir, [0.2, 0.2, 0.25], {'backend': 'pypdfium2', 'do_ocr': False})
    results = evaluate(spec, e1, score=lambda run: pytest.fail(f'{run} is already scored'))
    assert [r.status for r in results] == ['ok', 'ok', 'ok'] and results[1].comparison == []  # the control

    description = experiment_description(spec, e1, results)
    assert '## Controls held fixed' in description and '| `do_ocr` | `false` |' in description
    assert '`backend`: `default` → `pypdfium2`' in description  # set on the variant only
    assert '## Experiments' in stage_overview(spec)
    assert stage_overview(spec).index('`layout.f1`') < stage_overview(spec).index('`body.loss`')  # B before C
    assert '| Body text | `body.loss` | Loss rate |' in description

    monkeypatch.setenv('MLFLOW_TRACKING_URI', (tmp_path / 'mlruns').as_uri())
    monkeypatch.setenv('MLFLOW_ALLOW_FILE_STORE', 'true')
    for _ in range(2):  # logging again replaces the runs
        experiment_id = log_experiment(spec, e1, results)
        log_dashboard(spec, [(e1, results)])

    client = mlflow.MlflowClient()
    assert client.get_experiment(experiment_id).name == 'stage-1.1/E1 Backend'
    assert '# E1 · Backend' in client.get_experiment(experiment_id).tags['mlflow.note.content']
    runs = {run.info.run_name: run for run in client.search_runs([experiment_id])}
    assert set(runs) == {'p0', 'b0', 'pypdfium2'}
    logged = runs['pypdfium2'].data
    assert logged.tags['role'] == 'variant' and logged.tags['verdict/body.loss'] == 'better'
    assert logged.params['iv.backend'] == 'pypdfium2' and runs['b0'].data.params['iv.backend'] == 'docling_parse'
    assert runs['p0'].data.params['iv.backend'] == 'n/a'
    assert logged.metrics['gain/body.loss'] == pytest.approx(25 / 3)  # pp: the loss fell by 8.3 points
    artifacts = {item.path for item in client.list_artifacts(runs['pypdfium2'].info.run_id)}
    assert {'evaluation', 'config.yaml', 'comparison.json'} <= artifacts
    overview = mlflow.get_experiment_by_name('stage-1.1/00 overview')
    dashboards = client.search_runs([overview.experiment_id])
    assert [run.info.run_name for run in dashboards] == ['dashboard']  # logging again replaces it
    charts = {item.path for item in client.list_artifacts(dashboards[0].info.run_id)}
    assert charts == {'dashboard.html', 'scoreboard.png', 'E1.png'}
    # Docling (B0, 30% loss) against pypdf (P0, 50%): +20 pp; the best lever on B0 is E1 pypdfium2 (+8.3 pp).
    row = (
        '| Body text | Loss rate ↓ |  | 50.0% | 30.0% | +20.0 pp [+20.0, +20.0] ✓ | n/a | E1 pypdfium2: 21.7% (+8.3 pp'
    )
    assert row in overview.tags['mlflow.note.content']
    page = (Path(mlflow.artifacts.download_artifacts(run_id=dashboards[0].info.run_id, artifact_path='dashboard.html'))
            .read_text(encoding='utf-8'))  # fmt: skip
    assert 'Docling body text is cleaner than pypdf.' in page and '<tr class="better"><td>Loss rate ↓</td>' in page


def test_free_gpus_are_those_with_room_most_free_first(monkeypatch) -> None:
    from experiments import device

    monkeypatch.setattr(device, 'gpu_memory', lambda: {0: (100, 400), 1: (300, 400), 2: (250, 400)})
    assert device.free_gpus(min_free=0.5) == [1, 2]  # GPU 0 is three-quarters full
    assert device.free_gpus(min_free=0.2) == [1, 2, 0]
    monkeypatch.setattr(device, 'gpu_memory', dict)  # no nvidia-smi
    assert device.free_gpus() == []


def test_strata_tag_documents_and_gold_pages() -> None:
    from docling_core.types.doc import BoundingBox, DocItemLabel, DoclingDocument, ProvenanceItem, Size, TableData

    from experiments.strata import strata_rows

    def prov(page: int, left: float, top: float, right: float, bottom: float) -> ProvenanceItem:
        box = BoundingBox(l=left, t=top, r=right, b=bottom).to_bottom_left_origin(100)
        return ProvenanceItem(page_no=page, bbox=box, charspan=(0, 1))

    gold = DoclingDocument(name='g')
    for page in (1, 2, 3):
        gold.add_page(page_no=page, size=Size(width=100, height=100))
    gold.add_text(DocItemLabel.TEXT, 'left column', prov=prov(1, 5, 10, 45, 60))
    gold.add_text(DocItemLabel.TEXT, 'right column', prov=prov(1, 55, 20, 95, 70))  # side by side: multi_column
    gold.add_table(data=TableData(), prov=prov(1, 5, 80, 95, 95))
    chart = gold.add_picture(prov=prov(2, 5, 5, 95, 60))
    gold.add_text(
        DocItemLabel.TEXT, ' '.join(f'{2000 + y}' for y in range(20)), parent=chart, prov=prov(2, 5, 50, 95, 55)
    )
    gold.add_text(DocItemLabel.TEXT, 'one column', prov=prov(3, 5, 5, 95, 50))
    documents = {
        'h1': {'source': 'bank/a.pdf', 'stratum': {'density': 'dense', 'imagery': 'illustrated'}},
        'h2': {'source': 'bank/b.pdf', 'stratum': {'density': 'light', 'imagery': 'text'}},
    }
    pypdf = [
        {'doc_id': 'a', 'extracted.garbled_doc_pages': '0.0'},
        {'doc_id': 'b', 'extracted.garbled_doc_pages': '0.0'},
    ]
    docling = [{'doc_id': 'b', 'extracted.garbled_doc_pages': '1.0'}]  # garbled by any run: garbled_text
    rows = strata_rows(documents, {'h1': gold}, [pypdf, docling])
    assert rows == [
        {'doc_id': 'a', 'page': '', 'tags': 'density_dense imagery_illustrated clean_text'},
        {'doc_id': 'a', 'page': 1, 'tags': 'multi_column tables'},
        {'doc_id': 'a', 'page': 2, 'tags': 'chart_text'},  # page 3 has no tag, so no row
        {'doc_id': 'b', 'page': '', 'tags': 'density_light imagery_text garbled_text'},
    ]
