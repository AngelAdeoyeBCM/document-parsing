"""Each run of an experiment against its control, on the experiment's split.

Comparisons reuse ``evaluation.compare_runs``: paired pages, 95% bootstrap interval resampling documents. Each
difference becomes a *gain*: positive is better whatever the metric's direction, in percentage points for a share
(a loss rate going from 10% to 8% gains +2.0) and in % of the control's mean for time. A gain is ``better`` or
``worse`` when its interval excludes zero and it is bigger than the noise floor (``noise_floor``), else ``same``.
"""

from __future__ import annotations

import json
import math
import statistics
from collections import defaultdict
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from evaluation import EVALUATION_DIR, compare_runs
from evaluation.score import GARBLED_DOCUMENT, as_number, read_csv

from .spec import Arm, Experiment, MetricInfo, Spec

CLEAN_STRATUM = 'clean_text'  # documents no scored run garbles (``experiments strata``)


@dataclass
class ArmResult:
    arm: Arm
    status: str  # 'ok' or 'not parsed'
    params: dict[str, Any] = field(default_factory=dict)  # evaluation/params.json
    means: dict[str, float] = field(default_factory=dict)  # metric means on the experiment's split
    comparison: list[dict[str, Any]] = field(default_factory=list)  # against the control, per metric and stratum

    def overall(self, metric: str, stratum: str = 'all') -> dict[str, Any] | None:
        return next((r for r in self.comparison if r['metric'] == metric and r['stratum'] == stratum), None)


def stale(run_dir: Path, gold_time: float = 0.0) -> bool:
    """Parsed, but not scored since its last parse or since the gold last changed (``gold_time``, an mtime)."""
    metrics, manifest = run_dir / EVALUATION_DIR / 'metrics.json', run_dir / 'run.jsonl'
    if not manifest.is_file():
        return False
    if not metrics.is_file():
        return True
    scored = metrics.stat().st_mtime
    return scored < manifest.stat().st_mtime or scored < gold_time


def evaluate(
    spec: Spec, experiment: Experiment, score: Callable[[Path], object], seed: int = 0, gold_time: float = 0.0
) -> list[ArmResult]:
    """Score stale runs with ``score``, then compare every parsed run of the experiment with its control.

    Runs scored before ``gold_time`` are scored again, so every run is compared against the same gold.
    """
    split = spec.split_of(experiment)
    metrics = spec.compared(experiment)
    strata = spec.strata if spec.strata and spec.strata.is_file() else None
    control, arms = spec.control(experiment), spec.arms(experiment)
    for arm in arms:  # all first: every run is compared with the control
        if stale(arm.run_dir, gold_time):
            score(arm.run_dir)
    results = []
    for arm in arms:
        if not arm.parsed:
            results.append(ArmResult(arm, 'not parsed'))
            continue
        results.append(_loaded(arm, metrics, split))
    control_means = next((r.means for r in results if r.arm.role == 'control'), {})
    for result in results:
        arm = result.arm
        if result.status == 'ok' and arm.role != 'control' and control.parsed and arm.run_dir != control.run_dir:
            path = compare_runs(control.run_dir, arm.run_dir, metrics, None if split == 'all' else split, strata, seed)
            result.comparison = [
                _orient(row, spec.info(row['metric']), control_means.get(row['metric'])) for row in read_csv(path)
            ]
    return results


def head_to_head(spec: Spec, seed: int = 0, noise: dict[str, float] | None = None) -> tuple[ArmResult, ArmResult]:
    """The first reference (pypdf) and the base config (B0) on the headline metrics, over the spec's split.

    B0's comparison is oriented as its gain over the reference: positive means Docling beats pypdf. Both runs must be
    parsed and scored (``evaluate`` scores them with every experiment).
    """
    split, metrics = spec.split, list(spec.headline)
    reference, docling = _loaded(spec.reference_arms()[0], metrics, split), _loaded(spec.base_arm(), metrics, split)
    strata = spec.strata if spec.strata and spec.strata.is_file() else None
    path = compare_runs(reference.arm.run_dir, docling.arm.run_dir, metrics, None if split == 'all' else split,
                        strata, seed)  # fmt: skip
    docling.comparison = [
        _orient(row, spec.info(row['metric']), reference.means.get(row['metric'])) for row in read_csv(path)
    ]
    judge([docling], noise or {})
    return reference, docling


def best_levers(
    spec: Spec, experiments: Sequence[tuple[Experiment, Sequence[ArmResult]]]
) -> dict[str, tuple[str, ArmResult, dict[str, Any]]]:
    """Per metric, the variant with the biggest overall gain over B0 that beats it: (experiment id, result, row)."""
    best: dict[str, tuple[str, ArmResult, dict[str, Any]]] = {}
    for experiment, results in experiments:
        if experiment.id == spec.noise:
            continue
        for result in results:
            if result.arm.role != 'variant':
                continue
            for row in result.comparison:
                metric = row['metric']
                beats = row['stratum'] == 'all' and row.get('verdict') == 'better'
                if beats and (metric not in best or row['gain'] > best[metric][2]['gain']):
                    best[metric] = (experiment.id, result, row)
    return best


