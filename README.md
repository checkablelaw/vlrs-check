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

Under the Apache License 2.0, in `LICENSE`. Checkable Law is maintained by Steddle.
