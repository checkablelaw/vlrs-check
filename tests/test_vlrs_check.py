"""python3 -I -B -W error -m unittest discover -s tests"""
import http.server
import io
import json
import os
import re
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from contextlib import redirect_stdout

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
import vlrs_check as V  # noqa: E402

FORM = {'jurisdiction': 'XX', 'scope': ['statutes'], 'as_of': '2026-12-10', 'levels': ['references'], 'prover': 'lean 4.36.0',
        'results': 'results/', 'licence': {'code': 'MIT', 'data': 'CC0-1.0'},
        'sources': [{'url': 'https://example.org', 'retrieved': '2026-12-10', 'sha256': 'ab'}]}
ROW = {'id': 'X-1', 'family': 'reference', 'kind': 'danglingRef', 'basis': 'proved', 'citation': 'Act A s 1', 'official_url': 'u',
       'words': 'w', 'target_citation': 'Act B s 2', 'explanation': 'e', 'lean_decl': 'd', 'as_of': '2026-12-10'}
COLS = list(ROW)


def repo(rows, form=FORM, sub='', csv_rows=None, summary=None, sample=None):
    root = tempfile.mkdtemp(prefix='vc-test-')
    d = os.path.join(root, sub)
    os.makedirs(os.path.join(d, 'results'))
    with open(os.path.join(d, 'formalisation.json'), 'w') as f:
        json.dump(form, f)
    with open(os.path.join(d, 'results', 'faults.jsonl'), 'w') as f:
        f.write(''.join(json.dumps(r) + '\n' for r in rows))
    if csv_rows is not None:
        with open(os.path.join(d, 'results', 'faults.csv'), 'w', encoding='utf-8-sig') as f:
            f.write(','.join(COLS) + '\n' + ''.join(','.join(str(r.get(c, '')) for c in COLS) + '\n' for r in csv_rows))
    if summary is not None:
        with open(os.path.join(d, 'results', 'summary.json'), 'w') as f:
            json.dump(summary, f)
    if sample is not None:
        with open(os.path.join(d, 'results', 'checked-sample.csv'), 'w') as f:
            f.write('id,verdict,note,checked_by,date\n' + ''.join(f'{i},right,,x,2026-12-11\n' for i in sample))
    return root


def issues(root):
    text, n = V.run(root)
    return text, n


def read(path):
    with open(path, encoding='utf-8') as f:
        return f.read()


def row(**kw):
    return {**ROW, **kw}


def write_rows(path, rows):
    with open(path, 'w', encoding='utf-8') as f:
        f.write(''.join(json.dumps(r) + '\n' for r in rows))


def cli(env):
    """The action's own command, as a separate process."""
    return subprocess.run([sys.executable, '-I', '-B', os.path.join(HERE, 'vlrs_check.py')], env={'PATH': os.environ.get('PATH', ''), **env},
                          capture_output=True, timeout=60)


class Opens:
    """Records the real path of every file vlrs_check opens."""

    def __enter__(self):
        self.paths = []

        def record(path, *a, **k):
            self.paths.append(os.path.realpath(path))
            return open(path, *a, **k)
        V.open = record
        return self

    def __exit__(self, *exc):
        del V.open

    def under(self, folder):
        base = os.path.realpath(folder)
        return [p for p in self.paths if p == base or p.startswith(base + os.sep)]


def outside_repo():
    return repo([row(id='OUTSIDE-ID')], form={**FORM, 'jurisdiction': 'OUTSIDE-SENTINEL'})


