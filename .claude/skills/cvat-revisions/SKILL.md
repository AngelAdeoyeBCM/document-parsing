---
name: cvat-revisions
description: Turn annotation errors found in the gold visualizer or CVAT into systematic revisions and push them back to app.cvat.ai with `annotation push`. Use when the user reports wrong labels, boxes, captions, footnotes, links or reading order across documents or tasks, asks to fix annotations in CVAT in bulk, or mentions push, revisions, backups or REVISIONS.
---

# Systematic revisions of the CVAT annotations

The gold for the Stage 1.1 experiments is annotated in CVAT (app.cvat.ai). When the user finds the same mistake on
many pages, fix it with a **revision**: a rule written in code, previewed, then pushed into CVAT. Then CVAT, `pull`,
`collect` and the visualizer all show the fix. Read [EXPERIMENTS.md](../../../EXPERIMENTS.md) section 4 for the full
annotation workflow and [revisions.py](../../../src/annotation/revisions.py) for `push`.

## The loop

1. **Pin the error down.** Get from the user, for each kind of error:
   - which documents (visualization names, hashes or hash prefixes), which CVAT tasks, or "all";
   - the page, if it matters;
   - what is wrong and what is right, ideally with one page that shows it.
   If one page alone is wrong, a revision is the wrong tool: give them the CVAT link instead
   (`annotation where <hash> --page N`) to fix it by hand.
2. **Write the revision** in `src/annotation/revisions.py` and register it in `REVISIONS` (see below). Add a test
   in `tests/test_revisions.py` that builds a page and checks it is revised once and only once. Run
   `uv run pytest tests/test_revisions.py tests/test_annotation.py -q` and `uv run ruff check src tests`.
3. **Preview** (nothing is sent to CVAT):
   ```bash
   uv run --with cvat-sdk==2.84.0 python -m annotation push --revise <name> [--documents ...] [--tasks ...]
   ```
   Read `data/annotation/cvat/push_changes.txt`: one line per page, with its CVAT link and its changes. Report the
   totals to the user and a few links to spot-check. Pages changed that the user did not expect mean the rule is too
   broad: tighten it and preview again.
4. **Apply only when the user says so.** `--apply` replaces each changed task's annotations in CVAT. It's
   outward-facing and loses edits made in those tasks while it runs. Ask the user to confirm that nobody is
   annotating those tasks, then run the same command with `--apply`. Each changed task's previous annotations are
   saved first to `cvat/cvat_annotations/backups/<task>_<time>.xml`.
5. **Check the result.** Run `annotation pull`, then `annotation collect` (Linux only), then reload the
   visualizations. `pull` takes only documents whose jobs are all completed. A revised page in an open job is
   already fixed in CVAT, but it reaches the visualizer only once that job is completed.
6. **Tidy up when the revisions are final** and the user agrees: `annotation clean-backups` deletes the
   backups, and `--keep-latest` keeps each task's most recent one.

To undo a push for one task, the user uploads its backup in CVAT: the task's Actions menu, Upload annotations,
format CVAT 1.1.

## Writing a revision

A revision is `Callable[[Page], Counter[str]]`: it changes one page in place and returns how many of each change
it made.

- **It must change nothing the second time.** Count only real changes and return an empty `Counter()` when there is
  nothing to do: `push` imports only tasks with changes, and the counts are the user's preview.
