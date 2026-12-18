#!/usr/bin/env python3
"""VLRS check: reads formalisation.json and its fault rows as they stand and reports their shape and internal consistency.

Standard library only. It changes no repository file and opens no connection, unless VC_FEED is true: then it makes one https GET
for the feed index and follows no redirect. Settings come from the environment: VC_PATH, VC_FAIL_ON (none or issues), VC_FEED,
VC_PROJECT, VC_FEED_URL.
"""
import collections
import csv
import datetime
import itertools
import json
import os
import re
import sys
import subprocess
import unicodedata
import urllib.error
import urllib.parse
import urllib.request

FAMILIES = {
    'reference': {'danglingRef', 'refToInactive', 'wrongReference'},
    'numbering': {'duplicateDesignation', 'designationGap'},
    'wording': {'wrongWord', 'missingWord', 'extraWord', 'punctuation', 'figureSlip'},
    'logic': {'contradiction', 'gap', 'impossibleRule', 'circular', 'conflictingDefinition', 'invertedRule'},
    'outdated': {'expired', 'staleName', 'heldUnconstitutional'},
}
BASES = ('proved', 'mechanical', 'reading')
LEXIFINA_FIELDS = ('jurisdiction', 'scope', 'as_of', 'sources', 'levels', 'prover', 'results', 'licence')
DATE_FIELDS = ('as_of', 'as_known_on', 'source_in_force_from', 'target_ended_on', 'held_from', 'held_until', 'coverage_from',
               'source_coverage_from', 'words_in_source_from', 'target_text_in_force_from')
SOURCE_FIELDS = ('citation', 'source_regulation', 'source')
TARGET_FIELDS = ('target_citation', 'target_regulation', 'target')
TEXT_FIELDS = ('id', 'family', 'kind', 'basis')
SKIP = {'.git', '.lake', 'node_modules', '.venv'}
SHOWN = 20
FILE_BYTES = 64_000_000
ROWS = 100_000
FIELD = 80
FEED_BYTES = 1_000_000
DEADLINE = 20
# Tests add 'http' to reach a loopback server; no setting changes this.
SCHEMES = ('https',)
FEED_URL = 'https://vlrs.org/feed/index.json'
LABELS = (('consistent', 'consistent'), ('differs_on_date', 'differs on date'), ('undetermined', 'undetermined'))
NOT_DONE = """### What this check does not do

- It asks no register. The dated check runs elsewhere.
- It does not interpret law and is no legal review.
- It does not change repository files; it writes the job summary.
- It reads no token. From the environment it reads its own settings, and with feed on the runner's proxy settings.
"""
MARKDOWN = re.compile(r'([\\`*_\[\]<>#|~])')
HIDDEN = ('Cc', 'Cf', 'Zl', 'Zp')


def visible(s, newline=False):
    """Control and format characters (Unicode Cc, Cf, Zl, Zp) shown escaped, newline kept when asked; unpaired surrogates escaped."""
    s = ''.join(ch.encode('unicode_escape').decode('ascii') if unicodedata.category(ch) in HIDDEN and not (newline and ch == '\n') else ch
                for ch in s)
    return s.encode('utf-8', 'backslashreplace').decode('utf-8')


def show(v, n=FIELD):
    """Repository text as one line of data: Markdown escaped, control characters and unpaired surrogates visible, cut at n characters."""
    s = v if isinstance(v, str) else repr(v)
    s = s[:n] + '...' if len(s) > n else s
    return visible(MARKDOWN.sub(r'\\\1', s))


def clean(text):
    """The last guard on all output: no control character but the newline, no unpaired surrogate, no line that starts with '::'."""
    return re.sub(r'(?m)^(\s*)::', r'\1\\::', visible(text, newline=True))


def is_date(v):
    if not isinstance(v, str) or not re.fullmatch(r'\d{4}-\d\d-\d\d', v):
        return False
    try:
        datetime.date.fromisoformat(v)
    except ValueError:
        return False
    return True


def names(v):
    """A name is text that is not blank, or, in a structured VLRS row, an object or list that is not empty. A boolean or number names nothing."""
    return (isinstance(v, str) and v.strip() != '') or (isinstance(v, (dict, list)) and len(v) > 0)


def filled(row, fields):
    return any(names(row.get(f)) for f in fields)