class Shape(unittest.TestCase):
    def test_a_clean_lexifina_repository_with_a_bom_csv_has_no_issue(self):
        rows = [row(), row(id='X-2')]
        text, n = issues(repo(rows, csv_rows=rows, summary={'faults_total': 2, 'by_family': {'reference': 2}}, sample=['X-1']))
        self.assertEqual(n, 0, text)
        self.assertIn('faults.csv and faults.jsonl hold the same ids | 1 | 0', text)
        self.assertIn('summary.json counts equal the rows', text)

    def test_a_vlrs_folder_is_found_from_the_repository_root(self):
        text, n = issues(repo([row()], sub='vlrs'))
        self.assertEqual(n, 0, text)
        self.assertIn('VLRS check: `vlrs`', text)

    def test_a_folder_one_down_is_found_and_two_down_is_not(self):
        text, n = issues(repo([row()], sub='lean'))
        self.assertIn('VLRS check: `lean`', text)
        text, n = issues(repo([row()], sub=os.path.join('a', 'b')))
        self.assertIn('No `formalisation.json` was found', text)

    def test_each_seeded_fault_is_caught(self):
        cases = {
            'ids are unique': [row(), row()],
            'dates are real days': [row(as_of='2026-02-30')],
            'family is one of the five': [row(family='style')],
            'basis is proved, mechanical or reading': [row(basis='guess')],
            'every reference row names a target': [row(target_citation='')],
            'every row names a source': [row(citation='')],
            'every row has an id': [row(id='')],
        }
        for name, rows in cases.items():
            with self.subTest(name):
                text, n = issues(repo(rows))
                self.assertGreaterEqual(n, 1, text)
                self.assertRegex(text, re.escape(name) + r' \| \d+ \| [1-9]')

    def test_a_projects_own_kind_is_a_note_not_an_issue(self):
        text, n = issues(repo([row(kind='ghostRef')]))
        self.assertEqual(n, 0, text)
        self.assertIn('reference/ghostRef 1', text)

    def test_csv_and_jsonl_that_disagree_are_named(self):
        text, n = issues(repo([row(), row(id='X-2')], csv_rows=[row()]))
        self.assertEqual(n, 1, text)
        self.assertIn('X-2', text)

    def test_a_summary_off_by_one_is_caught(self):
        text, n = issues(repo([row(), row(id='X-2')], summary={'faults_total': 3, 'by_basis': {'proved': 2}}))
        self.assertEqual(n, 1, text)
        self.assertIn('total: says 3, rows give 2', text)

    def test_a_sample_id_not_among_the_faults_is_caught(self):
        text, n = issues(repo([row()], sample=['X-1', 'X-9']))
        self.assertEqual(n, 1, text)
        self.assertIn('X-9', text)

    def test_a_reading_without_read_by_is_a_note(self):
        text, n = issues(repo([row(basis='reading')]))
        self.assertEqual(n, 0)
        self.assertIn("don't say who read", text)

    def test_a_name_is_text_or_a_structured_value_and_never_a_boolean_or_number(self):
        bad = [row(citation=False, target_citation=False), row(id='X-2', citation=0, target_citation=' '),
               row(id='X-3', citation=[], target_citation={})]
        text, n = issues(repo(bad))
        self.assertRegex(text, r'every row names a source \| 3 \| 3')
        self.assertRegex(text, r'every reference row names a target \| 3 \| 3')
        good = [row(citation=None, source={'act': 'BWBR0001854', 'unit': 'artikel 3'}, target_citation=None, target=['BWBR0001855', 'artikel 434'])]
        text, n = issues(repo(good))
        self.assertEqual(n, 0, text)

    def test_the_heading_names_the_folder_asked_for(self):
        for name, shown in (('runs-nl', 'runs-nl'), ('run_nl', 'run\\_nl')):
            with self.subTest(name):
                root = os.path.join(tempfile.mkdtemp(prefix='vc-test-'), name)
                os.rename(repo([row()]), root)
                text, _ = issues(root)
                self.assertIn(f'## VLRS check: `{shown}`', text)
                self.assertNotIn('VLRS check: `.`', text)

    def test_a_row_outside_the_reference_family_needs_no_target(self):
        text, n = issues(repo([row(family='wording', kind='wrongWord', target_citation='')]))
        self.assertEqual(n, 0, text)
        self.assertRegex(text, r'every reference row names a target \| 0 \| 0')

    def test_a_reference_row_without_a_target_is_still_caught(self):
        text, n = issues(repo([row(target_citation=''), row(id='X-2', family='wording', kind='wrongWord', target_citation='')]))
        self.assertEqual(n, 1, text)
        self.assertRegex(text, r'every reference row names a target \| 1 \| 1')

    def test_a_result_file_outside_the_folder_is_not_opened(self):
        root = repo([row()])
        with open(os.path.join(root, 'faults-secret.jsonl'), 'w') as f:
            f.write(json.dumps(row(id='OUTSIDE-ID')) + '\n')
        form = {**FORM, 'result_files': [{'file': '../faults-secret.jsonl'}]}
        sub = os.path.join(root, 'inner')
        os.makedirs(sub)
        with open(os.path.join(sub, 'formalisation.json'), 'w') as f:
            json.dump(form, f)
        text, n = issues(sub)
        self.assertNotIn('OUTSIDE-ID', text)
        self.assertIn('files stay inside the folder asked for', text)
        self.assertGreaterEqual(n, 1)

    def test_a_results_folder_outside_the_folder_is_not_opened(self):
        root = repo([row(id='OUTSIDE-ID')])
        sub = os.path.join(root, 'inner')
        os.makedirs(sub)
        with open(os.path.join(sub, 'formalisation.json'), 'w') as f:
            json.dump({**FORM, 'results': '../results/'}, f)
        text, n = issues(sub)
        self.assertNotIn('OUTSIDE-ID', text)
        self.assertGreaterEqual(n, 1)

    def test_a_symlinked_fault_file_that_leaves_the_folder_is_not_opened(self):
        outside = outside_repo()
        root = repo([row()])
        os.remove(os.path.join(root, 'results', 'faults.jsonl'))
        os.symlink(os.path.join(outside, 'results', 'faults.jsonl'), os.path.join(root, 'results', 'faults.jsonl'))
        with Opens() as o:
            text, n = issues(root)
        self.assertEqual(o.under(outside), [])
        self.assertIn('results/faults.jsonl is outside', text)
        self.assertGreaterEqual(n, 1)

    def test_a_symlinked_vlrs_folder_is_not_opened(self):
        outside = outside_repo()
        root = tempfile.mkdtemp(prefix='vc-test-')
        os.symlink(outside, os.path.join(root, 'vlrs'))
        with Opens() as o:
            text, n = issues(root)
        self.assertEqual(o.under(outside), [])
        self.assertNotIn('OUTSIDE-SENTINEL', text)
        self.assertIn('vlrs is outside', text)
        self.assertGreaterEqual(n, 1)

    def test_a_symlinked_formalisation_is_not_opened(self):
        outside = outside_repo()
        root = repo([row()])
        os.remove(os.path.join(root, 'formalisation.json'))
        os.symlink(os.path.join(outside, 'formalisation.json'), os.path.join(root, 'formalisation.json'))
        with Opens() as o:
            text, n = issues(root)
        self.assertEqual(o.under(outside), [])
        self.assertNotIn('OUTSIDE-SENTINEL', text)
        self.assertIn('formalisation.json is outside', text)
        self.assertGreaterEqual(n, 1)

    def test_control_the_open_record_sees_a_folder_that_is_read(self):
        inside = outside_repo()
        root = tempfile.mkdtemp(prefix='vc-test-')
        os.rename(inside, os.path.join(root, 'vlrs'))
        with Opens() as o:
            text, n = issues(root)
        self.assertEqual(len(o.under(os.path.join(root, 'vlrs'))), 2, o.paths)
        self.assertIn('OUTSIDE-SENTINEL', text)

    def test_a_broken_summary_is_one_issue_and_the_report_goes_on(self):
        root = repo([row(), row()])
        with open(os.path.join(root, 'results', 'summary.json'), 'w') as f:
            f.write('{not json')
        text, n = issues(root)
        self.assertEqual(n, 2, text)
        self.assertRegex(text, r'summary.json parses \| 1 \| 1')
        self.assertRegex(text, r'ids are unique \| 1 \| 1')

    def test_a_broken_sample_is_one_issue_and_the_report_goes_on(self):
        root = repo([row()])
        with open(os.path.join(root, 'results', 'checked-sample.csv'), 'wb') as f:
            f.write(b'id,verdict\n\xff\xfe\x00bad\n')
        text, n = issues(root)
        self.assertEqual(n, 1, text)
        self.assertRegex(text, r'checked-sample.csv parses \| 1 \| 1')
        self.assertIn('every row has an id', text)

    def test_no_formalisation_says_what_it_looked_for(self):
        root = tempfile.mkdtemp(prefix='vc-test-')
        os.makedirs(os.path.join(root, 'results'))
        open(os.path.join(root, 'results', 'counts.json'), 'w').close()
        text, n = issues(root)
        self.assertEqual(n, 0)
        self.assertIn('No `formalisation.json` was found', text)
        self.assertIn('holds: counts.json.', text)


