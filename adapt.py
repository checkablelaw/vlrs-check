"""Adapter: a project's own fault file into rows in the shared shape that vlrs_check.py reads.

The column mapping is data, a map in maps/<name>.json, so another project's layout needs a new map and no new code.
Standard library only, no network.

    python3 -I -B adapt.py <map.json> <input>... <out folder> [--join FILE] [--prefix P] [--commit C] [--repo URL] [--retrieved YYYY-MM-DD]

writes <out>/formalisation.json and, for a fault layout, <out>/results/faults.jsonl, faults.csv and summary.json.
A map's templates are Python format strings over the input row's columns, plus prefix, list, line and hash.
hash is the first 12 hex digits of the sha256 of the input file's name, the map's id_from columns and the record's
occurrence number among the records of that file with the same values, joined by U+001F, so an id built from it stays
when other rows come or go, and the same row in two files of one map gets two ids.
A column the row lacks fills in as empty text. A map's lookup picks more templates by the value of a column.
Layouts: csv, json (one object, or a list of objects), jsonl (one object per line) and markdown (every pipe table in the file);
a gzip file is read as its content. Several inputs of one map give one folder; the map's files tell them apart.
A map's join reads a second file of the same repository, given with --join, and merges its record into each row by a key column.
"""
import argparse, collections, csv, gzip, hashlib, io, json, os, re

SHARED = ['id', 'family', 'kind', 'basis', 'citation', 'official_url', 'words', 'target_citation', 'explanation', 'lean_decl', 'as_of']


class MapError(ValueError):
    pass


def fill(templates, values):
    out = {}
    for k, t in templates.items():
        if k == 'list':
            continue
        if isinstance(t, str):
            v = t.format(**values)
            if v:
                out[k] = v
        else:
            out[k] = t
    return out


def cells(line):
    """The cells of one table row: outer pipes dropped, split on pipes that are not escaped, trimmed, \\| read as |.
    A cell that is one code span is read as its content, a cell that is one link as its address."""
    s = line.strip()
    s = s[1:] if s.startswith('|') else s
    s = s[:-1] if s.endswith('|') and not s.endswith('\\|') else s
    out = []
    for c in re.split(r'(?<!\\)\|', s):
        c = c.strip().replace('\\|', '|')
        code, link = re.fullmatch(r'(`+)(.+?)\1', c), re.fullmatch(r'\[[^\]]*\]\(([^()\s]+)\)', c)
        if code:
            c = code[2][1:-1] if len(code[2]) > 2 and code[2][0] == code[2][-1] == ' ' and code[2].strip() else code[2]
        elif link:
            c = link[1]
        out.append(c)
    return out


def markdown_tables(text):
    """The columns and rows of every GitHub pipe table: a header row, a separator row with as many cells, then rows up to a line that is blank or has no pipe.
    A body row with fewer cells is filled with empty text; cells past the header are dropped."""
    lines, cols, recs, n = text.splitlines(), [], [], 0
    while n + 1 < len(lines):
        head = cells(lines[n]) if '|' in lines[n] else []
        sep = cells(lines[n + 1]) if '|' in lines[n + 1] else []
        if not head or len(sep) != len(head) or not all(re.fullmatch(r':?-+:?', c) for c in sep):
            n += 1
            continue
        cols += head
        n += 2
        while n < len(lines) and lines[n].strip() and '|' in lines[n]:
            body = cells(lines[n])[:len(head)]
            recs.append((n + 1, dict(zip(head, body + [''] * (len(head) - len(body))))))
            n += 1
    return list(dict.fromkeys(cols)), recs


