"""The MLflow dashboard: every gain over the control (B0) drawn the same way, as a grid of cells coloured by verdict.

- ``scoreboard``: one row per variant of every experiment (and the references), one column per metric grouped by
  target. Where does each lever beat B0, and on what?
- ``experiment_chart``: for each row of one experiment, its metrics against the strata (all pages, multi-column,
  table-heavy, ...). On which documents does the gain come from?
- ``dashboard_html``: both, with how to read them, as one page (``dashboard.html`` in MLflow's artifacts).
"""

from __future__ import annotations

import base64
import html
import io
from collections.abc import Sequence
from typing import Any

from matplotlib.figure import Figure

from .describe import STATISTICS, UNITS
from .results import ArmResult
from .spec import Experiment, Spec

COLOURS = {'better': '#7bc47f', 'worse': '#e57373', 'same': '#eeeeee'}  # beats B0, worse than B0, no clear change
EMPTY = '#ffffff'
Cell = dict[str, Any] | None  # a comparison row (results.py), or None where the metric is not measured


def scoreboard(spec: Spec, experiments: Sequence[tuple[Experiment, Sequence[ArmResult]]]) -> Figure:
    """Every variant's overall gain on every metric its experiment measures; references once, first."""
    metrics = _ordered(spec, {m for experiment, _ in experiments for m in experiment.metrics})
    rows: list[tuple[str, list[Cell]]] = []
    seen_references = set()
    for experiment, results in experiments:
        for result in results:
            if not result.comparison or result.arm.name in seen_references:
                continue
            if result.arm.role == 'reference':
                seen_references.add(result.arm.name)
                label = f'{result.arm.name} (reference)'
            else:
                label = f'{experiment.id} {result.arm.name}'
            rows.append((label, [result.overall(m) for m in metrics]))
    rows.sort(key=lambda row: not row[0].endswith('(reference)'))  # references on top
    columns = [f'{spec.info(m).target or "cost"}: {spec.info(m).label} ({UNITS[spec.info(m).unit]})' for m in metrics]
    figure = Figure(figsize=(1.25 * len(columns) + 3, 0.55 * len(rows) + 2.5), layout='constrained')
    _grid(figure.subplots(), [label for label, _ in rows], columns, [cells for _, cells in rows])
    figure.suptitle(f'Stage {spec.stage}: gain over B0 (positive = better)', fontsize=13)
    return figure


def experiment_chart(spec: Spec, experiment: Experiment, results: Sequence[ArmResult]) -> Figure:
    """For each compared row, its gain on each metric (rows) in each stratum (columns)."""
    compared = [r for r in results if r.comparison]
    strata = list(dict.fromkeys(row['stratum'] for r in compared for row in r.comparison))
    metrics = [m for m in experiment.metrics if any(r.overall(m) for r in compared)]
    labels = [f'{spec.info(m).label} ({UNITS[spec.info(m).unit]})' for m in metrics]
    figure = Figure(figsize=(1.2 * len(strata) * len(compared) + 3, 0.55 * len(metrics) + 2.5), layout='constrained')
    axes = figure.subplots(1, len(compared), squeeze=False)[0]
    for index, (ax, result) in enumerate(zip(axes, compared, strict=True)):
        by = {(row['metric'], row['stratum']): row for row in result.comparison}
        rows = labels if index == 0 else [''] * len(metrics)
        _grid(ax, rows, strata, [[by.get((m, s)) for s in strata] for m in metrics])
        ax.set_title(f'{result.arm.name}{" (reference)" if result.arm.role == "reference" else ""}', fontsize=11)
    figure.suptitle(f'{experiment.id} · {experiment.title}: gain over B0 by stratum', fontsize=13)
    return figure


def dashboard_html(spec: Spec, charts: Sequence[tuple[str, str, Figure]]) -> str:
    """One page: how to read the charts, then each chart (title, question, picture)."""
    legend = ''.join(
        f'<span class="key" style="background:{colour}"></span>{name} '
        for name, colour in (('beats B0', COLOURS['better']), ('worse than B0', COLOURS['worse']),
                             ('no clear change', COLOURS['same']))
    )  # fmt: skip
    sections = ''.join(
        f'<h2>{html.escape(title)}</h2><p>{html.escape(question)}</p><img src="data:image/png;base64,{_png(figure)}">'
        for title, question, figure in charts
    )
    return (
        f'<!doctype html><meta charset="utf-8"><title>Stage {spec.stage} dashboard</title>'
        '<style>body{font-family:sans-serif;margin:24px;max-width:1800px}img{max-width:100%}'
        '.key{display:inline-block;width:14px;height:14px;margin:0 4px 0 12px;vertical-align:middle;'
        'border:1px solid #999}</style>'
        f'<h1>Stage {spec.stage}: {html.escape(spec.title)}</h1><p>{legend}</p>'
        f'<p>{html.escape(STATISTICS).replace("**", "")}</p>'
        'Each cell: the gain, and below it the 95% interval. A blank cell: not measured in that experiment.'
        f'{sections}'
    )


def _grid(ax: Any, rows: Sequence[str], columns: Sequence[str], cells: Sequence[Sequence[Cell]]) -> None:
    """Cells coloured by verdict, each with its gain and interval."""
    from matplotlib.colors import to_rgb

    ax.imshow([[to_rgb(COLOURS[c['verdict']] if c else EMPTY) for c in row] for row in cells], aspect='auto')
    for i, row in enumerate(cells):
        for j, cell in enumerate(row):
            if cell:
                ax.text(j, i - 0.12, f'{cell["gain"]:+.1f}', ha='center', va='center', fontsize=10, weight='bold')
                ax.text(j, i + 0.22, f'[{cell["low"]:+.1f}, {cell["high"]:+.1f}]', ha='center', va='center',
                        fontsize=7, color='#444')  # fmt: skip
    ax.set_xticks(range(len(columns)), columns, rotation=35, ha='left', fontsize=9)
    ax.set_yticks(range(len(rows)), rows, fontsize=9)
    ax.set_xticks([x - 0.5 for x in range(1, len(columns))], minor=True)
    ax.set_yticks([y - 0.5 for y in range(1, len(rows))], minor=True)
    ax.grid(which='minor', color='white', linewidth=2)
    ax.tick_params(which='both', length=0)
    ax.xaxis.tick_top()
    for side in ax.spines.values():
        side.set_visible(False)


def _ordered(spec: Spec, metrics: set[str]) -> list[str]:
    """Spec order, grouped by target (A, B, C, then those without one, such as time)."""
    order = list(spec.metrics)
    return sorted(metrics, key=lambda m: (spec.info(m).target or '~', order.index(m) if m in order else len(order)))


def _png(figure: Figure) -> str:
    buffer = io.BytesIO()
    figure.savefig(buffer, format='png', dpi=110)
    return base64.b64encode(buffer.getvalue()).decode()