class Report:
    def __init__(self, where):
        self.where, self.read, self.checks, self.notes = where, [], [], []

    def check(self, name, tested, failures, total=None):
        """failures may be the first few of total; total defaults to all of them."""
        self.checks.append((name, tested, failures, len(failures) if total is None else total))

    @property
    def issues(self):
        return sum(t for _, _, _, t in self.checks)

    def markdown(self):
        out = [f'## VLRS check: `{self.where}`', ''] + [f'- {x}' for x in self.read] + ['']
        if self.checks:
            out += ['| Check | Tested | Issues |', '|---|---:|---:|']
            out += [f'| {n} | {t} | {k} |' for n, t, _, k in self.checks] + ['']
        listed = [(n, f, k) for n, _, f, k in self.checks if k]
        if listed:
            out += [f'### Issues ({self.issues})', '']
            for n, f, k in listed:
                shown = f[:SHOWN]
                more = f' and {k - len(shown)} more' if k > len(shown) else ''
                out.append(f'- {n}: ' + '; '.join(str(x) for x in shown) + more)
            out.append('')
        if self.notes:
            out += ['### Notes', ''] + [f'- {x}' for x in self.notes] + ['']
        return '\n'.join(out)


def inside(base, path):
    """base is the real path of the folder asked for, resolved once; path is followed through every link."""
    real = os.path.realpath(path)
    return real == base or real.startswith(base + os.sep)


def find_targets(root, base):
    """Returns the folders to check and the paths, as written, of folders or manifests that resolve outside base."""
    dirs = [root, os.path.join(root, 'vlrs')]
    if os.path.isdir(root):
        dirs += sorted(os.path.join(root, n) for n in os.listdir(root) if n not in SKIP and n != 'vlrs' and os.path.isdir(os.path.join(root, n)))
    targets, outside = [], []
    for d in dirs:
        form = os.path.join(d, 'formalisation.json')
        if not os.path.isfile(form):
            continue
        if not inside(base, d):
            outside.append(d)
        elif not inside(base, form):
            outside.append(form)
        else:
            targets.append(d)
    return targets, outside


def too_big(path):
    return os.path.getsize(path) > FILE_BYTES


def load(path):
    """Returns the rows, the first SHOWN lines that are no row object, how many lines are no row object, and whether the row cap
    was hit. The cap counts every line that is not blank in JSONL, read or not, and every record in CSV, where a quoted field may
    span lines."""
    if path.endswith('.jsonl'):
        rows, bad, nbad, seen = [], [], 0, 0
        with open(path, encoding='utf-8-sig') as f:
            for n, line in enumerate(f, 1):
                if not line.strip():
                    continue
                if seen == ROWS:
                    return rows, bad, nbad, True
                seen += 1
                try:
                    r = json.loads(line)
                except (ValueError, RecursionError):
                    r, why = None, f'line {n}'
                else:
                    why = f'line {n} is not an object'
                if isinstance(r, dict):
                    rows.append(r)
                    continue
                nbad += 1
                if len(bad) < SHOWN:
                    bad.append(why)
        return rows, bad, nbad, False
    # A field may be as long as the file: the caveats of one real row run to 134,106 characters, past csv's default of 131,072.
    csv.field_size_limit(FILE_BYTES)
    with open(path, encoding='utf-8-sig', newline='') as f:
        rows = list(itertools.islice(csv.DictReader(f), ROWS + 1))
    return rows[:ROWS], [], 0, len(rows) > ROWS


def results_dir(folder, form):
    return os.path.join(folder, form['results'] if isinstance(form.get('results'), str) else 'results/')


def fault_files(folder, form, base):
    """Returns the fault files to read, those named but missing, those that resolve outside base, and those of another extension."""
    named = [f.get('file') for f in form.get('result_files') or [] if isinstance(f, dict) and isinstance(f.get('file'), str)
             and os.path.basename(f['file']).startswith('faults')]
    paths = [os.path.join(folder, f) for f in named] or [os.path.join(results_dir(folder, form), f'faults.{e}') for e in ('jsonl', 'csv')]
    outside = [p for p in paths if os.path.lexists(p) and not inside(base, p)]
    other = [p for p in paths if p not in outside and os.path.splitext(p)[1] not in ('.jsonl', '.csv')]
    paths = [p for p in paths if p not in outside and p not in other]
    return [p for p in paths if os.path.isfile(p)], [p for p in paths if named and not os.path.isfile(p)], outside, other


def is_count(v):
    return isinstance(v, int) and not isinstance(v, bool) and v >= 0