def records(m, data, keyed=''):
    """keyed names the column for the keys of a json file that is one object of objects, each key a record."""
    if data[:2] == b'\x1f\x8b':
        data = gzip.decompress(data)
    if m['layout'] == 'markdown':
        return markdown_tables(data.decode('utf-8-sig'))
    if m['layout'] == 'csv':
        reader = csv.DictReader(io.StringIO(data.decode('utf-8-sig')))
        cols = reader.fieldnames or []
        return cols, [(n, r) for n, r in enumerate(reader, 2)]
    if m['layout'] == 'json':
        x = json.loads(data)
        if keyed and isinstance(x, dict):
            recs = [(n, {keyed: k, **v} if isinstance(v, dict) else v) for n, (k, v) in enumerate(x.items(), 1)]
        else:
            recs = [(n, r) for n, r in enumerate(x, 1)] if isinstance(x, list) else [(1, x)]
    elif m['layout'] == 'jsonl':
        recs = [(n, json.loads(t)) for n, t in enumerate(data.decode('utf-8-sig').splitlines(), 1) if t.strip()]
    else:
        raise MapError(f"layout {m['layout']!r} is not csv, json, jsonl or markdown")
    bad = [n for n, r in recs if not isinstance(r, dict)]
    if bad:
        raise MapError(f'record {bad[0]} is not an object')
    return list(dict.fromkeys(k for _, r in recs for k in r)), recs


def join(m, cols, recs, joined):
    """Merges into each record the record of the join file whose column on[1] equals its column on[0].
    A record with no match gets no column of the join file, so a where on such a column drops it."""
    j = m['join']
    if joined is None:
        raise MapError(f"the map {m['name']} joins {j['file']}: give that file with --join")
    left, right = j['on']
    jcols, jrecs = records(j, joined, right if j.get('keyed') else '')
    if right not in jcols:
        raise MapError(f"{j['file']}: column {right!r} missing; the file has {jcols}")
    both = sorted((set(cols) & set(jcols)) - {right})
    if both:
        raise MapError(f"{j['file']} has columns {both} that the input has too")
    by = {}
    for line, r in jrecs:
        k = str(r.get(right, ''))
        if k in by:
            raise MapError(f"{j['file']}: {right} {k!r} is on records {by[k][0]} and {line}")
        by[k] = line, r
    merged = [(n, {**r, **by.get(str(r.get(left, '')), (0, {}))[1]}) for n, r in recs]
    return list(dict.fromkeys(cols + jcols)), merged


def adapt(m, data, name, prefix, joined=None):
    """Rows of one input file and the number of records read. name is the file's base name, matched against the map's files.
    joined is the content of the map's join file. A map's where keeps a record only when, for every column it names, the record's value is in the list."""
    cols, recs = records(m, data)
    if 'join' in m:
        cols, recs = join(m, cols, recs, joined)
    missing = [c for c in m['columns']['required'] if c not in cols or any(c not in r for _, r in recs)]
    if missing:
        raise MapError(f'{name}: columns {missing} missing; the file has {cols}')
    known = set(m['columns']['required']) | set(m['columns']['optional'])
    where = m.get('where', {})
    if set(where) - known:
        raise MapError(f'where names columns {sorted(set(where) - known)} the map does not list')
    id_from = m.get('id_from', [])
    if set(id_from) - known:
        raise MapError(f'id_from names columns {sorted(set(id_from) - known)} the map does not list')
    seen = collections.Counter()
    per_file = m['files'].get(name, {})
    if m['files'] and not per_file:
        raise MapError(f'{name} is not a file the map {m["name"]} names: {sorted(m["files"])}')
    rows = []
    for line, r in recs:
        parts = tuple(str('' if r.get(c) is None else r[c]) for c in id_from)
        seen[parts] += 1
        digest = hashlib.sha256('\x1f'.join((name,) + parts + (str(seen[parts]),)).encode()).hexdigest()[:12]
        if any(str('' if r.get(c) is None else r[c]) not in keep for c, keep in where.items()):
            continue
        values = dict.fromkeys(known, '')
        values.update((k, '' if v is None else v) for k, v in r.items() if k in known)
        values.update(prefix=prefix, list=per_file.get('list', ''), line=line, hash=digest)
        x = {'id': m['id'].format(**values)}
        x.update(fill(m['row'], values))
        for col, by_value in m['lookup'].items():
            x.update(fill(by_value.get(str(values.get(col, '')), {}), values))
        x.update(fill(per_file, values))
        x[m['keep']] = {k: values[k] for k in cols if k in known and k in r}
        x['his_file'], x['his_line'] = name, line
        rows.append(x)
    return rows, len(recs)


