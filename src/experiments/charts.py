"""The MLflow dashboard: every gain over the control (B0) drawn the same way, as a grid of cells coloured by verdict.

- ``scoreboard``: one row per variant of every experiment (and the references), one column per metric grouped by
  target. Where does each lever beat B0, and on what?
- ``experiment_chart``: for each row of one experiment, its metrics against the strata (all pages, multi-column,
  table-heavy, ...). On which documents does the gain come from?
- ``dashboard_html``: the stage's hypothesis and conclusion, the Docling-vs-pypdf scorecard, each experiment's findings
  and chart, and the metric glossary, as one page (``dashboard.html`` in MLflow's artifacts).
"""

from __future__ import annotations

import base64
import html
import io
from collections.abc import Sequence
from typing import Any

from matplotlib.figure import Figure

from .describe import GLOSSARY, SCORECARD, STATISTICS, UNITS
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


def dashboard_html(
    spec: Spec,
    scorecard: Sequence[tuple[str, list[str]]],
    status: Sequence[tuple[str, object]],
    charts: Sequence[tuple[str, str, str, Figure]],
    glossary: Sequence[Sequence[str]],
    garbling: tuple[Sequence[str], Sequence[Sequence[str]]] = ((), ()),
) -> str:
    """One page, top-down: the hypothesis and conclusion, the Docling-vs-pypdf scorecard, where the garbling comes
    from (``results.garble_sources``), each experiment's question, findings and chart, then the metric glossary and
    how the statistics work."""
    esc = html.escape
    facts = ''.join(f'<span><b>{esc(k)}</b> {esc(str(v))}</span>' for k, v in status)
    rows, group = [], None
    for verdict, (target, *cells) in scorecard:
        if target != group:
            group = target
            rows.append(f'<tr class="group"><th colspan="{len(cells)}">{esc(target)}</th></tr>')
        tds = ''.join(f'<td>{esc(c)}</td>' for c in cells)
        rows.append(f'<tr class="{verdict}">{tds}</tr>')
    header = ''.join(f'<th>{esc(c)}</th>' for c in SCORECARD[1:])
    legend = ''.join(
        f'<span class="key" style="background:{COLOURS[v]}"></span>{name}'
        for v, name in (('better', 'Docling better'), ('worse', 'Docling worse'), ('same', 'no clear difference'))
    )
    sections = ''.join(
        f'<section><h3>{esc(title)}</h3><p class="question">{esc(question)}</p>'
        + (f'<p class="findings"><b>Findings.</b> {esc(findings)}</p>' if findings else '')
        + f'<img src="data:image/png;base64,{_png(figure)}"></section>'
        for title, question, findings, figure in charts
    )
    header_g, rows_g = garbling
    garbled = (
        (
            '<h2>Where the garbling comes from</h2><p>Every document some parser garbles (a mean page garble rate of 1% '
            'or more), with its garble rate under each parser and the elements it sits in. A document one parser reads '
            'cleanly has a sound text layer: the others decode its fonts badly, and a better backend fixes it, not OCR. '
            'Only a document every parser garbles needs OCR. The scorecard column "without garbled documents" repeats '
            'each comparison on the other documents.</p>'
            f'<table class="terms"><tr>{"".join(f"<th>{esc(c)}</th>" for c in header_g)}</tr>'
            + ''.join('<tr>' + ''.join(f'<td>{esc(c)}</td>' for c in row) + '</tr>' for row in rows_g)
            + '</table>'
        )
        if rows_g
        else ''
    )
    terms = ''.join('<tr>' + ''.join(f'<td>{esc(str(c).strip("`"))}</td>' for c in row) + '</tr>' for row in glossary)
    return (
        f'<!doctype html><meta charset="utf-8"><title>Stage {spec.stage} dashboard</title><style>{_CSS}</style>'
        f'<h1>Stage {spec.stage}: {esc(spec.title)}</h1><p class="facts">{facts}</p>'
        + (f'<div class="box"><h2>Hypothesis</h2><p>{esc(spec.hypothesis)}</p></div>' if spec.hypothesis else '')
        + (f'<div class="box conclusion"><h2>Conclusion so far</h2><p>{esc(spec.conclusion)}</p></div>'
           if spec.conclusion else '')
        + '<h2>Docling vs pypdf</h2><p>Means on the screening pages; ↓ lower is better, ↑ higher is better. '
        'The gain is Docling (B0, defaults) minus pypdf, turned so that positive favours Docling. The last column '
        'is the best single setting change on B0 found so far, which the combined config (E5) would build on.</p>'
        f'<p>{legend}</p><table class="score"><tr>{header}</tr>{"".join(rows)}</table>{garbled}'
        f'<h2>Experiments: what each lever changes on B0</h2><p>{_GRID_HELP}</p>{sections}'
        f'<h2>Metrics</h2><table class="terms"><tr>{"".join(f"<th>{c}</th>" for c in GLOSSARY)}</tr>{terms}</table>'
        f'<h2>Statistics</h2><p>{esc(STATISTICS).replace("**", "")}</p>'
    )  # fmt: skip


_GRID_HELP = (
    'Each cell is a gain over B0 (positive = better) with its 95% interval below; green beats B0 beyond the noise '
    'floor, red is worse, grey is no clear change, blank is not measured.'
)
_CSS = (
    'body{font-family:system-ui,sans-serif;margin:24px auto;max-width:1500px;padding:0 16px;color:#222;'
    'line-height:1.45}h1{margin-bottom:4px}h2{margin-top:36px;border-bottom:1px solid #ddd;padding-bottom:4px}'
    '.facts span{margin-right:18px;color:#555}.box{background:#f6f7f9;border-left:4px solid #8a9bb0;'
    'padding:4px 16px;margin:12px 0}.box h2{border:0;margin:8px 0 0;font-size:1.05em}'
    '.conclusion{border-left-color:#4f8f5a}table{border-collapse:collapse;width:100%;font-size:.9em}'
    'td,th{border-bottom:1px solid #e3e3e3;padding:6px 8px;text-align:left;vertical-align:top}'
    'th{background:#fafafa}tr.group th{background:#eef1f5;font-size:1em;padding-top:10px}'
    f'.score tr.better td:nth-child(5){{background:{COLOURS["better"]}}}'
    f'.score tr.worse td:nth-child(5){{background:{COLOURS["worse"]}}}'
    '.score td:nth-child(3),.score td:nth-child(4),.score td:nth-child(5),.score td:nth-child(6){white-space:nowrap;'
    'font-variant-numeric:tabular-nums}.score td:nth-child(2){color:#555;max-width:420px}'
    '.question{color:#555;font-style:italic}.findings{background:#f6f7f9;padding:8px 12px}img{max-width:100%}'
    '.key{display:inline-block;width:14px;height:14px;margin:0 4px 0 14px;vertical-align:middle;'
    'border:1px solid #999}'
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
