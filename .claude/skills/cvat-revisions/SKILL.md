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
   uv run --with cvat-sdk==2.84.0 python -m annotation push --revise <name> [<name> ...] [--documents ...] [--tasks ...]
   ```

   Revisions run in the order given; `--revise all` runs every one in `REVISIONS` order.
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

A revision is `Callable[[Sheet, list[Sheet]], Counter[str]]`: it changes one page in place and returns how many
of each change it made. `push` exports every selected task first and groups the pages by document, across tasks
(a document can span several), so the second argument is the page's whole document, in page order: use it for
rules that need the document (recurring marks, font-size tiers). Each revision runs over every page before the
next one starts.

- **`Sheet`** has `page` (a `Page`), `text` (the PDF text layer, a `TextPage`: `text_in(rect)`, `chars`) and
  `image` (the page PNG under `cvat/cvat_tasks/task_*/`, or None if it isn't there locally). Rules that look at
  ink (`split-charts`, `tight-pictures`) do nothing without the image.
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
  `to_footnote`. Each point marks the smallest box within `POINT_SLACK` pixels of it, as docling-eval reads them.
  `page.linked` is empty for an exported page; use the line helpers in revisions.py:
  - `read_lines(page)` returns each polyline with the boxes its points mark. `_link(boxes)` turns a two-box link
    into (chart or table, caption or footnote).
  - Relabelling a box keeps its links. Before you move, merge, split or delete boxes, call `read_lines`. Then edit
    the box lists: drop a box, or substitute the merged box. `_replace(page, lines, box, pieces)` swaps one box
    for several, on the page, in the reading order and in a copy of each link. Finish with
    `write_lines(page, lines)`, which redraws each line through its boxes still on the page and deletes lines
    left with fewer than two.
  - Add a link with `_add_link(page, label, container, target)`.
  - Delete a box with `page.image.remove(box.element)` and `page.boxes.remove(box)`.
  - A box left off the reading order is still kept in the gold, but at the end of the document.
  - The reading-order line must come after every `to_caption` and `to_footnote` line in the page's XML: the
    visualization draws them in that order. `_add_link` and `_replace` append lines, so `push` always runs
    `reading-order-last` after the revisions it is given; never append a line after it in a revision of your own
    without relying on that.
  - docling-eval attaches a caption only to the **first** container linked to it.
- **Never change an image's `name` or `id`.** The import matches pages by them.
- Picture boxes carry a `type` attribute (`CHART`, `INFOGRAPHIC`, `LOGO`, `OTHER`, ...), and section headers a
  `level`. Read and set them with `_attribute(box, name)` and `_set_attribute(box, name, value)`; the setter
  returns whether the value changed, which is what to count.
- Leave pictures inside a table alone: they are the table's content. `_body_pictures(page)` and
  `_containers(page)` already leave them out.

Register it with a short, kebab-case name that says what it does, at the place in `REVISIONS` where it should run
under `--revise all`. For example, a revision that must see the final boxes goes after `split-charts` and
`tight-pictures`:

```python
REVISIONS: dict[str, Revision] = {..., 'copyright-to-footnote': copyright_to_footnote}
```

Then dry-run it over the local pull before the CVAT preview. Check that it changes only what it should, and
nothing on a second run.

## Annotation conventions

The conventions the user has settled; a revision must not break them.

- **Chart or table.** A grid of numbers in rows and columns is a `table`, even with coloured cells (an
  over/underweight grid, say). A plot that encodes numbers by position, length, area or colour is a `picture` of
  type `CHART`. A designed panel of icons, big numbers and text, or a timeline drawn with icons, is `INFOGRAPHIC`.
  The test is whether it could be turned back into a table of numbers.
- **Never overlap a chart and a table.** A table drawn inside the chart's frame is part of the chart: one
  `picture` box. A table beside or under it is its own `table` box, touching but not overlapping.
- **One box per thing.** The pre-annotation sometimes drew a `picture` and a `table` on the same spot;
  `duplicate-boxes` deletes the one on no line. Whether the other should be a chart or a table is decided by hand.
- **Text inside a chart or table gets no box**: axis labels, legends, cells, a title inside the plot frame.
- **A chart's own titles are part of the picture.** If the figure has an "Exhibit/Figure N" caption, everything
  between it and the plot that describes that one chart (its title, centred or flush left, its measure, units or
  model) goes inside the picture box, not in a caption: it is context for reading the chart. Three exceptions stay
  captions: the numbered "Exhibit N" caption itself; a title shared by several panels (a subcaption, below); and a
  table's subtitle, as the table's box takes all the text inside it. Where the title is a figure's only caption
  (BNP), it stays a caption.
- **One box per chart.** Several charts side by side, each with its own title and axes, are one `picture` box
  each, not one box over all of them. Small multiples that share an axis stay one box: for example, a row of
  panels where only the leftmost carries the category labels for all of them.
- **Tight boxes.** A chart's or table's box fits its ink: its title, axes, axis labels and legend, and nothing
  else. A text box fits its visible characters, padded by 1pt.
- **Only charts and infographics are body pictures.** Every other picture (a logo, a photo, a decoration) is on
  the `FURNITURE` layer, typed `LOGO` or `OTHER`. A picture in a figure (linked, or under a figure caption) is a
  `CHART`.
- **No pictures inside tables.** The table box owns its content, icons included. A "table" that is mostly icons
  or images is a `picture` of type `INFOGRAPHIC`.
- **Brand marks and logos.** A bank's mark that reads as words is text: a `page_header`/`page_footer` (J.P.Morgan's
  wordmark, Morgan Stanley's "RESEARCH" line and "Idea" badge, BofA's masthead, State Street's "Insights";
  `text-marks` does those with a text layer). A mark with no text (an emblem; Morgan Stanley's logo reads as "M")
  is a `picture` of type `LOGO` on the `FURNITURE` layer, on every page. A mark drawn with no text layer is a
  `page_header`/`page_footer` only when it is set as one line of small type (BofA's running "BofA GLOBAL RESEARCH"
  over each page: `margin-marks` boxes it, `empty-headers` leaves it); designed wordmarks with no text layer (BofA
  SECURITIES, BNP PARIBAS, Citi, DB, GS, UBS, Morgan Stanley) stay `LOGO`. A mark boxed together with text beside it
  (UBS's "UBS 2" footer) stays one box. Graphics set apart by blank paper are separate logos (BNP PARIBAS and "The
  bank for a changing world" are two). Margin logos are on the reading order, after whatever is left of them on
  their line. **Photos** (author headshots, cover photos) are `picture`s of type `OTHER` on the `FURNITURE` layer.
  A cover designed as one image has its text boxed; the photo is an `OTHER` picture.
- **Hidden text.** A box whose only text is invisible (set under 1pt) over blank paper is deleted. Hidden text
  inside a visible box stays; the gold drops it.
- **Captions.** "Figure 3: …"-style lines are `caption`s. BofA's blue bar marks the caption: everything beside
  it, the bold "Exhibit N" title and the plain subtitle under it, is one `caption` box, and the chart starts below
  it. Elsewhere a plain subtitle under a bold title is the chart's own title, in the picture (`caption-subtitles`).
  A title over a chart with no "Figure N" (Barclays Market Review's blue bars) is that chart's `caption`, its box
  fitting the text (`bar-titles`). A table's subtitle, between the "Figure N" line and the
  table, is a second caption of the same table. **Every chart and table in a figure is linked** with `to_caption` to the
  figure's caption, and with `to_footnote` to its footnotes. Links matter even though docling-eval keeps the
  caption only on the first: the links are the record of the group. Links stay in the chart's column. A chart
  with its own "Source:" line under it links to that one only, never to the one under the chart beside it. A
  caption or footnote left of a chart serves it only when the chart has none of its own, as in a row of charts
  under one caption.
- **Figures, panels and subcaptions.** A figure is one "Exhibit/Figure N" caption and everything down to its last
  footnote. Each panel in it (a chart with its own axes, or a table) is one box. A title over **one** panel is that
  chart's own title (above). A title spanning **several** panels, such as a banner over a row of charts, is a
  **subcaption**: a `caption` linked from the panels under it only. Every panel is still linked to the figure's
  caption and its footnotes. Labels and units at the panels' axes ("Oil", "Percent") are inside the chart boxes.
- **Footnotes.** All `footnote`/`BODY`: "Source:" lines (with a bullet too), "Note:", "*" or "©" lines and short
  lines directly under a chart or table, and numbered notes at the page bottom. One box per note: a new one at
  each marker, even under one figure (`split-blocks`). Legal boilerplate at the page bottom (page-1 disclaimers
  included) is a `page_footer`, one per paragraph.
- **Chart packs.** A single footnote at the bottom of a page of figures, with nothing but figures above it, serves
  every chart and table on the page without a footnote of its own (Barclays).
- **One box per paragraph, for every label.** A header or footer block's stacked lines are one box, separate
  fields included (a title over its date). **Authors**: one box per author, all of their lines together (name,
  title, phone, e-mail, entity, location such as "BCI, US"), never two authors in one box; a desk or legal-entity
  line over a group of them is its own `text` box; an author grid (Morgan Stanley) is `text`, not a table. A run-in
  byline ("Name, title | Name, title") is one box for the line. Author blocks on page 1 or on one page only are
  `text`/`BODY` wherever they sit; blocks repeated in the header or footer zone are `page_header`/`page_footer`.
  A footnote paragraph is one box; a new one starts at a marker ("Source:", "Note:", "*", a number, a bullet).
  **Lists**: one box per item, its bullet and all its text, continuation paragraphs included; an item continued
  on the next page is a `list_item` there too; numbered paragraphs ("1)", "7)") are list items. The layout model sees blocks; the fields inside one are told apart
  after layout, from its text (`CONTACT` finds e-mails and phones). No line breaks survive inside a box
  (docling-eval and Docling join a box's lines with spaces).
- **Blocks read down, then across.** A header or author block's stacked boxes are consecutive in the reading
  order: down the block before the column beside it.
- **Furniture is the label.** Docling sets the layer from the label: only `page_header`/`page_footer` (and logo
  or decoration pictures) are `FURNITURE`; there is no `text`/`FURNITURE`. The header zone is the band above the
  page's main content, the footer zone the band below it, set by the layout, not by halves of the page. Anything
  in them is a `page_header`/`page_footer` (a picture there a `LOGO`). An author or promo block level with the main
  content (a page-1 sidebar) is `text`/`BODY`. A text repeated on many pages at one height has one label.
- **Watermarks** ("This document is being provided…", "(Provided) for the exclusive use of…", "Prepared for…",
  "Downloaded by…", "Distributed by…", "Property of…") are `page_footer`s on the `FURNITURE` layer wherever they
  sit, **off the reading order**.
- **Section headers** are all level 1: a layout model does not see levels. The document title stays a
  `section_header`, and so does the standfirst or subtitle under it on page 1; a series name or kicker over the
  title ("Global Rates Weekly", "OIL ANALYST") is `text` in its own box; one run into the title's line ("…
  Weekly: Temporary truce") stays in the title's box. Lead-in lines ("Key findings:") and
  recurring dated sub-headings ("Week of …", "Thursday 21 May") are section headers. A running band at the top of
  each page ("ECONOMICS", "GLOBAL FOUNDATION") is a `page_header` on the reading order. A table of contents is one
  `document_index` box per list in the `BODY`, its title a separate `section_header`.
- **Reading order.** Page header, then the body column by column (a page-1 sidebar after the body), then every
  page footer last (`furniture-order`). Header and footer boxes read as printed: down each column, then across. Every box is on it except
  watermarks, `BACKGROUND` boxes and boxes inside a chart or table; a box added by hand goes after the box above
  it in its column (`reading-order-orphans`). A figure reads as caption, the chart (its titles inside it) or the
  table's subtitle and table, then its footnotes. A figure of several rows reads as its caption, then each row's
  subcaption and its panels left to right, then the footnotes.

### Per-template notes

`annotation audit` reports these per template (bank + series) from the last pull, into `cvat/audit.txt`.

- **JPM**: author blocks sit in the header zone on later pages; subtitles are set well clear of the plot
  (`chart-titles` folds them over blank paper); most hidden text is JPM's.
- **GS, Citi**: a vertical watermark down the side margin.
- **DB**: the watermark is at the top of the page.
- **BC**: chart packs with one source line per page (`page-footnotes`); "• Source:" lines are footnotes.
- **BNPP**: logo and tagline are two images; Trade Idea banners are one image with text over it, never split.
- **MS**: the logo (an "M" emblem) is a logo; the "Global Idea"/"Idea" badge, a word, is a page header.

## Running commands on the GPU box

`collect` runs only on Linux, on the GPU box `brllxaimlp02`. The repository is at `~/document-parsing` there. The
user's Windows machine has a copy of `data/annotation/` (page images, PDFs, the last pull) and the uncommitted
code, so `push` runs on Windows. `pull` and `collect` run on the box over SSH, as EXPERIMENTS.md section 1
("Working from Windows on the GPU box") sets up.

**Use the PowerShell tool for `ssh` and `scp`, not Bash.** Git Bash's SSH client has other known hosts and fails
host-key verification.

```powershell
ssh brllxaimlp02 'source ~/.annotation.env && cd ~/document-parsing && uv run --with cvat-sdk==2.84.0 python -m annotation pull && uv run python -m annotation collect'
scp brllxaimlp02:document-parsing/data/annotation/cvat/cvat_annotations/zips/cvat_pull.zip data\annotation\cvat\cvat_annotations\zips\
scp -r brllxaimlp02:document-parsing/data/annotation/gold data\annotation\
scp src/annotation/revisions.py brllxaimlp02:document-parsing/src/annotation/revisions.py   # to try code on the box
```

- If the box or the repository's folder changes, EXPERIMENTS.md section 1 says what to change. Update this
  section to match.
- `~/.annotation.env` on the box holds `PATH`, `CVAT_HOST`, `CVAT_PROJECT` and `CVAT_ACCESS_TOKEN`. Never print it
  or its values, and never put the token in a command. To check that it is set, list the variable names only.
- On Windows, `push` needs the same three `CVAT_` variables set in the user's PowerShell session. Ask the user to
  run push with `--apply` themselves, or to confirm before you do.
- SSH logs in with a key and no passphrase, because this session cannot answer a prompt.
- Commit only when the user asks. Before the box runs `git pull`, run `git checkout -- <the copied files>` there,
  or the pull refuses to overwrite them.