def write_folder(out, rows, form):
    os.makedirs(os.path.join(out, 'results'), exist_ok=True)
    with open(os.path.join(out, 'formalisation.json'), 'w', encoding='utf-8') as f:
        json.dump(form, f, ensure_ascii=False, indent=2)
        f.write('\n')
    write_rows(os.path.join(out, 'results', 'faults'), rows)
    summary = {'faults': len(rows)}
    for key, field in (('by_family', 'family'), ('by_kind', 'kind'), ('by_basis', 'basis')):
        summary[key] = dict(sorted(collections.Counter(x[field] for x in rows).items()))
    with open(os.path.join(out, 'results', 'summary.json'), 'w', encoding='utf-8') as f:
        json.dump(summary, f, ensure_ascii=False, indent=2)
        f.write('\n')


def write_rows(stem, rows):
    """stem.jsonl and stem.csv."""
    with open(stem + '.jsonl', 'w', encoding='utf-8') as f:
        for x in rows:
            f.write(json.dumps(x, ensure_ascii=False) + '\n')
    write_csv(stem + '.csv', rows)


def write_csv(path, rows):
    """The shared columns first, then the rest by name; a list or object is written as JSON in its cell."""
    cols = SHARED + sorted({k for x in rows for k in x} - set(SHARED))
    with open(path, 'w', encoding='utf-8', newline='') as f:
        w = csv.DictWriter(f, cols, lineterminator='\n')
        w.writeheader()
        for x in rows:
            w.writerow({k: json.dumps(v, ensure_ascii=False) if isinstance(v, (list, dict)) else v for k, v in x.items()})


def source(o, label, name, data):
    src = {'name': label, 'url': o.repo, 'file': name, 'sha256': hashlib.sha256(data).hexdigest()}
    if o.commit:
        src['commit'] = o.commit
    if o.retrieved:
        src['retrieved'] = o.retrieved
    return src


def main():
    a = argparse.ArgumentParser()
    a.add_argument('map')
    a.add_argument('input', nargs='+')
    a.add_argument('out')
    a.add_argument('--join', help="the map's join file")
    a.add_argument('--prefix', default='row')
    a.add_argument('--name', help="the input's file name in its repository, if the local name differs; one input only")
    a.add_argument('--commit', default='')
    a.add_argument('--repo', default='')
    a.add_argument('--retrieved', default='')
    a.add_argument('--as-of', default='')
    o = a.parse_args()
    with open(o.map, encoding='utf-8') as f:
        m = json.load(f)
    if o.name and len(o.input) > 1:
        a.error('--name takes one input')
    if bool(o.join) != ('join' in m):
        a.error(f'the map {m["name"]} has a join file: give it with --join' if o.join is None else f'the map {m["name"]} has no join')
    joined = None
    if o.join:
        with open(o.join, 'rb') as f:
            joined = f.read()
    rows, read, names, sources = [], 0, [], []
    for path in o.input:
        with open(path, 'rb') as f:
            data = f.read()
        name = o.name or os.path.basename(path)
        r, n = adapt(m, data, name, o.prefix, joined)
        rows += r
        read += n
        names.append(name)
        sources.append(source(o, f'{m["name"]}: {name}', name, data))
    if any('family' not in x for x in rows):
        a.error(f'the map {m["name"]} writes records that are not fault rows: call adapt.adapt() from Python')
    if 'join' in m:
        sources.append(source(o, f'{m["name"]}: {m["join"]["file"]}', m['join']['file'], joined))
    name = ', '.join(names)
    jur = sorted({x['jurisdiction'] for x in rows if 'jurisdiction' in x})
    form = {'jurisdiction': jur[0] if len(jur) == 1 else jur, 'scope': ['references'], 'as_of': o.as_of or o.retrieved,
            'sources': sources, 'levels': ['references'], 'prover': 'none (adapter only)', 'results': 'results/',
            'licence': {'note': "the rows carry the source project's locators under its licence"}}
    write_folder(o.out, rows, form)
    if 'where' in m:
        print(f'{read} rows from {name}, {len(rows)} kept by where, into {o.out}')
    else:
        print(f'{len(rows)} rows from {name} into {o.out}')


if __name__ == '__main__':
    main()