def garble_sources(
    spec: Spec, experiments: Sequence[tuple[Experiment, Sequence[ArmResult]]]
) -> tuple[list[str], list[list[str]]]:
    """Where the garbling comes from: (header, rows), one row per document some run garbles.

    The runs are the references, B0 and the variants of experiments that change the PDF backend; each cell is the
    document's mean page garble rate, with the element kinds garbled at ``GARBLED_DOCUMENT`` or more. If any run
    reads a document cleanly, its text layer is sound and the others decode it badly; only a document every run
    garbles has a broken text layer, which OCR would fix.
    """
    runs = {arm.name: arm.run_dir for arm in spec.reference_arms()} | {'B0': spec.base_arm().run_dir}
    for experiment, results in experiments:
        if 'backend' in spec.changed(experiment):
            runs |= {f'{experiment.id} {r.arm.name}': r.arm.run_dir for r in results if r.arm.role == 'variant'}
    rates: dict[str, dict[str, dict[str, float]]] = {}  # run -> doc_id -> garble column -> mean
    for name, run_dir in runs.items():
        path = run_dir / EVALUATION_DIR / 'pages.csv'
        if not path.is_file():
            continue
        found: dict[str, dict[str, list[float]]] = defaultdict(lambda: defaultdict(list))
        for row in read_csv(path):
            if spec.split in ('all', row['split']):
                for key, value in row.items():
                    if key.startswith('extracted.garble_rate') and (number := as_number(value)) is not None:
                        found[row['doc_id']][key].append(number)
        rates[name] = {doc: {k: statistics.fmean(v) for k, v in by.items()} for doc, by in found.items()}

    def rate(run: str, doc: str, key: str = 'extracted.garble_rate') -> float:
        return rates[run].get(doc, {}).get(key, 0.0)

    rows = []
    garbled = sorted({doc for run in rates for doc in rates[run] if rate(run, doc) >= GARBLED_DOCUMENT})
    for doc in sorted(garbled, key=lambda d: -max(rate(run, d) for run in rates)):
        cells = []
        for run, by_doc in rates.items():
            kinds = [
                f'{key.rsplit(".", 1)[1].replace("_", " ")} {value:.0%}'
                for key, value in by_doc.get(doc, {}).items()
                if key.count('.') == 2 and value >= GARBLED_DOCUMENT
            ]
            cells.append(f'{rate(run, doc):.2%}' + (f' ({", ".join(kinds)})' if kinds else ''))
        clean = [run for run in rates if rate(run, doc) < GARBLED_DOCUMENT]
        verdict = (
            f'text layer sound, read cleanly by {", ".join(clean)}'
            if clean
            else 'every parser garbles it: OCR candidate'
        )
        rows.append([doc, *cells, verdict])
    return ['document', *rates, 'diagnosis'], rows


def noise_floor(results: Sequence[ArmResult]) -> dict[str, float]:
    """Per metric, how far re-runs of the control stray from it: the largest end of their intervals."""
    noise: dict[str, float] = {}
    for result in results:
        for row in result.comparison:
            if result.arm.role == 'variant' and row['stratum'] == 'all':
                noise[row['metric']] = max(noise.get(row['metric'], 0.0), abs(row['low']), abs(row['high']))
    return noise


def judge(results: Sequence[ArmResult], noise: dict[str, float]) -> None:
    """Set each comparison's verdict, counting gains no bigger than the noise floor as ``same``."""
    for result in results:
        for row in result.comparison:
            row['verdict'] = _verdict(row, noise.get(row['metric'], 0.0))


def _loaded(arm: Arm, metrics: Sequence[str], split: str) -> ArmResult:
    """A parsed, scored run's params and its metric means on ``split``."""
    evaluation = arm.run_dir / EVALUATION_DIR
    means = json.loads((evaluation / 'metrics.json').read_text(encoding='utf-8'))
    prefix = '' if split == 'all' else f'{split}/'
    return ArmResult(
        arm,
        'ok',
        params=json.loads((evaluation / 'params.json').read_text(encoding='utf-8')),
        means={m: means[prefix + m] for m in metrics if prefix + m in means},
    )


def _orient(row: dict[str, str], info: MetricInfo, control_mean: float | None) -> dict[str, Any]:
    """Compare-CSV row as a gain with its interval (see the module docstring), and its verdict without noise."""
    sign = 1 if info.better == 'higher' else -1
    if info.unit == 'share':
        scale = 100.0
    else:
        scale = 100.0 / control_mean if control_mean else math.nan
    gain = sign * scale * float(row['diff'])
    low, high = sorted(sign * scale * float(row[key]) for key in ('low', 'high'))
    oriented = {
        'metric': row['metric'],
        'stratum': row['stratum'],
        'documents': int(row['documents']),
        'pages': int(row['pages']),
        'gain': gain,
        'low': low,
        'high': high,
    }
    return oriented | {'verdict': _verdict(oriented, 0.0)}


def _verdict(row: dict[str, Any], noise: float) -> str:
    if row['low'] > 0 and row['gain'] > noise:
        return 'better'
    if row['high'] < 0 and -row['gain'] > noise:
        return 'worse'
    return 'same'
