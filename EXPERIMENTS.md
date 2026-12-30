# Running the Stage 1.1 experiments

How to build an annotated dataset, parse it under every experiment configuration, and review the results in MLflow.
The reasoning behind the experiments (what each Docling lever does, why these metrics) is in
[docling_experiment_overview.md](docling_experiment_overview.md). The experiments themselves are defined in
[configs/experiments/stage_1_1.yaml](configs/experiments/stage_1_1.yaml).

## The workflow at a glance

```
corpus (storage/) ──► inventory ──► dataset of N documents ──┬──► parse runs (GPU box) ──► score ──► MLflow
                                    (tail-truncated PDFs)    │                              ▲
                                                             └──► CVAT annotation ──► gold ─┘  (re-scored as gold grows)
```

Parsing does not need the gold. Every experiment changes one setting on the B0 baseline, so all of them can be
parsed as soon as the dataset exists. Annotation runs alongside, and each time new gold is collected, the next
`experiments log` scores every run again against it. Metrics that need no gold (garble rate, dropped-text rate, time
per page) are available straight away; the gold metrics fill in as annotation progresses.

| Id | Experiment               | What changes on B0                                                                                                              |
| :- | :----------------------- | :------------------------------------------------------------------------------------------------------------------------------ |
| E0 | Determinism check        | Nothing: a second B0 run, giving the noise floor                                                                                |
| E1 | PDF backend              | `pypdfium2` instead of `docling_parse`                                                                                      |
| E2 | Layout model             | `layout_heron_101`, `layout_egret_medium`, `layout_egret_large`, `layout_egret_xlarge` (B0 is `layout_heron_default`) |
| E3 | Table structure          | Table structure off                                                                                                             |
| E4 | Reading-order separators | Separators off                                                                                                                  |
| E5 | Combine                  | Filled in after reviewing E1 to E4                                                                                              |
| E6 | Validate                 | Filled in after E5, scored on the held-out documents                                                                            |

Every run is also shown next to two fixed rows: **B0** ([configs/docling_b0.yaml](configs/docling_b0.yaml): Docling
defaults, OCR off) and **P0** ([configs/pypdf_default.yaml](configs/pypdf_default.yaml): plain pypdf text).

## Where things live

```
storage/                       the corpus of PDFs, and storage/inventory.db
data/annotation/               the dataset and its annotation workspace
  pdfs/<hash_id>.pdf             sampled PDFs without their disclosure tail
  documents.json                 per document: source path, kept pages, stratum, truncated file's hash
  manifest.txt                   the originals' paths: the input of every parse run
  cvat/                          CVAT tasks; `annotation pull` exports to cvat/cvat_annotations/zips/cvat_pull.zip
  gold/                          the ground truth collected from CVAT
    gt_dataset/visualizations/     one <hash>_layout.html per document, to review the gold page by page
  gold_text.jsonl                the gold's text, transcribed from the page images, one line per box (in git)
  gold_review/                   `annotation text`: the boxes still to transcribe, with a crop of each
configs/stage_1_1/             run configs generated for each variant
outputs/docling_b0/            B0 run          (each run directory holds run.jsonl, settings.json,
outputs/pypdf_default/         P0 run           one <doc>.json per document and evaluation/)
outputs/stage_1_1/<id>_<variant>_<hash>/   variant runs
outputs/stage_1_1/logs/        one log per run config
outputs/training/<name>/<trial>/   fine-tuning trials: fold models and CV scores (Stage 1.3)
mlflow.db, mlruns/             the MLflow store
```

`data/`, `outputs/`, `storage/` and the MLflow store are git-ignored, except `data/annotation/gold_text.jsonl`: it
is reviewed work that cannot be rebuilt by running a command, so it is committed.

## 1. Setup

Parsing runs on the Linux GPU box; annotation and review can run anywhere that has the dataset folder. Every
command below runs from the repository root.

### First time on a Linux machine

uv's standalone installer puts it in `~/.local/bin`, which may not be on your `PATH`. Add it once, for every
future shell:

```bash
echo 'export PATH="$HOME/.local/bin:$PATH"' >> ~/.bashrc && source ~/.bashrc
```

Then give uv the same user config the Windows workstations have (`%APPDATA%\uv\uv.toml`): the internal Nexus
index, and the system certificates, which are what trust Nexus's certificate:

```bash
mkdir -p ~/.config/uv && printf 'index-url = "https://nexus.bluecrest.local/repository/pypi-group/simple"\nsystem-certs = true\n' > ~/.config/uv/uv.toml
```

### The project

Install the project with every extra: Docling for parsing, docling-eval for annotation, pyarrow for reading the
gold, MLflow for tracking. The lockfile is the same for Linux and Windows, so both get the same versions:

```bash
uv sync --all-extras
```

### Which machine for what

| Step                                                                            |             Linux             |                Windows                |
| :------------------------------------------------------------------------------ | :---------------------------: | :------------------------------------: |
| Inventory, dataset, parse runs, scoring, MLflow, `annotation tasks`           |              yes              | yes (parsing is faster on the GPU box) |
| `annotation correct`, `upload`, `pull`, `where`, `paginate`, `text` |              yes              |                  yes                  |
| Transcribing the gold text (Claude Code)                                        |              yes              |                  yes                  |
| `annotation prepare` and `annotation collect`                               |              yes              |              **no**              |
| Correcting annotations in CVAT                                                  | in the browser, from anywhere |                                        |

docling-eval, which `prepare` and `collect` run, does not work on Windows: it stores image references as paths,
which Windows writes with backslashes, and then splits them on `/`. Both commands say so if run there. Every
other step works on both, and all of them read and write the same folders, so share `data/annotation/` (or keep
the repository on a shared drive) to switch freely between machines.

Two compatibility fixes keep docling-eval in the same environment as the parser
([pyproject.toml](pyproject.toml), [docling_eval_cli.py](src/annotation/docling_eval_cli.py)):

- **Pillow.** docling-eval's CVAT tools ask for Pillow below 12, which Nexus quarantines, so the project overrides
  that to Pillow 12 or later.
