# VLRS check

Reads your `formalisation.json` and fault rows and reports whether they match the shared shape. It checks that ids are unique, dates are real days, families and bases are known and the counts in `summary.json` equal the rows, and that every row names a source; reference rows name a target. It runs from source (one Python file, standard library only), needs no token and opens no connection unless you set `feed: true`.

## Setup

Add `.github/workflows/vlrs-check.yml`:

    name: VLRS check
    on: [push, pull_request]
    permissions:
      contents: read
    jobs:
      check:
        runs-on: ubuntu-latest
        steps:
          - uses: actions/checkout@<pinned commit>
          - uses: checkablelaw/vlrs-check@<pinned commit>

The result is in the job summary. The step never fails your build unless you add `with: { fail-on: issues }`.

On a pull request from a first-time contributor, GitHub holds the run until someone with write access approves it; that is the default for public repositories.

The check reads the checkout as it stands. If your workflow has steps that change it, put this step before any step that runs code from the pull request.

## What it reads

A VLRS run folder, or the shared shape from awesome-formal-law's STANDARDS.md: `formalisation.json` beside `results/faults.jsonl` or `results/faults.csv`. It looks in the folder you give, in `vlrs/`, and one folder down. You move no file.

A source or a target is named by text that is not empty, or by an object or list that is not empty. A number, `true` or `false` names nothing.

It reads only inside the folder you give. A folder or file that resolves outside it, through a link or a `..`, is not opened; the report names it as one issue.

## Limits

- A file over 64,000,000 bytes is not read, and a fault file or `checked-sample.csv` is read up to 100,000 rows: 100,000 lines that are not blank in a `.jsonl` file and 100,000 records in a `.csv` file, where a quoted field may run over several lines and still counts as one record. Each limit it meets is one issue.
- Text from your rows goes into the report as data: on one line, Markdown escaped, control and format characters visible, each field cut at 80 characters. A check lists at most 20 issues.

## What it does not do

- It asks no register. The dated check runs elsewhere.
- It does not interpret law and is no legal review.
- It does not change repository files; it writes the job summary.
- It reads no token. From the environment it reads its own settings, and with `feed: true` the runner's proxy settings.

## The feed request

With `feed: true` it makes one GET to the address in `feed-url`, by default `https://vlrs.org/feed/index.json`, and prints your entry. It reads only an https address and follows no redirect. The whole request, from name lookup to the last byte, stops after 20 seconds or 1,000,000 bytes. When it can't read the feed, the summary says why and the step's result doesn't change. The feed is off by default.

## Options

| Input | Default | |
|---|---|---|
| `path` | `.` | the folder to read |
| `fail-on` | `none` | `issues` fails the step when a row doesn't match the shape |
| `feed` | `false` | `true` prints your feed entry |
| `project` | | your feed id; empty finds it by repository name |
| `feed-url` | `https://vlrs.org/feed/index.json` | another https address for the feed, such as a mirror |

## Run it locally

    VC_PATH=path/to/repo python3 -I -B vlrs_check.py

Tests: `python3 -I -B -W error -m unittest discover -s tests`.

## Adapt your own fault file

No `formalisation.json` yet? `adapt.py` turns your own fault file into the shared shape:

    python3 -I -B adapt.py maps/<map>.json path/to/your/faults.csv out --commit <sha> --repo <url> --retrieved YYYY-MM-DD
    VC_PATH=out python3 -I -B vlrs_check.py

It writes `formalisation.json` and `results/faults.jsonl`, `faults.csv` and `summary.json` in `out`. It reads `.csv`, `.json` (one object or a list of objects) and `.jsonl` files, and a gzip file as its content. Standard library only, no network.

A map with layout `markdown` reads every GitHub pipe table in a Markdown file (a cell that is one code span or one link gives its content or address, and `\|` stays a pipe); give several files at once and the map's `files` gives each file's kind.
A map's `join` reads a second file of your repository, given with `--join path`, and merges its record into each row where the column `on` names match, so a `where` can keep rows by a verdict kept in that file.

A map is a JSON file in `maps/`. It names your columns and says how each one fills a shared field: `id`, `family`, `kind`, `basis`, `citation`, `target_citation` and the rest. A `lookup` picks fields by the value of one of your columns, such as a family for each of your own. Your row is kept in the output under the map's `keep` name, such as `his_row`. A `where` keeps a row only when each column it names has one of the values it lists, so rows you report apart from your faults are not written; the adapter prints how many rows it read and how many it kept. An `id_from` lists the columns that name a fault in your file, and an id built from `{hash}` hashes them with the file's name and the row's occurrence number among that file's rows that share them, so a row keeps its id when other rows come or go. A new layout needs a new map, not new code.

The maps shipped:

| Map | Reads |
|---|---|
| `richardsondx-faults` | `results/faults-internal.csv` and `faults-external.csv` of lean-ontario-law and lean-canadian-law |
| `richardsondx-source-record` | a source record `docs/<id>.json` of lean-toronto-law; not a fault, so call `adapt.adapt()` from Python |
| `ivanpayan-fallos-todos` | `results/fallos_todos.jsonl.gz` of IvanPayan/lean-spanish-law |
| `ls-lorenzo97-state-findings` | `results/state/findings.csv` of ls-lorenzo97/lean-italian-law |
| `degrootruben-dangling-refs` | `results/dangling-refs.csv.gz` of degrootruben/lean-dutch-law |
| `jessems-fedcons-findings` | `results/fedcons/findings.csv.gz` of jessems/lean-swiss-law |
| `swissspidy-faults` | `results/faults.csv` of swissspidy/lean-ch-law |
| `madeyexz-statute-faults` | `data/statutes/faults.json` of madeyexz/taiwan-law-lean, joined with `data/statutes/reviews.json` |
| `odeenchang-by-kind` | the six `reports/by_kind/*.md` of OdeenChang/uk-law-lean, given at once |

Each map's `describes` says how it reads the project's columns and which rows its `where` keeps: the rows the project counts as faults.

The rows come out undated. The adapter maps your columns; it does not date a reference against the law as it stood. The dated check runs elsewhere.

Under the Apache License 2.0, in `LICENSE`. Checkable Law is maintained by Steddle.