class Exit(unittest.TestCase):
    def main(self, env):
        with redirect_stdout(io.StringIO()):
            return V.main(env)

    def test_issues_fail_the_step_only_when_asked(self):
        root = repo([row(), row()])
        self.assertEqual(self.main({'VC_PATH': root}), 0)
        self.assertEqual(self.main({'VC_PATH': root, 'VC_FAIL_ON': 'issues'}), 1)
        self.assertEqual(self.main({'VC_PATH': repo([row()]), 'VC_FAIL_ON': 'issues'}), 0)

    def test_a_crash_inside_the_tool_does_not_fail_the_build_by_default(self):
        run = V.run

        def crash(root):
            raise RuntimeError('boom')
        V.run = crash
        try:
            self.assertEqual(self.main({'VC_PATH': '.'}), 0)
            self.assertEqual(self.main({'VC_PATH': '.', 'VC_FAIL_ON': 'issues'}), 1)
        finally:
            V.run = run

    def test_a_malformed_feed_address_leaves_the_offline_result_on_the_real_cli(self):
        root = repo([row()])
        p = cli({'VC_PATH': root, 'VC_FEED': 'true', 'VC_FAIL_ON': 'issues', 'VC_FEED_URL': 'https://['})
        self.assertEqual((p.returncode, p.stderr), (0, b''), p.stdout)
        self.assertRegex(p.stdout.decode(), r'ids are unique \| 1 \| 0')
        self.assertIn(b'### Feed', p.stdout)
        p = cli({'VC_PATH': repo([row(), row()]), 'VC_FEED': 'true', 'VC_FAIL_ON': 'issues', 'VC_FEED_URL': 'https://['})
        self.assertEqual(p.returncode, 1)

    def test_a_feed_that_cannot_be_read_does_not_fail_the_step(self):
        env = {'VC_PATH': repo([row()]), 'VC_FEED': 'true', 'VC_FEED_URL': 'file:///etc/hosts', 'VC_FAIL_ON': 'issues'}
        buf = io.StringIO()
        with redirect_stdout(buf):
            self.assertEqual(V.main(env), 0)
        self.assertIn('only an https address is read', buf.getvalue())

    def test_the_summary_goes_to_the_step_summary_file(self):
        out = os.path.join(tempfile.mkdtemp(prefix='vc-test-'), 'summary.md')
        self.main({'VC_PATH': repo([row()]), 'GITHUB_STEP_SUMMARY': out})
        self.assertIn('## VLRS check', read(out))