- **docling-ibm-models.** docling-eval 1.4.2 imports two modules that the docling-ibm-models version Docling 2.153
  needs no longer has. Only two docling-eval evaluators we never run use them, so `annotation` starts docling-eval
  with those modules stubbed.

`annotation` also gives Docling's PDF backend back the `load_page` method that docling-cvat-tools (which `collect`
uses to build the gold) still calls. Without it, `collect` fails on every document.

`annotation` also starts docling-eval with Docling's OCR switched off. docling-eval's Docling provider turns OCR on
and has no option for it, but the pre-annotations should match B0, which has OCR off.

### Working from Windows on the GPU box

You can edit code on Windows (with Claude Code there, say) while the annotation commands run on the GPU box, where
`data/annotation/` and docling-eval are. SSH does the rest. Run the commands below in **PowerShell** on Windows. Git
Bash has its own SSH client, which does not use the same known hosts.

The commands use two names. Change them everywhere in this section if either one changes:

- `brllxaimlp02` is the GPU box, as the SSH alias in step 1.
- `document-parsing` is the repository's folder in your home directory on the box,
  `~/document-parsing` (`/net/nas/uxhome/<you>/document-parsing`). If you clone it elsewhere or rename it, change
  every `~/document-parsing` (in `cd ~/document-parsing` and in the `scp` and tunnel paths) to the new path,
  relative to your home directory.

1. **Name the box.** Add this to `C:\Users\<you>\.ssh\config` (create the file if needed):

   ```
   Host brllxaimlp02
       HostName brllxaimlp02.bluecrest.local
       User <your Linux user name>
       IdentityFile ~/.ssh/id_ed25519
       ServerAliveInterval 60
   ```

   `ServerAliveInterval` keeps an idle tunnel open. `IdentityFile` is needed only if your key has another name.
2. **Log in with a key, not a password.** Claude Code's commands cannot answer a password prompt. Do this once:

   ```powershell
   ssh-keygen -t ed25519      # press Enter at all three prompts: the default file and an empty passphrase
   Get-Content $env:USERPROFILE\.ssh\id_ed25519.pub | ssh brllxaimlp02 "mkdir -p ~/.ssh && chmod 700 ~/.ssh && cat >> ~/.ssh/authorized_keys && chmod 600 ~/.ssh/authorized_keys"
   ssh brllxaimlp02 hostname  # should print the box's name with no prompt
   ```

   - Run the commands one at a time.
   - The second asks for your box password, for the last time.
   - If the test asks for a passphrase, the key has one. Remove it with
     `ssh-keygen -p -f $env:USERPROFILE\.ssh\id_ed25519` (the old passphrase, then Enter twice).
3. **Keep the CVAT settings in one file on the box.** An `export` typed at the prompt lasts only until you log out,
   and a command run over SSH may not read `~/.bashrc`. So save what the annotation commands need in
   `~/.annotation.env`. Log in with `ssh brllxaimlp02`, then:

   ```bash
   cat > ~/.annotation.env <<'EOF'
   export PATH="$HOME/.local/bin:$PATH"
   export CVAT_HOST=https://app.cvat.ai
   export CVAT_PROJECT=<project id>
   export CVAT_ACCESS_TOKEN=<token>
   EOF
   chmod 600 ~/.annotation.env
   exit
   ```

   The project id is the number in the project's CVAT URL (`app.cvat.ai/projects/<id>`). Make tokens in CVAT under
   Settings, Access tokens. CVAT shows a token only once, so make a new one if you no longer have it. In an
   interactive session on the box, `source ~/.annotation.env` loads the settings.
4. **Push revisions from Windows, then pull and collect on the box.** `push` runs on Windows, where the revisions
   and the page images are. Set the CVAT settings in PowerShell first:

   ```powershell
   $env:CVAT_HOST = 'https://app.cvat.ai'
   $env:CVAT_PROJECT = '<project id>'
   $env:CVAT_ACCESS_TOKEN = '<token>'
   uv run --with cvat-sdk==2.84.0 python -m annotation push --revise all            # preview: cvat\push_changes.txt
   uv run --with cvat-sdk==2.84.0 python -m annotation push --revise all --apply    # import into CVAT
   ```

   Check that the apply saved one new backup per changed task in `data\annotation\cvat\cvat_annotations\backups\`.
   Reload any CVAT tab that was open during the import before you edit in it. Then, once the jobs are completed in
   CVAT, run these three steps from PowerShell on Windows. `pull` and `collect` write only to the box's
   `data/annotation/`; nothing reaches Windows until step c copies it.

   a. **Bring the box's code up to date**, if you changed it on Windows. Either commit and push it, then pull it on
   the box:

   ```powershell
   ssh brllxaimlp02 'cd ~/document-parsing && git pull'
   ```

   or, to try it uncommitted, copy the changed files across:

   ```powershell
   scp src/annotation/gold.py src/annotation/cvat.py src/annotation/revisions.py brllxaimlp02:document-parsing/src/annotation/
   ```

   Before a later `git pull` on the box, undo copied files with
   `ssh brllxaimlp02 'cd ~/document-parsing && git checkout -- src/annotation'`, or the pull refuses to
   overwrite them.

   b. **Pull and collect on the box:**

   ```powershell
   ssh brllxaimlp02 'source ~/.annotation.env && cd ~/document-parsing && uv run --with cvat-sdk==2.84.0 python -m annotation pull && uv run python -m annotation collect'
   ```

   c. **Copy the new pull and gold back to Windows** (the visualizations are in the gold folder):

   ```powershell
   scp brllxaimlp02:document-parsing/data/annotation/cvat/cvat_annotations/zips/cvat_pull.zip data\annotation\cvat\cvat_annotations\zips\
   scp -r brllxaimlp02:document-parsing/data/annotation/gold data\annotation\
   ```

   An `scp` path without a leading `/` is relative to your home directory on the box.
5. **Open the gold visualizations in your browser on Windows.** Serve them on the box and forward the port with
   `ssh -L`:

   ```powershell
   ssh -L 8765:localhost:8765 brllxaimlp02 'cd ~/document-parsing/data/annotation/gold/gt_dataset/visualizations && python3 -m http.server 8765 --bind 127.0.0.1'
   ```

   Then open `http://localhost:8765/<hash>_layout.html`, or `http://localhost:8765/` for the list. The server stops
   when you close that window (Ctrl+C). Port 8765 is only an example: use any free port, the same on both sides of
   `-L`. MLflow is forwarded the same way (section 7). Each server is bound to `127.0.0.1`, so only the tunnel
   reaches it.