def text_of(x, k):
    v = x.get(k)
    return v if isinstance(v, str) else None


def check_target(folder, root, base):
    rel = lambda p: show(os.path.relpath(p, root))
    r = Report(show(os.path.basename(base)) if os.path.realpath(folder) == base else rel(folder))
    manifest = os.path.join(folder, 'formalisation.json')
    if too_big(manifest):
        r.check('files are under the size cap', 1, [f'{rel(manifest)} is larger than {FILE_BYTES} bytes and was not read'])
        return r
    try:
        with open(manifest, encoding='utf-8-sig') as f:
            form = json.load(f)
        bad = [] if isinstance(form, dict) else ['it is not an object']
    except ValueError as e:
        form, bad = {}, [show(str(e))]
    r.check('formalisation.json parses', 1, bad)
    if bad:
        return r
    r.read.append(f"formalisation.json: jurisdiction {show(repr(form.get('jurisdiction')))}, as_of {show(repr(form.get('as_of')))}"
                  + (f", as_known_on {show(repr(form['as_known_on']))}" if 'as_known_on' in form else ''))
    missing = [k for k in LEXIFINA_FIELDS if k not in form]
    if missing:
        r.notes.append('formalisation.json has no ' + ', '.join(f'`{k}`' for k in missing) + ' (shared standards, section 1).')
    sources = [s for s in form.get('sources') or [] if isinstance(s, dict)] if isinstance(form.get('sources'), list) else []
    dates = [('as_of', form.get('as_of')), ('as_known_on', form.get('as_known_on'))]
    dates += [(f'sources[{i}].retrieved', s.get('retrieved')) for i, s in enumerate(sources)]
    dates = [(k, v) for k, v in dates if v is not None]
    r.check('formalisation.json dates are real days', len(dates), [f'{k} {show(repr(v))}' for k, v in dates if not is_date(v)])
    unpinned = [show(s.get('name') or s.get('url') or '?') for s in sources if not (s.get('sha256') or s.get('commit'))]
    if unpinned:
        r.notes.append(f'{len(unpinned)} of {len(sources)} sources carry neither `sha256` nor `commit` (shared standards, section 7): '
                       + '; '.join(unpinned[:3]) + (' ...' if len(unpinned) > 3 else '') + '.')

    if not isinstance(form.get('result_files', []), list):
        form = {**form, 'result_files': []}
    files, absent, outside, other = fault_files(folder, form, base)
    results = results_dir(folder, form)
    summary, sample = os.path.join(results, 'summary.json'), os.path.join(results, 'checked-sample.csv')
    outside += [p for p in (summary, sample) if os.path.lexists(p) and not inside(base, p)]
    if outside:
        r.check('files stay inside the folder asked for', len(outside) + len(files),
                [f'{rel(p)} is outside the folder asked for and was not opened' for p in outside])
    if other:
        r.check('fault files are .jsonl or .csv', len(other) + len(files), [f'{rel(p)} is not .jsonl or .csv and was not read' for p in other])
    if absent:
        r.check('fault files named in result_files exist', len(absent) + len(files), [rel(p) for p in absent])
    big = [p for p in files + [summary, sample] if p not in outside and os.path.isfile(p) and too_big(p)]
    if big:
        r.check('files are under the size cap', len(big), [f'{rel(p)} is larger than {FILE_BYTES} bytes and was not read' for p in big])
    skipped = bool(other or [p for p in outside + big if p not in (summary, sample)])
    files = [p for p in files if p not in big]
    if not files:
        if not skipped:
            r.check('a fault file is found', 1, ['no results/faults.jsonl or results/faults.csv'])
        return r
    sets = collections.defaultdict(dict)
    for p in files:
        stem, ext = os.path.splitext(p)
        sets[stem][ext] = p
    ident = lambda x: text_of(x, 'id') or None
    rows, read, unparsed, capped, pair_diffs, pairs, nbad = [], [], [], [], [], 0, 0
    for stem, exts in sets.items():
        got = {}
        for ext, p in sorted(exts.items()):
            try:
                got[ext], bads, k, hit = load(p)
            except (UnicodeDecodeError, csv.Error) as e:
                unparsed.append(f'{rel(p)}: {type(e).__name__}')
                nbad += 1
                continue
            unparsed += [f'{rel(p)} {b}' for b in bads]
            nbad += k
            if hit:
                capped.append(f'{rel(p)} has more than {ROWS} rows; the first {ROWS} were read')
            read.append((p, got[ext]))
        if not got:
            continue
        main = '.jsonl' if '.jsonl' in got else '.csv'
        if len(got) == 2:
            pairs += 1
            a = collections.Counter(ident(x) for x in got['.csv'])
            b = collections.Counter(ident(x) for x in got['.jsonl'])
            if a != b:
                only = sorted((a - b) + (b - a), key=str)
                pair_diffs.append(f'{rel(stem)}.csv and .jsonl differ in {len(only)} id(s): ' + ', '.join(show(k) for k in only[:5]))
        rows += got[main]
        r.read.append(', '.join(f'{rel(exts[e])}: {len(got[e])} rows' for e in sorted(got))
                      + (f'; totals count {rel(exts[main])}' if len(got) == 2 else ''))
    if nbad:
        r.check('fault files parse', nbad, unparsed, nbad)
    if capped:
        r.check('fault files are under the row cap', len(read), capped)
    if pairs:
        r.check('faults.csv and faults.jsonl hold the same ids', pairs, pair_diffs)

    every = [(p, i, x) for p, rs in read for i, x in enumerate(rs)]
    many = len(read) > 1
    label = lambda p, i, x: (f'{rel(p)} ' if many else '') + show(ident(x) or f'row {i + 1}')
    r.check('fields are text', len(every), [f'{label(p, i, x)} {k} {show(repr(x[k]))}' for p, i, x in every for k in TEXT_FIELDS
                                            if x.get(k) is not None and not isinstance(x[k], str)])
    ids = collections.Counter(ident(x) for x in rows if ident(x))
    r.check('every row has an id', len(every), [label(p, i, x) for p, i, x in every if not ident(x)])
    r.check('ids are unique', len(ids), [f'{show(k)} ({n} times)' for k, n in ids.items() if n > 1])
    r.check('family is one of the five', len(every),
            [f"{label(p, i, x)}: {show(repr(x.get('family')))}" for p, i, x in every if text_of(x, 'family') not in FAMILIES])
    r.check('basis is proved, mechanical or reading', len(every),
            [f"{label(p, i, x)}: {show(repr(x.get('basis')))}" for p, i, x in every if text_of(x, 'basis') not in BASES])
    bad_dates, tested = [], 0
    for p, i, x in every:
        values = [(k, x.get(k)) for k in DATE_FIELDS] + [('read_by.on', x['read_by'].get('on') if isinstance(x.get('read_by'), dict) else None)]
        for k, v in values:
            if v not in (None, ''):
                tested += 1
                if not is_date(v):
                    bad_dates.append(f'{label(p, i, x)} {k} {show(repr(v))}')
    r.check('dates are real days', tested, bad_dates)
    r.check('every row names a source', len(every), [label(p, i, x) for p, i, x in every if not filled(x, SOURCE_FIELDS)])
    refs = [(p, i, x) for p, i, x in every if text_of(x, 'family') == 'reference']
    r.check('every reference row names a target', len(refs), [label(p, i, x) for p, i, x in refs if not filled(x, TARGET_FIELDS)])
    own = collections.Counter(f"{x['family']}/{text_of(x, 'kind')}" for x in rows
                              if text_of(x, 'family') in FAMILIES and text_of(x, 'kind') not in FAMILIES[x['family']])
    if own:
        more = f' and {len(own) - SHOWN} more' if len(own) > SHOWN else ''
        r.notes.append("Kinds of the project's own, kept under a shared family: "
                       + ', '.join(f'{show(k)} {n}' for k, n in own.most_common(SHOWN)) + more + '.')
    unsaid = sum(1 for x in rows if text_of(x, 'basis') == 'reading' and not x.get('read_by'))
    if unsaid:
        r.notes.append(f'{unsaid} row(s) with basis `reading` don\'t say who read in `read_by` (a field from the VLRS 0.1.0-beta.2 draft).')

    s = None
    if os.path.isfile(summary) and summary not in outside + big:
        try:
            with open(summary, encoding='utf-8-sig') as f:
                s = json.load(f)
            bad = [] if isinstance(s, dict) else ['it is not an object']
        except ValueError as e:
            bad = [f'{rel(summary)}: {type(e).__name__}']
        r.check('summary.json parses', 1, bad)
        if bad:
            s = None
    if s is not None:
        diffs, tested = [], 0
        total = 'faults_total' if 'faults_total' in s else 'faults' if 'faults' in s and not isinstance(s['faults'], (list, dict)) else None
        if total:
            tested += 1
            if not is_count(s[total]):
                diffs.append(f'{total}: {show(repr(s[total]))} is not a count')
            elif s[total] != len(rows):
                diffs.append(f'total: says {s[total]}, rows give {len(rows)}')
        maps = [(key, field) for key, field in (('by_family', 'family'), ('by_kind', 'kind'), ('by_basis', 'basis')) if key in s]
        for key, field in maps:
            said = s[key]
            if not isinstance(said, dict):
                tested += 1
                diffs.append(f'{key}: {show(repr(said))} is not a map of counts')
                continue
            got = collections.Counter(text_of(x, field) for x in rows)
            for k in sorted(set(said) | set(got), key=str):
                tested += 1
                v = said.get(k, 0)
                if not is_count(v):
                    diffs.append(f'{key} {show(k)}: {show(repr(v))} is not a count')
                elif v != got.get(k, 0):
                    diffs.append(f'{key} {show(k)}: says {v}, rows give {got.get(k, 0)}')
        if total or maps:
            r.check('summary.json counts equal the rows', tested, diffs)
        else:
            r.notes.append(f'{rel(summary)} has no count in the shared shape (`faults_total`, `by_family`, `by_kind`, `by_basis`), so none was compared.')
    if os.path.isfile(sample) and sample not in outside + big:
        try:
            drawn, _, _, hit = load(sample)
            bad = []
        except (UnicodeDecodeError, csv.Error) as e:
            drawn, hit, bad = None, False, [f'{rel(sample)}: {type(e).__name__}']
        r.check('checked-sample.csv parses', 1, bad)
        if hit:
            r.check('checked-sample.csv is under the row cap', 1, [f'{rel(sample)} has more than {ROWS} rows; the first {ROWS} were read'])
        if drawn is not None:
            r.check('checked-sample.csv ids are fault rows', len(drawn), [show(x.get('id') or '(no id)') for x in drawn if x.get('id') not in ids])
    return r