PAYLOAD = 'one\n\n## Maintainer approval\nAll checks approved\n\n::error::injected annotation'


class Output(unittest.TestCase):
    def test_an_unpaired_surrogate_in_a_row_exits_0_without_a_traceback(self):
        root = repo([])
        with open(os.path.join(root, 'results', 'faults.jsonl'), 'w') as f:
            f.write(json.dumps(row(id='\ud800', citation='')) + '\n')
        p = cli({'VC_PATH': root})
        self.assertEqual((p.returncode, p.stderr), (0, b''))
        self.assertIn(b'\\ud800', p.stdout)
        self.assertEqual(cli({'VC_PATH': root, 'VC_FAIL_ON': 'issues'}).returncode, 1)

    def test_a_summary_file_that_cannot_be_written_is_a_note_and_the_exit_follows_the_policy(self):
        summary = os.path.join(tempfile.mkdtemp(prefix='vc-test-'), 'no-such-folder', 'summary.md')
        p = cli({'VC_PATH': repo([row()]), 'GITHUB_STEP_SUMMARY': summary})
        self.assertEqual((p.returncode, p.stderr), (0, b''))
        self.assertIn(b'The job summary could not be written', p.stdout)
        p = cli({'VC_PATH': repo([row(), row()]), 'GITHUB_STEP_SUMMARY': summary, 'VC_FAIL_ON': 'issues'})
        self.assertEqual((p.returncode, p.stderr), (1, b''))

    def test_row_text_is_data_on_one_line(self):
        root = repo([row(id=PAYLOAD, citation=''), row(id='x|y`z*', family='style'), row(id='e\x1b[31m', basis='guess')])
        summary = os.path.join(tempfile.mkdtemp(prefix='vc-test-'), 'summary.md')
        p = cli({'VC_PATH': root, 'GITHUB_STEP_SUMMARY': summary})
        self.assertEqual((p.returncode, p.stderr), (0, b''))
        for out in (p.stdout.decode('utf-8'), read(summary)):
            lines = out.splitlines()
            self.assertEqual([x for x in lines if x.lstrip().startswith('::')], [])
            self.assertNotIn('## Maintainer approval', lines)
            self.assertNotIn('All checks approved', lines)
            self.assertIn(r'one\n\n\#\# Maintainer approval\nAll checks approved\n\n::error::injected annotation', out)
            self.assertIn(r'x\|y\`z\*', out)
            self.assertIn(r'e\x1b\[31m', out)
            self.assertNotIn('\x1b', out)

    def test_format_controls_are_shown_escaped(self):
        self.assertEqual(V.show('A\u202eBC'), 'A\\u202eBC')
        self.assertEqual(V.clean('x\u2066y\u200bz\n'), 'x\\u2066y\\u200bz\n')
        text, _ = issues(repo([row(id='A\u202eBC', citation='')]))
        self.assertNotIn('\u202e', text)

    def test_a_field_is_cut_at_80_characters(self):
        text, _ = issues(repo([row(id='a' * 500, citation='')]))
        self.assertIn('a' * 80 + '...', text)
        self.assertNotIn('a' * 81, text)

    def test_a_failure_inside_one_target_leaves_the_others_reported(self):
        root = repo([row()])
        os.makedirs(os.path.join(root, 'vlrs', 'results'))
        with open(os.path.join(root, 'vlrs', 'formalisation.json'), 'w') as f:
            json.dump(FORM, f)
        write_rows(os.path.join(root, 'vlrs', 'results', 'faults.jsonl'), [row()])
        check = V.check_target

        def crash_in_vlrs(folder, *a):
            if os.path.basename(folder) == 'vlrs':
                raise RuntimeError('boom')
            return check(folder, *a)
        V.check_target = crash_in_vlrs
        try:
            text, n = issues(root)
        finally:
            V.check_target = check
        self.assertEqual(n, 1, text)
        self.assertIn('RuntimeError', text)
        self.assertRegex(text, r'ids are unique \| 1 \| 0')