To work on the box entirely instead, open the repository there with VS Code's **Remote - SSH** extension (Connect
to Host, `brllxaimlp02`). The editor, terminal and Claude Code then all run on the box, so you copy nothing.
Forwarded ports appear in the Ports panel.

## 2. Build the inventory

The inventory profiles every PDF in the corpus once (pages, text-layer size, images) and runs triage, which marks the
disclosure tail of each document. The dataset is drawn from it, and scoring reads its stored pypdf text. It must be
at `storage/inventory.db`, where the parse runs and `experiments log` look for it.

```bash
uv run python -m pipeline inventory --directory storage --out storage/inventory.db --config configs/docling_standard.yaml
```

`--config` supplies the triage settings (the `triage:` block of that config). Re-running only profiles new or changed
files.

## 3. Build the dataset: N stratified, truncated documents

```bash
uv run python -m pipeline dataset --directory storage --database storage/inventory.db --number 100
```

What it does:

- **Stratified sample.** Documents are spread evenly over three axes, all measured on the pages triage keeps:
  length (1-3, 4-10, 11-30, 31+ pages), text density (under 2,000, 2,000-3,200, over 3,200 characters per page)
  and imagery (text, illustrated, image-heavy). Each non-empty combination gets an equal share of N. The log prints
  how many documents fall in each level of each axis.
- **Embedded text only.** By default it samples only documents with an embedded text layer and leaves out scans
  (`--text-quality`, `--ocr` change this).
- **Truncated.** Each PDF is written to `data/annotation/pdfs/` without its triaged disclosure tail, so only the
  pages that matter are annotated and scored.
- **Deterministic.** The same `--seed` (default 0) and inventory give the same sample.

The parse runs still read the original PDFs (listed in `manifest.txt`), but every run is scored only on the pages
the dataset keeps, the same pages the gold covers.

**Choose N for your annotation budget.** Every kept page of every document becomes one image to annotate. The
command logs the total, e.g. `dataset: 100 documents, 640 pages, in data/annotation`.

**A dataset is never overwritten.** The command refuses a folder that already holds one, because the runs and the
gold are tied to it. To start again, move or delete `data/annotation/` first (and `outputs/`, whose runs belong to
the old sample).

**Screening and held-out documents.** Each document is assigned to a split by its content hash: about 80% for
**screen** (E0 to E5) and about 20% for **holdout** (E6 only). The split is fixed, so it never depends on which
documents have been annotated. The holdout is the highest ~20% of hashes, and the CVAT tasks are built in hash order,
so the first tasks are screening documents and the last ~20% can wait for E6.

## 4. Annotate, on a rolling basis

### Prepare the CVAT tasks (once, on Linux)

```bash
uv run python -m annotation prepare
```

This runs Docling over the dataset to pre-annotate every page, then writes the CVAT project into
`data/annotation/cvat/`:

- `cvat_description.json`: the label set for the project
- `cvat_tasks/task_00/`, `task_01/`, ...: up to 20 page images per task
- `cvat_tasks/task_00_preannotate.xml`, ...: each task's pre-annotations

The pre-annotations use Docling's defaults with OCR off, as B0 does (section 1). They run on the GPU with the most
free memory. To choose the GPU, pass its number as `nvidia-smi` shows it:

```bash
uv run python -m annotation prepare --gpu 2
```

Pre-annotation runs on one GPU only, so passing several numbers does not make it faster.

To prepare again, for example after changing the dataset, first delete `data/annotation/docling_eval/eval_dataset/`
and `data/annotation/cvat/`. Move any exports in `cvat/cvat_annotations/zips/` somewhere safe before you do.

### Correct the pre-annotations by rule

```bash
uv run python -m annotation correct
```

This writes `cvat_tasks/task_XX_corrected.xml` beside each `task_XX_preannotate.xml`, which it leaves as it was.
It runs anywhere the `cvat/` folder is, in about a minute, and makes these corrections
([corrections.py](src/annotation/corrections.py) has the exact rules):

- **Furniture.** These go to the `FURNITURE` layer: page headers and footers, pictures wholly in the top 12% or
  bottom 10% of the page (logos), and author and contact blocks. An author block is the short, narrow boxes around
  an e-mail address or phone number, usually in a side column: names, job titles, the desk, a small logo. Their
  names are labelled `text`, not `section_header`. Everything else is `BODY`.
- **Text inside tables and charts.** The gold needs it, to measure table and chart text leaking into the body
  (`layout.leak_from.table` and `.picture`, `body.leak_excluded`, `body.separation`), but it gets there differently:

  - **Tables:** box the table only. The gold table holds all the text inside its box, as one cell read from the
    PDF. Text boxes Docling drew inside a table (its cells) are deleted. A box inside a table counts in layout F1
    as text that no parser boxes, so do not box cells or rows by hand either.
  - **Charts and other pictures:** box the picture only. When the gold is loaded for scoring, each picture is given
    the PDF's text inside its box that no other gold box holds: a chart's axis labels, legend and data labels. This
    always follows the picture's box as corrected in CVAT. Being nested in the picture, that text stays out of
    layout F1 and the body text. A chart that is an image has no text, and parsers without OCR extract none from it
    either.
- **Captions.** Lines starting `Figure 3:`, `Exhibit 3.`, `Figure 3 Title` and the like are labelled `caption`.
  Where a document's figure numbering skips a number, the caption is usually inside the chart's box. It is cut out
  of the top or bottom edge of the chart into its own caption box. A subtitle between a caption and its chart (units,
  `Change in payrolls, SA, 000's`) is labelled `caption` as well, so that it stays out of the body text. The
  `chart-titles` revision (`annotation push`) later folds a chart's own subtitle into its picture box, as context
  for reading the chart. A table's subtitle and a title shared by several panels stay captions.