- **Use the classes in [corrections.py](../../../src/annotation/corrections.py).**
  - `Page` has `image` (the CVAT `<image>` element), `boxes`, `width`, `height` and `name`, which may start with
    the task folder: use `Path(page.name).name`.
  - `Box` has `label`, `rect` (x0, y0, x1, y1 in image pixels, y downwards), `layer` (`BODY` or `FURNITURE`),
    `text` (from the PDF's text layer) and `element`.
  - Reuse its patterns (`CAPTION`, `SOURCE`, `NOTE`) and its geometry helpers (`_inside`, `_overlaps`, `_gap`,
    `_near`, `_point_on`, `_add_link`) rather than writing new ones.
- **Links and reading order are polylines** in `page.image`, with labels `reading_order`, `to_caption` and
  `to_footnote`. Each point marks the smallest box within a few pixels of it (`_reaches`, `_area`).
  - `page.linked` is empty for an exported page. To find an existing link, read the polylines' `points` and map
    each end to its box.
  - Relabelling a box keeps its links. Deleting, adding or moving a box can orphan a link or leave the
    reading-order line missing a box, so update the polylines too: every box must be on the page's one
    `reading_order` line.
  - Delete a box with `page.image.remove(box.element)` and `page.boxes.remove(box)`.
- **Never change an image's `name` or `id`.** The import matches pages by them.
- Picture boxes carry a `type` attribute (`CHART`, `INFOGRAPHIC`, `LOGO`, `OTHER`), set the way
  `classify_pictures` sets it.

Register it with a short, kebab-case name that says what it does:

```python
REVISIONS: dict[str, Revision] = {'copyright-to-footnote': copyright_to_footnote}
```

## Annotation conventions

The conventions the user has settled; a revision must not break them.

- **Chart or table.** A grid of numbers in rows and columns is a `table`, even with coloured cells (an
  over/underweight grid, say). A plot that encodes numbers by position, length, area or colour is a `picture` of
  type `CHART`. A designed panel of icons, big numbers and text, or a timeline drawn with icons, is `INFOGRAPHIC`.
  The test is whether it could be turned back into a table of numbers.
- **Never overlap a chart and a table.** A table drawn inside the chart's frame is part of the chart: one
  `picture` box. A table beside or under it is its own `table` box, touching but not overlapping.
- **Text inside a chart or table gets no box**: axis labels, legends, cells, a title inside the plot frame.
- **Captions.** "Figure 3: …"-style lines are `caption`s, each linked with `to_caption` to exactly one container:
  the one it titles. A subtitle line between the "Figure N" line and the plot is a second caption of the same
  chart. A chart and a table that share a caption: link it to the chart.
- **Footnotes.** Lines starting "Source:", "Note:", "*" or "©" under a chart or table are `footnote`s, linked with
  `to_footnote` to the chart or table they hang under. Draw one box per paragraph: the "Source:" line on its own,
  and a multi-line note as one box.
- **Furniture.** Page headers and footers, logos in the margins, author and contact blocks, and watermarks
  ("Prepared for …") are on the `FURNITURE` layer. Watermarks are left off the reading order.
- **Reading order.** Page header, then the body column by column, then author blocks, then page footer. A figure
  reads as caption, subtitle, the chart or table, then its footnotes.

## Running commands on the GPU box

The dataset (`data/annotation/`) lives on the Linux GPU box, and `collect` runs only on Linux. If this session
runs on the user's Windows machine, run the annotation commands on the box over SSH, as EXPERIMENTS.md section 1
("Working from Windows on the GPU box") sets up:

```bash
scp src/annotation/revisions.py gpu-box:<repo>/src/annotation/revisions.py
scp tests/test_revisions.py gpu-box:<repo>/tests/test_revisions.py
ssh gpu-box 'source ~/.annotation.env && cd <repo> && uv run pytest tests/test_revisions.py -q'
ssh gpu-box 'source ~/.annotation.env && cd <repo> && uv run --with cvat-sdk==2.84.0 python -m annotation push --revise <name>'
ssh gpu-box 'cat <repo>/data/annotation/cvat/push_changes.txt'
```

- `gpu-box` is the user's SSH alias and `<repo>` is the repository's path on the box. Ask the user for either one
  if you don't know it.
- `~/.annotation.env` holds `PATH`, `CVAT_HOST`, `CVAT_PROJECT` and `CVAT_ACCESS_TOKEN`. Never print it, and never
  put the token in a command.
- SSH must log in without a password, because this session cannot answer a prompt.
- Copy changed files with `scp` while iterating on a rule. Commit only when the user asks. Before the box runs
  `git pull`, `git checkout -- <the copied files>` there, or the pull refuses to overwrite them.