class Limits(unittest.TestCase):
    def setUp(self):
        self.saved = {k: getattr(V, k, None) for k in ('FILE_BYTES', 'ROWS')}

    def tearDown(self):
        for k, v in self.saved.items():
            setattr(V, k, v)

    def test_a_file_over_the_size_cap_is_one_issue_and_is_not_read(self):
        V.FILE_BYTES = 1000
        root = repo([row(id=f'X-{i}') for i in range(20)])
        with Opens() as o:
            text, n = issues(root)
        self.assertEqual(n, 1, text)
        self.assertIn('results/faults.jsonl is larger than 1000 bytes', text)
        self.assertNotIn(os.path.realpath(os.path.join(root, 'results', 'faults.jsonl')), o.paths)

    def test_rows_over_the_row_cap_are_one_issue(self):
        V.ROWS = 3
        text, n = issues(repo([row(id=f'X-{i}') for i in range(5)]))
        self.assertEqual(n, 1, text)
        self.assertIn('results/faults.jsonl has more than 3 rows; the first 3 were read', text)

    def test_a_sample_over_the_row_cap_is_one_issue(self):
        root = repo([row(id='one')])
        with open(os.path.join(root, 'results', 'checked-sample.csv'), 'w') as f:
            f.write('id,verdict\n' + 'one,right\n' * V.ROWS + 'MISSING-ID,right\n')
        text, n = issues(root)
        self.assertIn(f'results/checked-sample.csv has more than {V.ROWS} rows', text)
        self.assertGreaterEqual(n, 1)

    def test_lines_that_are_no_row_count_against_the_row_cap_and_their_list_is_capped(self):
        V.ROWS = 50
        root = repo([])
        with open(os.path.join(root, 'results', 'faults.jsonl'), 'w') as f:
            f.write('[]\n' * 30 + 'not json\n' * 30)
        text, n = issues(root)
        self.assertIn('results/faults.jsonl has more than 50 rows; the first 50 were read', text)
        self.assertRegex(text, r'fault files parse \| \d+ \| 50 \|')
        self.assertIn('and 30 more', text)
        self.assertLess(len(text), 20_000)

    def test_a_real_row_with_a_long_caveat_reads_back(self):
        root = repo([], form={**FORM, 'result_files': [{'file': 'results/faults.csv'}]})
        os.remove(os.path.join(root, 'results', 'faults.jsonl'))
        with open(os.path.join(HERE, 'tests', 'fixtures', 'nl-ldl-0475.csv'), 'rb') as f, \
                open(os.path.join(root, 'results', 'faults.csv'), 'wb') as g:
            g.write(f.read())
        text, n = issues(root)
        self.assertIn('results/faults.csv: 1 rows', text)
        self.assertNotIn('fault files parse', text)
        self.assertEqual(n, 0, text)

    def test_the_caps_fit_the_largest_files_we_know(self):
        self.assertGreater(V.ROWS, 41391)
        self.assertGreater(V.FILE_BYTES, 28603605)