- **Footnotes.** Lines starting `Source:` are labelled `footnote`. So are lines directly under a chart or table that
  start with `Note:`, `*` or `©`, or that contain `Source:`, together with any short unmarked lines between them and
  the chart (`Dashed line indicates consensus`). A `Source:` line inside the bottom of a chart's box is cut out into
  its own footnote box.
- **Keys and axis labels.** A key, legend or subtitle inside the chart's box is part of the picture and is left
  alone. A row of axis labels that Docling boxed separately, just under the chart, is merged into the chart's box.
- **Links.** A chart overlapping a caption or footnote along its edge is trimmed off it. Each caption is then linked
  to the chart or table just below it (or, failing that, just above it). Each footnote is linked to the chart or
  table it hangs under.
- **Picture types.** Each picture's `type` is set: `LOGO` in the furniture, and `CHART` in the body. A body
  picture with no axis numbers in its text that is also tiny or mostly not white (a photo, flag, icon or banner) is
  set to `OTHER` and listed to check.
- **Reading order.** Each page gets a reading-order line through every box. docling-eval skips any document with a
  page that lacks one, so without it `collect` would produce no gold at all. The line reads page headers first, then
  the body, then author blocks, then page footers. In the body:

  - columns of similar width are read one after the other, left column first;
  - a narrow side column of notes is read beside the text it sits next to, each note straight after its paragraph;
  - a chart or table is read together with its captions and footnotes, and figures side by side (or in a grid) are
    read in the order of their numbers.

  Check the line on every page you annotate. `body.order_gap` is only as good as these lines.

`cvat/corrections_todo.txt` lists what the rules could not fix: figure numbers whose caption was not found, places
where two boxes are identical (usually a table and a picture of the same chart, so one must be deleted), and body
pictures marked `OTHER` that may in fact be charts or logos. Each line starts with where to find it in CVAT, in
task and frame order, for example:

```
task_35-task_69  frame 412  (task_40, doc_88fed040 page 6): body picture at (...) marked OTHER, ...
task_00-task_34  frames 90-136  (task_05, task_06, task_07, doc_10781475): figure 1 not found; ...
```

Run `annotation correct --per-task <n>` with the same `<n>` as the upload (below), so that the task names and
frame numbers match the tasks in CVAT.

### Annotate the screening documents first

E1 to E5 only use the screening documents, so annotate those first and the held-out ones last:

```bash
uv run python -m annotation tasks
```

```
task_00  screen           20 pages from 3 documents
task_01  holdout+screen   20 pages from 4 documents
...
```

### In CVAT

1. Create a project and paste the contents of `cvat/cvat_description.json` as its raw labels (once). Use the file
   as `annotation prepare` leaves it: it adds the `page_header` and `page_footer` labels the pre-annotations use,
   which docling-eval's own file leaves out.
2. Create the tasks, all at once, from the machine that has the `cvat/` folder:

   ```bash
   export CVAT_ACCESS_TOKEN=...   # an access token made in CVAT, under your user's settings
   export CVAT_PROJECT=<id>       # the project's id, from its URL; CVAT_HOST defaults to https://app.cvat.ai
   uv run --with cvat-sdk==2.84.0 python -m annotation upload
   ```

   `upload`, `pull` and `where` all read these variables, or take `--host`, `--project` and `--org` instead. This
   creates one task per `cvat/cvat_tasks/task_XX/` image folder in the project (its id is in the project's
   URL), with `task_XX_corrected.xml` imported as its annotations. Tasks the project already has are skipped, so
   run it again if it stops partway. `--tasks task_00 task_01` uploads only those tasks, and `--org <short name>`
   is for a project that belongs to an organization. An account that limits the number of tasks (app.cvat.ai's
   free plan does) takes `--per-task 35`, which puts 35 folders in each CVAT task, in number order. Each CVAT task is
   named after its first and last folder (`task_00-task_34`, `task_35-task_69`, `task_70-task_102`). Its pages are in file-name order, which keeps each document's pages together, and it is
   split into 20-page jobs. To run the upload again, use the same `--per-task`. With a CVAT password rather than a
   GitHub or Google login, `--user <name>` asks for the password instead of using a token.

   To do it by hand instead: create a task from the images in `cvat/cvat_tasks/task_XX/`, then upload
   `task_XX_corrected.xml` as its annotations (CVAT 1.1 format). Uploading replaces a task's annotations, so do it
   before correcting anything by hand.