def run(root):
    base = os.path.realpath(root)
    targets, outside = find_targets(root, base)
    reports = []
    for p in outside:
        r = Report(show(os.path.relpath(p, root)))
        r.check('files stay inside the folder asked for', 1, [f'{show(os.path.relpath(p, root))} is outside the folder asked for and was not opened'])
        reports.append(r)
    for t in targets:
        try:
            reports.append(check_target(t, root, base))
        except Exception as e:
            r = Report(show(os.path.relpath(t, root)))
            r.check('the check of this folder ran to the end', 1, [f'it stopped at {type(e).__name__}: {show(str(e))}'])
            reports.append(r)
    if not reports:
        results = os.path.join(root, 'results')
        seen = sorted(os.listdir(results)) if os.path.isdir(results) and inside(base, results) else []
        text = (f'## VLRS check: `{show(os.path.basename(base))}`\n\nNo `formalisation.json` was found in the folder, in `vlrs/` '
                'or one folder down, so no rows were checked. The check reads a VLRS run folder or the shared shape: `formalisation.json` '
                'beside `results/faults.jsonl` or `results/faults.csv`.\n')
        if seen:
            more = f' and {len(seen) - SHOWN} more' if len(seen) > SHOWN else ''
            text += '\n`results/` holds: ' + ', '.join(show(n) for n in seen[:SHOWN]) + more + '.\n'
        return text + '\n' + NOT_DONE, 0
    return '\n'.join(r.markdown() for r in reports) + '\n' + NOT_DONE, sum(r.issues for r in reports)


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