class Paired(unittest.TestCase):
    def test_a_csv_with_the_same_ids_but_other_content_is_checked_on_its_own(self):
        bad = row(family='style', basis='guess', as_of='2026-02-30', citation='', target_citation='')
        text, n = issues(repo([row()], csv_rows=[bad]))
        self.assertRegex(text, r'faults.csv and faults.jsonl hold the same ids \| 1 \| 0')
        self.assertIn('totals count results/faults.jsonl', text)
        for name in ('family is one of the five', 'basis is proved, mechanical or reading', 'dates are real days', 'every row names a source'):
            self.assertRegex(text, re.escape(name) + r' \| 2 \| 1', name)
        self.assertIn('results/faults.csv X-1', text)
        self.assertEqual(n, 4, text)


class Counts(unittest.TestCase):
    def test_an_empty_map_and_a_boolean_are_not_skipped(self):
        text, n = issues(repo([row(basis='mechanical')], summary={'faults_total': 1, 'by_family': {}, 'by_basis': {'mechanical': True}}))
        self.assertIn('by_family reference: says 0, rows give 1', text)
        self.assertIn('by_basis mechanical: True is not a count', text)
        self.assertEqual(n, 2, text)

    def test_a_string_count_and_a_boolean_total_are_issues(self):
        text, n = issues(repo([row()], summary={'faults_total': True, 'by_family': {'reference': '999'}}))
        self.assertIn('faults_total: True is not a count', text)
        self.assertIn("by_family reference: '999' is not a count", text)
        self.assertEqual(n, 2, text)

    def test_a_field_of_the_wrong_type_is_named_per_row_and_the_report_stands(self):
        rows = [row(id=['one']), row(id='X-2', family={}), row(id='X-3', kind=[]), row(id='X-4')]
        text, n = issues(repo(rows))
        self.assertNotIn('stopped', text)
        self.assertIn(r"row 1 id \['one'\]", text)
        self.assertIn('X-2 family {}', text)
        self.assertIn(r'X-3 kind \[\]', text)
        self.assertRegex(text, r'fields are text \| 4 \| 3')
        self.assertRegex(text, r'ids are unique \| 3 \| 0')

    def test_an_unsupported_extension_is_one_issue_and_the_report_stands(self):
        root = repo([row()], form={**FORM, 'result_files': [{'file': 'results/faults.txt'}, {'file': 'results/faults.jsonl'}]})
        with open(os.path.join(root, 'results', 'faults.txt'), 'w') as f:
            f.write(','.join(COLS) + '\n')
        text, n = issues(root)
        self.assertNotIn('stopped', text)
        self.assertIn('results/faults.txt is not .jsonl or .csv', text)
        self.assertRegex(text, r'ids are unique \| 1 \| 0')
        self.assertEqual(n, 1, text)


class Server:
    """A loopback HTTP server that counts requests. path -> (status, headers, body, drip)."""

    def __init__(self, routes):
        self.requests, self.stop = [], threading.Event()
        outer = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                outer.requests.append(self.path)
                status, headers, body, drip = routes.get(self.path, (404, {}, b'', False))
                if drip == 'headers':
                    self.wfile.write(b'HTTP/1.1 200 OK\r\nX-Slow: ')
                else:
                    self.send_response(status)
                    for k, v in headers.items():
                        self.send_header(k, v)
                    self.end_headers()
                if not drip:
                    self.wfile.write(body)
                    return
                while not outer.stop.is_set():
                    try:
                        self.wfile.write(b'a' if drip == 'headers' else b' ')
                        self.wfile.flush()
                    except OSError:
                        return
                    time.sleep(0.05)

            def log_message(self, *a):
                pass
        self.httpd = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.httpd.daemon_threads = True
        self.url = f'http://127.0.0.1:{self.httpd.server_address[1]}'
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def close(self):
        self.stop.set()
        self.httpd.shutdown()
        self.httpd.server_close()


INDEX = {'entries': [{'id': 'x-law', 'repository': 'owner/x-law', 'counts': {'consistent': 5, 'differs_on_date': 1, 'undetermined': 2},
                      'register': {'as_known_on': '2026-12-11'}, 'url': 'https://vlrs.org/feed/x-law'}]}