3. Correct the boxes, labels, links and the reading-order line. Draw every shape as a **Shape**, not a Track:

   - **The reading-order line.** Each page needs exactly one first-level `reading_order` line. A page with none, or
     with two, makes `collect` skip the whole document, so edit the line `correct` drew rather than drawing a
     second. It should pass through every box, furniture included. A box it misses is still kept, but is read at the
     end of its page, which skews `order_gap` on the `extracted` text. When you add a box, extend the line through it.
     Only `BACKGROUND` boxes and boxes inside a chart may stay off the line.
   - **Caption and footnote links** (`to_caption`, `to_footnote`) run from the chart or table to the caption or
     footnote. Check that each one joins the right pair.
   - **Correct every box,** not only the obvious errors. The pre-annotations come from Docling's default layout
     model, so any box left as it was favours that model in E2.
   - **Draw text boxes tight to the text.** Docling shrinks each text box to its lines, and boxes are matched at
     50% overlap.
   - **Titles** can be labelled `title`. Docling itself never outputs `title` (it relabels titles as section
     headers), so layout F1 counts both as `section_header`.
   - **Layers follow the label.** Docling sets the layer from the label, so only `page_header` / `page_footer`
     boxes and logo or decoration pictures are `FURNITURE`; never label a box `text` on `FURNITURE`. Anything in
     the band above the page's main content is a `page_header`, anything below it a `page_footer` (author blocks
     and promo lines there included); an author or promo block level with the main content is `text` on `BODY`.
     Watermarks (`Prepared for X`, `Distributed by…`) are `page_footer`s wherever they sit. `BACKGROUND` is only
     for pure decoration with no PDF text: cover photos, banners, ornamental shapes. The full conventions are in
     `.claude/skills/cvat-revisions/SKILL.md`.
   - **Text drawn as graphics.** A logo or tagline with no selectable text is a `picture` of type `LOGO` on
     `FURNITURE`, one box per separate image: never merge a logo and a tagline set apart from it (BNP's are two).
     Inside a text box, such as a caption whose "Figure 3" label is drawn as a graphic, it stays in the gold text.
     With OCR off no run can extract it, so it lowers every run alike and leaves the comparisons with B0 unchanged;
     Stage 1.2 (OCR) will score it.
   - **Draw each box around the whole block.** The gold text is transcribed from what the box covers (below), so a
     box that cuts off a line also cuts that line out of the gold.
4. **Mark each job completed once you have checked it** (the job's state, in its menu or in the task's job list).
   `annotation pull` exports only documents whose pages are all in completed jobs, so nothing unchecked reaches
   the gold. Any box left uncorrected in a completed job counts as gold.

### Pull and collect the gold (after each batch of completed jobs)

```bash
uv run --with cvat-sdk==2.84.0 python -m annotation pull   # anywhere
uv run python -m annotation collect                        # on Linux
```

From Windows, run both on the box and copy the results back with the commands in section 1, "Working from Windows
on the GPU box", step 4.

`pull` exports every document whose pages are all in completed jobs into
`cvat/cvat_annotations/zips/cvat_pull.zip`, replacing the last pull. A document with any page in a job still open
is left out until that job is completed too. A CVAT task holds many documents and its 20-page jobs do not follow
document boundaries, so the job is the unit of completion, not the task. Reopening a job takes its documents out of
the next pull until you complete it again. `pull` logs how many documents are finished and how many are still open.

`collect` rebuilds `data/annotation/gold/` from every zip in `zips/`. docling-eval builds the gold from
`cvat/cvat_tasks/task_XX_set_A.xml` files, not from the zips, so `collect` first writes one of those per exported
task. A page in several zips keeps its newest export. Delete any zips exported by hand before you started using
`pull`: `collect` still reads them, and they may hold unchecked pages (`pull` warns while they are there). Then run
`experiments log` (section 6): it notices the gold has changed and scores every run again, so all rows are always
compared against the same gold.

To export by hand instead, export a task or job as **CVAT for images 1.1** (annotations only, no images) into
`zips/`. Any zip name works, and each page is matched to its task by its image name.

### Transcribe the gold text (after each collect)

CVAT gives the gold its boxes, labels and reading order, but the text of each box comes from docling-parse, the PDF
backend that B0 itself uses. Scored against that text, B0 would get credit for its own mistakes, and an E1 backend
that reads the page better would lose points. That text is also sometimes plainly wrong:

- side-by-side figure captions merged into both boxes
- hidden link and chart text read into paragraphs ("(Figure 7 1w FX perfomanc - tul vs xd)")
- words split by letter spacing ("posit ioning") or left broken at line ends ("infla- tion")
- broken characters, up to a whole document whose font has no Unicode mapping (`�` on every page)

So the text of every box is transcribed from the page image, once, in a Claude Code session, and kept in
`data/annotation/gold_text.jsonl`. When the gold is loaded for scoring, that text replaces docling-parse's.

```bash
uv run python -m annotation text
```

- **What `text` writes.** It lists every box not transcribed yet in `gold_review/todo.jsonl`, with a crop of each
  box (one folder per document). Each entry carries docling-parse's text as a draft. Checking all 4,941 boxes of 40
  documents takes about two minutes.
- **Transcribing.** In Claude Code, ask for the boxes in `gold_review/todo.jsonl` to be transcribed. Claude reads
  each crop against its draft, following the transcription rules in
  [gold_text.py](src/annotation/gold_text.py), and writes `gold_review/out/<name>.jsonl`. Each line names a box's
  image and gives either `"ok": true` (the draft is right) or the box's true `"text"`. A large to-do list is split
  across subagents by document. Expect about two minutes per 50 boxes for each agent.
- **Merging.** The next `annotation text` adds everything in `gold_review/out/` to `gold_text.jsonl`, then lists
  what is left. **Don't run it while a transcription is in progress**: it rebuilds `gold_review/`, removing the
  crops being read.
- **Only new boxes come up.** Transcriptions are keyed by document, page and box, so the gold can grow batch by
  batch without redoing anything. A box moved or redrawn in CVAT gets a new key and comes up again.
- **Commit `gold_text.jsonl`** after each merge. It is the one file in `data/` under version control. When you score
  on the Linux box, pull the repository there too, so scoring sees the transcriptions.
- **Boxes drawn wrong.** A box that cuts off its text or holds two blocks is transcribed as drawn, and gets a
  `"note"` in the agent's output. Fix those boxes in CVAT (next section), then pull, collect and run `text` again.

Until every box is transcribed, loading the gold warns `N of M gold boxes keep docling-parse text`. Those boxes keep
docling-parse's text when scored.

Conventions, in full in [gold_text.py](src/annotation/gold_text.py):

- The text is what the page shows inside the box, and nothing invisible or outside the box.
- Words broken at a line end are joined ("inflation"). A hyphenated word keeps its hyphen ("near-term"), and a
  hanging hyphen stays ("short- to medium-term").
- Superscript ordinals and subscripts join their word ("80th", "X1"). Footnote markers stay a separate token
  ("report 1").
- The page's own typos are kept.
- Quote style and spacing around punctuation are left as docling-parse wrote them, because scoring compares words.

### Review the gold and fix pages

`collect` also writes one visualization per document, `gold/gt_dataset/visualizations/<hash>_layout.html`. The file
name holds the source PDF's hash. Each one shows a page at a time: type a page number, or step with the arrow
buttons or the left and right arrow keys. The page is kept in the URL (`…_layout.html#3`), so a reload keeps your
place. To add this page navigation to visualizations made before it existed, run `annotation paginate` once.

To fix a page you find wrong:

1. Copy the `annotation where …` command shown in the visualization's bar, which names its document and page, and
   run it:

   ```bash
   uv run --with cvat-sdk==2.84.0 python -m annotation where 034637927b54 --page 3
   ```

   ```
   doc_2a2d7ab5…_page_000003.png  completed    https://app.cvat.ai/tasks/9/jobs/2?frame=2
   ```

   It prints the page's CVAT link and the state of its job. `where` also takes a visualization's path, or a hash
   prefix, and without `--page` it lists every page of the document. CVAT names pages by the truncated PDF's hash,
   not the source's. `where` maps one to the other with `cvat/cvat_overview.json`, and accepts either.
2. Open the link, reopen the job, fix the page and complete the job again.
3. `annotation pull`, then `annotation collect`, then reload the visualization. From Windows, also copy the gold
   back (section 1, step 4c). If you changed boxes, run `annotation text` and transcribe the boxes it lists.

For a fix that applies across many documents (a label rule, say), add it to
[corrections.py](src/annotation/corrections.py) for tasks not yet uploaded, or push it into CVAT as a revision
(next section) for tasks already there.

### Systematic fixes in CVAT: `annotation push`

A revision is a rule, in [revisions.py](src/annotation/revisions.py), that `push` applies to the annotations already
in CVAT. Claude Code has a skill for writing one, `cvat-revisions`
([.claude/skills/cvat-revisions/SKILL.md](.claude/skills/cvat-revisions/SKILL.md)): name the documents (or tasks)
and say what is wrong and what is right.

```bash
uv run --with cvat-sdk==2.84.0 python -m annotation push --revise <name> --documents 034637927b54 9f1c   # preview
uv run --with cvat-sdk==2.84.0 python -m annotation push --revise <name> --documents 034637927b54 9f1c --apply
uv run --with cvat-sdk==2.84.0 python -m annotation pull && uv run python -m annotation collect           # review
uv run python -m annotation clean-backups --keep-latest                                                  # tidy up
```

- **Preview.** Without `--apply`, `push` exports the tasks, applies the rule and writes
  `cvat/push_changes.txt`: one line per page it would change, with the page's CVAT link. Nothing is sent to CVAT.
- **Choosing pages.** `--documents` takes what `where` takes (visualizations, hashes or prefixes) and
  `--tasks` takes CVAT task names. With neither, `push` revises every task.
- **Apply.** `--apply` saves each changed task's annotations to `cvat/cvat_annotations/backups/<task>_<time>.xml`,
  then imports the revised ones. **The import replaces all of that task's annotations**, so make sure nobody is
  annotating those tasks while it runs. To undo, upload the backup to the task in CVAT (Actions, Upload
  annotations, CVAT 1.1).
- **Review.** Jobs keep their state: revised pages in completed jobs come in with the next `pull`, and pages in open
  jobs once those jobs are completed.
- **Tidy up.** Once the revisions are final, `clean-backups` deletes the backups. With `--keep-latest` it keeps
  each task's most recent one.

> Check the first partial collect: confirm that `annotation collect` succeeds when only some tasks have been
> exported, and that the log reports gold for only the documents you exported.

## 5. Run the experiments (GPU box)

### All experiments

```bash
uv run python -m experiments run configs/experiments/stage_1_1.yaml
```

This writes a run config for each variant to `configs/stage_1_1/`, then parses B0, P0 and every variant, one run per
free GPU at a time. Experiments with no variants yet (E5 and E6 until you fill them in) are skipped, with a log
line saying so.

Start with E0 alone. It is only three runs (B0, P0 and the B0 re-run), so it tests the setup end to end before the
full batch, and gives you the noise floor:

```bash
uv run python -m experiments run configs/experiments/stage_1_1.yaml E0
```

### One or several experiments

List their ids:

```bash
uv run python -m experiments run configs/experiments/stage_1_1.yaml E2
```

```bash
uv run python -m experiments run configs/experiments/stage_1_1.yaml E1 E3 E4
```

### Choosing GPUs

By default each run goes to a GPU with at least half its memory free, most free first. To choose:

```bash
uv run python -m experiments run configs/experiments/stage_1_1.yaml --gpus 0,2
```

```bash
uv run python -m experiments run configs/experiments/stage_1_1.yaml --min-free 0.3
```

GPU numbers are as `nvidia-smi` shows them. Each run's output goes to `outputs/stage_1_1/logs/<config>.log`:

```bash
tail -f outputs/stage_1_1/logs/docling_b0.log
```

### Interrupted runs and re-runs

Re-running the same command is always safe. A run only parses the documents its directory is missing, so finished
runs return at once and interrupted ones carry on.

### See what would run without parsing

```bash
uv run python -m experiments configs configs/experiments/stage_1_1.yaml
```

This writes the run configs and prints each one's state (`parsed` or `to parse`) and its `pipeline run` command.

### Parse a single config by hand

`CUDA_VISIBLE_DEVICES` picks the GPU; without it Docling takes the first GPU, busy or not. `--shard i/n` splits a
run over several processes, each parsing every n-th document:

```bash
CUDA_VISIBLE_DEVICES=1 uv run python -m pipeline run configs/stage_1_1/e2_egret_xlarge_bbcbe9.yaml
```

```bash
CUDA_VISIBLE_DEVICES=0 uv run python -m pipeline run configs/docling_b0.yaml --shard 0/2
```

```bash
CUDA_VISIBLE_DEVICES=1 uv run python -m pipeline run configs/docling_b0.yaml --shard 1/2
```

## 6. Score and log to MLflow

```bash
uv run python -m experiments log configs/experiments/stage_1_1.yaml
```

Or for some experiments only:

```bash
uv run python -m experiments log configs/experiments/stage_1_1.yaml E1 E2
```

For each experiment this:

1. scores every run that has been parsed since it was last scored, or not scored since the gold last changed,
   writing `<run>/evaluation/` (`pages.csv`, `metrics.json`, `params.json`);
2. compares every row with B0 on the same pages, with a 95% bootstrap interval that resamples documents;
3. logs one MLflow experiment, `stage-1.1/<id> <title>`, with one MLflow run per row. Logging again replaces the
   earlier runs, so nothing is duplicated;
4. redraws the dashboard (section 7) from every experiment that is ready, not only the ones named.

Run it whenever there are new runs or new gold. Before any gold is collected it logs the gold-free metrics only.

The defaults are `--inventory storage/inventory.db` and `--gold data/annotation`; pass these if yours are elsewhere.

## 7. Review in MLflow

Start the UI from the repository root, where `mlflow.db` is:

```bash
uv run mlflow ui --backend-store-uri sqlite:///mlflow.db --port 5000
```

Then open [http://localhost:5000](http://localhost:5000). If the UI runs on the GPU box, forward the port from your machine first:

```bash
ssh -L 5000:localhost:5000 brllxaimlp02
```

**Start with the dashboard.** In `stage-1.1/00 overview`, open the run `dashboard`, then `dashboard.html` under
Artifacts. Every log redraws it from all the experiments. It has two kinds of chart, and every cell is drawn the same
way:

- **Scoreboard**: one row per variant of every experiment (the references on top), one column per metric, grouped
  by target (A text quality, B layout, C serializer, then time). This answers "which levers beat B0, and on what?"
- **One chart per experiment**: each row's metrics against the strata (all pages, multi-column, table-heavy, ...).
  This answers "on which documents does the gain come from?"

Each cell shows the **gain over B0** and, below it, its 95% interval:

|                                 |                                                                                                                                                                                                                                                    |
| ------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **Gain**                  | The mean of (row − B0) over the same pages, turned so that **positive is always better**. For rates it is in percentage points (pp): a loss rate going from 10% to 8% gains +2.0 pp. For time it is in % of B0's mean: −20% is 20% slower. |
| **Green: beats B0**       | The interval is above zero **and** the gain is bigger than the noise floor.                                                                                                                                                                  |
| **Red: worse than B0**    | The same on the other side.                                                                                                                                                                                                                        |
| **Grey: no clear change** | Anything else.                                                                                                                                                                                                                                     |
| **Blank**                 | That experiment does not measure the metric.                                                                                                                                                                                                       |

The **noise floor** is how far B0's own re-run (E0) strays from B0: per metric, the largest end of E0's interval.
It is set by `noise: E0` in the spec. A gain inside it could be run-to-run noise, so it stays grey even if its
interval clears zero. E0's own cells are therefore always grey. Until E0 is parsed there is no floor, and any
interval clear of zero counts.

The rest of MLflow:

- **`stage-1.1/00 overview`**: the description holds the stage's aim, every experiment with its winner, and the
  metric definitions.
- **`stage-1.1/E<n> ...`**, one per experiment. Its description holds the question, what each row changes, the
  settings held fixed, a table of means (rates in %) and a table of gains over B0, such as `+2.1 pp [+0.8, +3.4] ✓`
  (✓ beats B0, ✗ worse, · no clear change).
- **Each row** (MLflow run) has tags `role` (`reference`, `control`, `variant`), `row` and `verdict/<metric>`
  (`better`, `worse`, `same`). It logs:
  - the metric means (e.g. `layout.f1`, `body.loss`), as shares;
  - the gain over B0 on all pages, `gain/<metric>`, in the units above. Sort or chart the run table by it;
  - its full evaluation folder and config as artifacts, and the gain per stratum as `comparison.json`.

To compare rows by hand in the run table, filter with `tags.verdict/body.loss = 'better'` or sort by
`gain/body.loss`.

**Do not look at the held-out results before E6.** E0 to E5 show screening results only, but each row's
`evaluation/metrics.json` artifact also holds `holdout/...` means. Leave those unopened until the final choice is
made, or they stop being a fair check.

## 8. Decide, combine and validate

### Record a winner

When an experiment is reviewed, set `winner:` on it in
[stage_1_1.yaml](configs/experiments/stage_1_1.yaml): a variant name, or `control` if B0 stays best. It records the
decision in the overview and changes no other experiment's runs.

### E5: combine

List the combinations to test as variants, each with every setting it combines, on B0. Test every combination if
3 or fewer settings beat the noise floor; otherwise add them one at a time and keep each one that still helps.

```yaml
  - id: E5
    variants:
      backend_model: {backend: pypdfium2, layout_model: layout_egret_large}
      backend_model_tables: {backend: pypdfium2, layout_model: layout_egret_large, overrides: {do_table_structure: false}}
```

Then parse and log it:

```bash
uv run python -m experiments run configs/experiments/stage_1_1.yaml E5
```

```bash
uv run python -m experiments log configs/experiments/stage_1_1.yaml E5
```

### E6: validate on the held-out documents

List the winner and runner-up as runs that already exist. E6 parses nothing; it scores those runs on the held-out
documents against B0:

```yaml
  - id: E6
    variants:
      winner: {from: E5.backend_model_tables}
      runner_up: {from: E2.egret_large}
```

```bash
uv run python -m experiments log configs/experiments/stage_1_1.yaml E6
```

If the winner's gain over B0 holds here, it is real. If it shrinks to nothing, or the runner-up overtakes it, prefer
the simpler or cheaper option.

### Stage 1.2: OCR and chart classification

[configs/experiments/stage_1_2.yaml](configs/experiments/stage_1_2.yaml) runs the same way on the same dataset and
gold. E1–E4 turn OCR on over B0 (engine, mode, broken text layers, RapidOCR settings). E5 turns on Docling's
picture classifier and scores which pictures it calls charts against the gold picture types. Its first `log` needs
`--rescore`, so B0 and pypdf get the new `extracted.new_text_rate` and `layout.chart_*` columns:

```bash
uv run python -m experiments run configs/experiments/stage_1_2.yaml E1 E5
uv run python -m experiments log configs/experiments/stage_1_2.yaml E1 E5 --rescore
```

The gold text comes from the text layer, so text that only OCR can read is not in it. Judge OCR by the new text
rate with garble rate and broken-word leak beside it, and look at the new text in the visualizer.

### Stage 1.3: fine-tuning Heron on the gold

`src/training` fine-tunes a model on the gold with k-fold cross-validation by document, so every document is
scored by a model that never saw it. A training config ([configs/training/heron_cv.yaml](configs/training/heron_cv.yaml))
names the task, the starting model (a Hugging Face id or a local folder), the folds, the `TrainingArguments` (passed
as they are) and a `sweep` grid. Each point of the grid is one **trial** of k fold runs. On the GPU box:

```bash
uv run training run configs/training/heron_cv.yaml --list    # trials, their folders, folds done
uv run training run configs/training/heron_cv.yaml           # every trial and fold; repeat to carry on
CUDA_VISIBLE_DEVICES=1 uv run training run configs/training/heron_cv.yaml --trial 0 --fold 2   # one fold per GPU
```

A finished fold is skipped. An interrupted fold resumes from its last checkpoint. A trial folder belongs to one
assignment of documents to folds, so it refuses to resume once new gold changes that assignment: move the folder
away, or change the config, which gives a new folder.

```
outputs/training/<name>/<trial>/      trial = the values the sweep sets + a hash of the whole config
  config.yaml  folds.json  cv.json      settings; hash_id -> fold; mean and std of each score over the folds
  fold_K/best/                          the fold's best model and processor, in Hugging Face format
  fold_K/metrics.json                   its scores on the fold's held-out documents
```

In MLflow (section 7), each config is an experiment, `training/<task>/<name>`. Each trial is a run named after it,
with the config as params, `cv/<metric>_mean` and `cv/<metric>_std`, and a description table of each fold's scores.
Each fold is a nested run, `fold_K`, holding the training curves. Sort the trials by `cv/map_mean`. The detector
scores are COCO box mAP on the held-out pages (`map`, `map_50`, `map_<label>`).

To score the fine-tuned model with the Stage 1.x metrics, set `layout_checkpoint` in a parse config. It takes a
trial folder, in which case each document is parsed by the fold model that held it out, or a single `best/`
folder. [configs/experiments/stage_1_3.yaml](configs/experiments/stage_1_3.yaml) does this for each trial, next
to heron_default (B0) and egret_xlarge:

```bash
uv run python -m experiments run configs/experiments/stage_1_3.yaml E1
uv run python -m experiments log configs/experiments/stage_1_3.yaml E1
```

Trials are picked on the same folds that score them, so the best trial's gain is a little optimistic. Keep the
sweep small. For a quick end-to-end check, run `configs/training/heron_smoke.yaml` (a few CPU steps over 4
documents).

## 9. Inspecting runs

An interactive page per document, with every box drawn over the page:

```bash
uv run python -m pipeline visualize outputs/docling_b0 --labels --reading-order
```

One document only (repeat `--doc` for more); doc ids are the original PDF's file name without `.pdf`:

```bash
uv run python -m pipeline visualize outputs/docling_b0 --doc <doc_id> --labels
```

The body text a run outputs, one file per document:

```bash
uv run python -m pipeline serialize outputs/docling_b0 --serialization body
```

Score or compare runs outside an experiment:

```bash
uv run python -m evaluation score outputs/docling_b0 outputs/pypdf_default
```

```bash
uv run python -m evaluation compare outputs/docling_b0 outputs/stage_1_1/e1_pypdfium2_9fcc88 --metric extracted.garble_rate --metric extracted.dropped_text_rate
```

## 10. Optional: page tags

The spec's `strata: data/strata.csv` adds one comparison per tag to every row's `comparison.json`, so a regression on
one kind of page is not hidden by the mean. It is a hand-made CSV; tags are space-separated, and an empty page tags
the whole document:

```csv
doc_id,page,tags
GS_Copper_Outlook_2026,3,multi_column table_heavy
BNP_EM_Weekly_2026_11,,footnote_heavy
```

Without the file, comparisons are over all pages only, and `experiments log` says so.

## 11. Changing the spec safely

- **Adding a variant or experiment** is always safe: it gets its own run directory.
- **Changing a variant's settings** gives it a new directory automatically: the name ends in a hash of the settings.
- **Changing B0 or P0** ([docling_b0.yaml](configs/docling_b0.yaml), [pypdf_default.yaml](configs/pypdf_default.yaml)):
  their output directories are bound to their settings, and `pipeline run` refuses a directory holding another
  config's run (`holds a run with other settings`). Give the changed config a new `name` and `output`. The variants
  inherit B0's settings, so they all re-parse into new directories too.
- **Building on another experiment's winner:** set `control: <id>` on an experiment instead of `control: base`. It
  then changes settings on that winner, and is skipped until the winner is set.

## Troubleshooting

| Message                                                         | Fix                                                                                                         |
| :-------------------------------------------------------------- | :---------------------------------------------------------------------------------------------------------- |
| `no inventory at storage/inventory.db`                        | Build it (section 2), or pass `--inventory`                                                               |
| `... already holds a dataset`                                 | Use a new `--out` folder, or move the old dataset (section 3)                                             |
| `no dataset in data/annotation`                               | Run `pipeline dataset` before `annotation prepare`                                                      |
| `uv: command not found`                                       | `~/.local/bin` is not on your `PATH` (section 1)                                                        |
| Certificate error downloading from Nexus                        | Add `system-certs = true` to uv's user config, or pass `--system-certs` (section 1)                     |
| `docling-eval is not installed`                               | `uv sync --all-extras` (section 1)                                                                        |
| `docling-eval does not work on Windows`                       | Run `annotation prepare` and `collect` on the Linux machine (section 1)                                 |
| HTTP 403 downloading a package                                  | Nexus has quarantined that file; ask the security team, or see whether another platform's build is served   |
| `no CVAT export in .../zips`                                  | Complete at least one document's jobs in CVAT and run `annotation pull`                                   |
| `collect also reads these older exports` (pull)               | Delete the hand-exported zips it names from `cvat/cvat_annotations/zips/`                                 |
| `cvat-sdk is not installed`                                   | Run `upload`, `pull` and `where` with `uv run --with cvat-sdk==2.84.0 python -m annotation ...`     |
| `pull` reports a document as open after you completed its job | Another of its pages is in a job still open: `annotation where <hash>` shows each page's job state        |
| `document ... appears twice` (scoring)                        | An earlier collect left files behind: delete `data/annotation/gold/` and run `annotation collect` again |
| `N of M gold boxes keep docling-parse text`                   | Run `annotation text` and transcribe the boxes it lists (section 4, "Transcribe the gold text")           |
| `no GPU has 50% of its memory free`                           | Wait, lower `--min-free`, or pass `--gpus`                                                              |
| `holds a run with other settings`                             | A config changed under an existing directory; see section 11                                                |
| `... has no option ...` (at parse time)                       | A wrong option path under `overrides:` in the spec                                                        |
| `skipped: E5 has no variants yet`                             | Expected until you fill in E5 (section 8)                                                                   |