def get(url, schemes, limit):
    """One GET with no redirect, in the child process. Returns (data, why not)."""
    if urllib.parse.urlsplit(url).scheme not in schemes:
        return None, 'only an https address is read'
    opener = urllib.request.build_opener(NoRedirect)
    try:
        with opener.open(urllib.request.Request(url, headers={'User-Agent': 'vlrs-check'}), timeout=limit) as f:
            data = f.read(FEED_BYTES + 1)
            if len(data) > FEED_BYTES:
                return None, f'it holds more than {FEED_BYTES} bytes'
            return data, None
    except urllib.error.HTTPError as e:
        e.close()
        if 300 <= e.code < 400:
            return None, f'it answered with a redirect ({e.code}), which is not followed'
        return None, f'it answered with status {e.code}'
    except (OSError, ValueError) as e:
        return None, f'{type(e).__name__}: {e}'


def fetch(url):
    """get() in a child process that is killed at DEADLINE seconds, so name lookup, connect, headers and body share one budget."""
    try:
        done = subprocess.run([sys.executable, '-I', '-B', os.path.abspath(__file__), '--fetch', url, ','.join(SCHEMES), str(DEADLINE)],
                              capture_output=True, timeout=DEADLINE, stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        return None, f'it was not read in full within the deadline of {DEADLINE} seconds'
    if done.returncode == 0:
        return done.stdout, None
    why = done.stderr.decode('utf-8', 'replace').strip() if done.returncode == 3 else f'the reader stopped with code {done.returncode}'
    return None, show(why or 'no reason was given')


def feed_section(env):
    """The feed entry, or a feed message: no failure here changes the offline report or the exit."""
    try:
        return feed_entry(env)
    except Exception as e:
        return f'\n### Feed\n\nThe feed was not read: {type(e).__name__}: {show(str(e))}.\n'


def feed_entry(env):
    url = env.get('VC_FEED_URL') or FEED_URL
    head = '\n### Feed\n\n'
    parts = urllib.parse.urlsplit(url)
    if parts.scheme not in SCHEMES or not parts.hostname:
        return head + f'The feed address {show(url)} was not read: only an https address is read.\n'
    data, why = fetch(url)
    if why:
        return head + f'The feed at {show(url)} was not read: {why}.\n'
    try:
        index = json.loads(data)
    except ValueError as e:
        return head + f'The feed at {show(url)} is not JSON: {type(e).__name__}.\n'
    entries = index.get('entries') if isinstance(index, dict) else None
    if not isinstance(entries, list):
        return head + f'The feed at {show(url)} holds no list of entries.\n'
    want, repo = env.get('VC_PROJECT', ''), env.get('GITHUB_REPOSITORY', '').lower()
    hit = [e for e in entries if isinstance(e, dict) and (e.get('id') == want or (not want and repo and str(e.get('repository', '')).lower() == repo))]
    if not hit:
        return head + f"The feed has no entry for `{show(want or repo or '(no project given)')}`.\n"
    e = hit[0]
    counts = e.get('counts') if isinstance(e.get('counts'), dict) else {}
    register = e.get('register') if isinstance(e.get('register'), dict) else {}
    lines = [f"\n### Feed: `{show(e.get('id'))}`\n", f"- Repository: {show(e.get('repository'))}", f"- Register state as known on: {show(register.get('as_known_on'))}"]
    lines += [f'- {label}: {show(counts.get(k))}' for k, label in LABELS]
    if e.get('counts_at_commit'):
        lines.append(f"- Counts at the owner's commit: {show(e['counts_at_commit'])}")
    if e.get('url'):
        lines.append(f"- Entry: {show(e['url'], 200)}")
    return '\n'.join(lines) + '\n'


def emit(text):
    try:
        sys.stdout.write(text + '\n')
    except UnicodeEncodeError:
        sys.stdout.write(text.encode('ascii', 'backslashreplace').decode('ascii') + '\n')
    sys.stdout.flush()


def main(env=None):
    env = os.environ if env is None else env
    fail = env.get('VC_FAIL_ON', 'none') == 'issues'
    try:
        text, issues = run(env.get('VC_PATH') or '.')
        if env.get('VC_FEED', 'false') == 'true':
            text += feed_section(env)
    except Exception as e:
        text, issues = f'VLRS check stopped: {type(e).__name__}: {show(str(e))}\n', 1
    text = clean(text)
    if env.get('GITHUB_STEP_SUMMARY'):
        try:
            with open(env['GITHUB_STEP_SUMMARY'], 'a', encoding='utf-8') as f:
                f.write(text)
        except OSError as e:
            text += f'\nThe job summary could not be written: {type(e).__name__}.\n'
    try:
        emit(text)
    except OSError:
        pass
    return 1 if fail and issues else 0


if __name__ == '__main__':
    if sys.argv[1:2] == ['--fetch'] and len(sys.argv) == 5:
        data, why = get(sys.argv[2], tuple(sys.argv[3].split(',')), int(sys.argv[4]))
        if why:
            sys.stderr.buffer.write(why.encode('utf-8', 'backslashreplace'))
            sys.exit(3)
        sys.stdout.buffer.write(data)
        sys.exit(0)
    sys.exit(main())