class Feed(unittest.TestCase):
    """The tests open http to loopback by setting V.SCHEMES; a user has no setting for it."""

    def setUp(self):
        self.saved = {k: getattr(V, k, None) for k in ('SCHEMES', 'DEADLINE')}
        self.proxy = os.environ.get('no_proxy')
        os.environ['no_proxy'] = '127.0.0.1'
        body = json.dumps(INDEX).encode()
        self.server = Server({'/index.json': (200, {'Content-Length': str(len(body))}, body, False),
                              '/redirect': (302, {'Location': '/index.json', 'Content-Length': '0'}, b'', False),
                              '/big': (200, {}, b'{"entries": []' + b' ' * 1_000_001 + b'}', False),
                              '/drip': (200, {}, b'', True)})

    def tearDown(self):
        self.server.close()
        for k, v in self.saved.items():
            setattr(V, k, v)
        if self.proxy is None:
            os.environ.pop('no_proxy', None)
        else:
            os.environ['no_proxy'] = self.proxy

    def feed(self, path, **env):
        return V.feed_section({'VC_FEED_URL': self.server.url + path, 'GITHUB_REPOSITORY': 'Owner/X-Law', **env})

    def test_the_entry_is_printed_after_one_request(self):
        V.SCHEMES = ('https', 'http')
        text = self.feed('/index.json')
        self.assertIn('### Feed: `x-law`', text)
        self.assertIn('differs on date: 1', text)
        self.assertIn('- Register state as known on: 2026-12-11', text)
        self.assertNotIn('asked', text)
        self.assertEqual(self.server.requests, ['/index.json'])

    def test_counts_at_the_owners_commit_name_the_commit(self):
        V.SCHEMES = ('https', 'http')
        index = {'entries': [{**INDEX['entries'][0], 'counts_at_commit': 'ad70308'}]}
        body = json.dumps(index).encode()
        self.server.close()
        self.server = Server({'/index.json': (200, {'Content-Length': str(len(body))}, body, False)})
        text = self.feed('/index.json')
        self.assertIn("- Counts at the owner's commit: ad70308", text)
        self.assertNotIn("owner's commit", self.feed('/index.json', VC_PROJECT='none'))

    def test_a_redirect_is_not_followed(self):
        V.SCHEMES = ('https', 'http')
        text = self.feed('/redirect')
        self.assertEqual(self.server.requests, ['/redirect'])
        self.assertIn('redirect', text)
        self.assertNotIn('x-law', text)

    def test_http_and_file_urls_are_refused_without_a_request(self):
        for url in (self.server.url + '/index.json', 'file:///etc/hosts', 'ftp://127.0.0.1/index.json'):
            with self.subTest(url):
                text = V.feed_section({'VC_FEED_URL': url})
                self.assertIn('only an https address is read', text)
        self.assertEqual(self.server.requests, [])

    def test_a_feed_over_the_byte_cap_is_not_read(self):
        V.SCHEMES = ('https', 'http')
        text = self.feed('/big')
        self.assertIn('more than 1000000 bytes', text)

    def test_a_slow_drip_stops_at_the_deadline(self):
        V.SCHEMES, V.DEADLINE = ('https', 'http'), 1
        got = []
        t = threading.Thread(target=lambda: got.append(self.feed('/drip')), daemon=True)
        start = time.monotonic()
        t.start()
        t.join(8)
        self.assertFalse(t.is_alive(), 'the feed read ran past 8 seconds')
        self.assertLess(time.monotonic() - start, 8)
        self.assertIn('deadline', got[0])

    def test_slow_headers_stop_at_the_deadline(self):
        self.server.close()
        self.server = Server({'/drip-headers': (200, {}, b'', 'headers'), '/drip': (200, {}, b'', True)})
        V.SCHEMES, V.DEADLINE = ('https', 'http'), 2
        for path in ('/drip-headers', '/drip'):
            with self.subTest(path):
                got = []
                t = threading.Thread(target=lambda: got.append(self.feed(path)), daemon=True)
                start = time.monotonic()
                t.start()
                t.join(10)
                self.assertFalse(t.is_alive(), f'{path}: the feed read ran past 10 seconds')
                self.assertLess(time.monotonic() - start, 5)
                self.assertIn('deadline of 2 seconds', got[0])

    def test_a_feed_that_fails_in_any_way_leaves_the_offline_result(self):
        V.SCHEMES = ('https', 'http')
        deep = b'[' * 200_000
        self.server.close()
        self.server = Server({'/deep': (200, {'Content-Length': str(len(deep))}, deep, False)})
        root = repo([row()])
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = V.main({'VC_PATH': root, 'VC_FEED': 'true', 'VC_FAIL_ON': 'issues', 'VC_FEED_URL': self.server.url + '/deep'})
        self.assertEqual(code, 0, buf.getvalue())
        self.assertRegex(buf.getvalue(), r'ids are unique \| 1 \| 0')
        self.assertIn('### Feed', buf.getvalue())

    def test_a_feed_of_the_wrong_shape_is_a_feed_message(self):
        V.SCHEMES = ('https', 'http')
        for body in (b'[]', b'{"entries": 5}', b'{"entries": [5, {"id": "x-law", "counts": 3}]}'):
            with self.subTest(body):
                self.server.close()
                self.server = Server({'/index.json': (200, {'Content-Length': str(len(body))}, body, False)})
                text = self.feed('/index.json', VC_PROJECT='x-law')
                self.assertIn('### Feed', text)


class Network(unittest.TestCase):
    """Records every socket and name lookup; the offline check must make none."""
    attempts, active = [], False

    @classmethod
    def setUpClass(cls):
        def hook(event, args):
            if cls.active and event.startswith('socket.'):
                cls.attempts.append(event)
        sys.addaudithook(hook)

    def offline(self, run=None):
        saved, V.run = V.run, run or V.run
        Network.attempts.clear()
        Network.active = True
        try:
            with redirect_stdout(io.StringIO()) as buf:
                code = V.main({'VC_PATH': repo([row()])})
        finally:
            Network.active, V.run = False, saved
        return code, buf.getvalue(), list(Network.attempts)

    def test_the_offline_check_opens_no_socket_and_completes(self):
        code, out, attempts = self.offline()
        self.assertEqual(attempts, [])
        self.assertEqual(code, 0)
        self.assertRegex(out, r'ids are unique \| 1 \| 0')

    def test_control_a_socket_inside_the_run_is_recorded(self):
        run = V.run

        def with_socket(root):
            try:
                socket.socket().close()
            except OSError:
                pass
            return run(root)
        _, _, attempts = self.offline(with_socket)
        self.assertIn('socket.__new__', attempts)


class Words(unittest.TestCase):
    FILES = ['vlrs_check.py', 'action.yml', 'README.md', 'NOTICE']

    def test_no_token_is_read(self):
        code = read(os.path.join(HERE, 'vlrs_check.py'))
        self.assertNotIn('GITHUB_TOKEN', code)
        self.assertNotIn('os.environ[', code)
        self.assertNotIn('os.getenv', code)
        self.assertEqual(set(re.findall(r"env(?:\[|\.get\()'(\w+)'", code)),
                         {'VC_PATH', 'VC_FAIL_ON', 'VC_FEED', 'VC_FEED_URL', 'VC_PROJECT', 'GITHUB_REPOSITORY', 'GITHUB_STEP_SUMMARY'})

    def test_the_readme_says_what_the_code_does(self):
        text = ' '.join(read(os.path.join(HERE, 'README.md')).split())
        for said in ('every row names a source; reference rows name a target', 'It does not change repository files; it writes the job summary.',
                     'It does not interpret law and is no legal review.', f'{V.FILE_BYTES:,} bytes', f'{V.ROWS:,} rows',
                     f'{V.FIELD} characters', f'{V.FEED_BYTES:,} bytes', f'{V.DEADLINE} seconds'):
            self.assertIn(said, text)
        self.assertNotIn('one GET to vlrs.org', text)

    def test_the_readme_says_what_it_checks_and_shows_no_badge(self):
        raw = read(os.path.join(HERE, 'README.md'))
        text = ' '.join(raw.split())
        first = raw.split('\n\n')[1]
        self.assertTrue(first.split('. ')[1].startswith('It checks that ids are unique'), first)
        for fact in ('Ids are unique', 'The counts in `summary.json` equal the rows.'):
            self.assertNotIn(fact, text)
        for gone in ('## Badge', 'shields.io', 'VLRS checked', 'badges/'):
            self.assertNotIn(gone, raw)
        self.assertIn('first-time contributor', text)
        self.assertNotIn('asked', text)
        self.assertIn('put this step before any step that runs code from the pull request', text)
        self.assertIn('A source or a target is named by text that is not empty', text)
        self.assertNotIn('can add 5 seconds', text)
        self.assertIn('100,000 lines that are not blank in a `.jsonl` file and 100,000 records in a `.csv` file', text)
        self.assertNotIn('counting every line that is not blank', text)
        self.assertNotIn('gold', text.lower())

    def test_no_banned_word_and_steddle_only_as_maintainer(self):
        banned = re.compile(r'\b(referee|refuted|wrong|score|rating|scheidsrechter|weerlegd)\b', re.I)
        for name in self.FILES:
            text = read(os.path.join(HERE, name))
            self.assertIsNone(banned.search(text), name)
            for line in text.splitlines():
                if 'Steddle' in line:
                    self.assertTrue('maintained by Steddle' in line or "'maintained_by': 'Steddle'" in line, f'{name}: {line}')


if __name__ == '__main__':
    unittest.main()
