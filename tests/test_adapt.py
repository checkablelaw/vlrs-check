"""python3 -I -B -W error -m unittest discover -s tests"""
import gzip
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
import adapt as A  # noqa: E402
import vlrs_check as V  # noqa: E402

CSV = b'group,chapter,site,target\nen-statutes,90c12,s. 1,s. 99\nfr-statutes,90c12,s. 2,s. 98\n'
JSONL = [{'id': 'bb01', 'familia': 'interna', 'tipo': 'articuloNoExiste', 'como_se_sabe': 'demostrado_en_lean', 'norma': 'BOE-A-1-1',
          'sigla': 'Ley 1/2000', 'desde': 'Artículo 3', 'cita': 'artículo 9', 'ancla': '9', 'url': 'https://www.boe.es/x', 'recuento': 'fallo'},
         {'id': 'bb02', 'familia': 'texto', 'tipo': 'palabraRepetida', 'como_se_sabe': 'mecanico', 'norma': 'BOE-A-1-1',
          'sigla': 'Ley 1/2000', 'desde': 'Artículo 4', 'cita': 'la la', 'url': 'https://www.boe.es/x', 'recuento': 'fallo'},
         {'id': 'bb03', 'familia': 'enlace', 'tipo': 'derogadaDespues', 'como_se_sabe': 'demostrado_en_lean', 'norma': 'BOE-A-1-1',
          'sigla': 'Ley 1/2000', 'desde': 'Artículo 5', 'cita': 'Ley 2/1990', 'url': 'https://www.boe.es/x', 'recuento': 'no_es_fallo'}]

STATUTES = [{'id': 'aa01', 'law': '某法', 'level': 'law', 'pcode': 'A0000001', 'art': '第 2 條', 'kind': 'no-article', 'detail': '《某法》沒有第 9 條',
             'target_name': '某法', 'target_pcode': 'A0000001', 'tart': '第 9 條'},
            {'id': 'aa02', 'law': '某法', 'level': 'law', 'pcode': 'A0000001', 'art': '第 3 條', 'kind': 'missing-word', 'detail': '少了「條」字'}]
REVIEWS = {'aa02': {'reason': '不是錯', 'verdict': 'rejected'}, 'aa01': {'reason': '沒有第九條', 'verdict': 'confirmed'}}
MARKDOWN = '''# Adjacent Duplicate Word

| ID | Summary | Evidence | Official Source | Lean Theorem |
| :--- | :--- | :--- | :--- | :--- |

| ID | Summary | Evidence | Official Source | Lean Theorem |
| :--- | :--- | :--- | :--- | :--- |
| `dupword_1` | s.2 contains 'of of' | `of of\\|fi\\|cers` | [legislation.gov.uk](https://www.legislation.gov.uk/uksi/1998/23/article/2/made) | `proof_dupword_1` |
'''


def load_map(name):
    with open(os.path.join(HERE, 'maps', name), encoding='utf-8') as f:
        return json.load(f)


class Adapt(unittest.TestCase):
    def run_adapter(self, m, file_name, data, join=None):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        src, out, map_path = os.path.join(d.name, file_name), os.path.join(d.name, 'out'), os.path.join(d.name, 'map.json')
        with open(src, 'wb') as f:
            f.write(data)
        with open(map_path, 'w', encoding='utf-8') as f:
            json.dump(m, f)
        more = []
        if join:
            more = ['--join', os.path.join(d.name, 'join.json')]
            with open(more[1], 'wb') as f:
                f.write(join)
        p = subprocess.run([sys.executable, '-I', '-B', os.path.join(HERE, 'adapt.py'), map_path, src, out,
                            '--prefix', 't', '--retrieved', '2026-12-19'] + more, check=True, capture_output=True, text=True)
        self.stdout = p.stdout
        with open(os.path.join(out, 'results', 'faults.jsonl'), encoding='utf-8') as f:
            rows = [json.loads(t) for t in f]
        text, n = V.run(out)
        self.assertEqual(n, 0, text)
        return rows

    def test_csv(self):
        rows = self.run_adapter(load_map('richardsondx-faults.json'), 'faults-internal.csv', CSV)
        self.assertEqual([(x['id'], x['family'], x['kind'], x['basis'], x.get('jurisdiction')) for x in rows],
                         [('t-int-00002', 'reference', 'danglingRef', 'mechanical', 'ca-on'), ('t-int-00003', 'reference', 'danglingRef', 'mechanical', 'ca-on')])
        self.assertEqual(rows[0]['official_url'], 'https://www.ontario.ca/laws/90c12')
        self.assertNotIn('official_url', rows[1])
        self.assertEqual(rows[0]['his_row'], {'group': 'en-statutes', 'chapter': '90c12', 'site': 's. 1', 'target': 's. 99'})

    def test_json_list(self):
        m = {**load_map('ivanpayan-fallos-todos.json'), 'layout': 'json'}
        rows = self.run_adapter(m, 'fallos.json', json.dumps(JSONL).encode())
        self.assertEqual([(x['id'], x['his_line']) for x in rows], [('t-bb01', 1), ('t-bb02', 2)])
        self.assertEqual(rows[1]['his_row'], JSONL[1])

    def test_jsonl_gz_and_where_drops_a_row(self):
        data = gzip.compress(''.join(json.dumps(r, ensure_ascii=False) + '\n\n' for r in JSONL).encode())
        rows = self.run_adapter(load_map('ivanpayan-fallos-todos.json'), 'fallos_todos.jsonl.gz', data)
        self.assertEqual([(x['id'], x['family'], x['kind'], x['basis'], x['his_line']) for x in rows],
                         [('t-bb01', 'reference', 'articuloNoExiste', 'proved', 1), ('t-bb02', 'wording', 'palabraRepetida', 'mechanical', 3)])
        self.assertIn('3 rows from fallos_todos.jsonl.gz, 2 kept by where', self.stdout)
        self.assertEqual((rows[0]['target_citation'], rows[0]['target_unit']), ('artículo 9', '9'))
        self.assertEqual(rows[0]['his_row'], JSONL[0])

    def test_a_missing_required_column_is_a_map_error(self):
        with self.assertRaisesRegex(A.MapError, r"\['target'\] missing"):
            A.adapt(load_map('richardsondx-faults.json'), b'group,chapter,site\nen-statutes,90c12,s. 1\n', 'faults-internal.csv', 't')

    def test_where_on_a_column_the_map_does_not_list_is_a_map_error(self):
        with self.assertRaisesRegex(A.MapError, r"where names columns \['status'\]"):
            A.adapt({**load_map('richardsondx-faults.json'), 'where': {'status': ['x']}}, CSV, 'faults-internal.csv', 't')


    def test_join_and_where_drop_a_rejected_row(self):
        rows = self.run_adapter(load_map('madeyexz-statute-faults.json'), 'faults.json', json.dumps(STATUTES).encode(), json.dumps(REVIEWS).encode())
        self.assertEqual([(x['id'], x['family'], x['kind'], x['target_citation']) for x in rows], [('t-aa01', 'reference', 'no-article', '某法第 9 條')])
        self.assertIn('2 rows from faults.json, 1 kept by where', self.stdout)
        self.assertEqual(rows[0]['his_row'], {**STATUTES[0], **REVIEWS['aa01']})

    def test_markdown_table_with_an_escaped_pipe(self):
        rows = self.run_adapter(load_map('odeenchang-by-kind.json'), 'duplicate_word.md', MARKDOWN.encode())
        self.assertEqual([(x['id'], x['family'], x['kind'], x['words'], x['official_url'], x['his_line']) for x in rows],
                         [('t-a334f4db7800', 'wording', 'duplicate_word', 'of of|fi|cers', 'https://www.legislation.gov.uk/uksi/1998/23/article/2/made', 8)])

    def test_id_from_keeps_an_id_when_a_row_above_goes_and_tells_repeats_apart(self):
        m = {**load_map('richardsondx-faults.json'), 'id': '{prefix}-{hash}', 'id_from': ['chapter', 'site', 'target']}
        head, a, b = 'group,chapter,site,target\n', 'en-statutes,90c12,s. 1,s. 99\n', 'fr-statutes,90c12,s. 2,s. 98\n'
        both = [x['id'] for x in self.run_adapter(m, 'faults-internal.csv', (head + a + b + b).encode())]
        later = [x['id'] for x in self.run_adapter(m, 'faults-internal.csv', (head + b + b).encode())]
        digest = lambda *p: 't-' + hashlib.sha256('\x1f'.join(p).encode()).hexdigest()[:12]
        f = 'faults-internal.csv'
        self.assertEqual(both, [digest(f, '90c12', 's. 1', 's. 99', '1'), digest(f, '90c12', 's. 2', 's. 98', '1'), digest(f, '90c12', 's. 2', 's. 98', '2')])
        self.assertEqual(later, both[1:])

    def test_id_from_tells_the_same_row_in_two_files_apart(self):
        m, same = load_map('odeenchang-by-kind.json'), MARKDOWN.encode()
        ids = [r['id'] for name in ('dangling_section_citation.md', 'zombie_section_citation.md') for r in A.adapt(m, same, name, 't')[0]]
        self.assertEqual(len(ids), 2)
        self.assertNotEqual(ids[0], ids[1])

    def test_id_from_a_column_the_map_does_not_list_is_a_map_error(self):
        with self.assertRaisesRegex(A.MapError, r"id_from names columns \['status'\] the map does not list"):
            A.adapt({**load_map('richardsondx-faults.json'), 'id_from': ['status']}, CSV, 'faults-internal.csv', 't')

    def test_the_command_refuses_a_map_of_records_that_are_not_faults(self):
        with tempfile.TemporaryDirectory() as d:
            src = os.path.join(d, '813-12f.json')
            with open(src, 'w', encoding='utf-8') as f:
                json.dump({'id': '813-12f', 'source': 'https://www.toronto.ca/x.pdf', 'sha256': '0' * 64, 'edition': '2026-01-01', 'locator': 's. 1'}, f)
            p = subprocess.run([sys.executable, '-I', '-B', os.path.join(HERE, 'adapt.py'), os.path.join(HERE, 'maps', 'richardsondx-source-record.json'),
                                src, os.path.join(d, 'out')], capture_output=True, text=True)
        self.assertEqual(p.returncode, 2, p.stderr)
        self.assertIn('writes records that are not fault rows', p.stderr)

    def test_a_join_without_its_file_is_a_map_error(self):
        with self.assertRaisesRegex(A.MapError, 'joins data/statutes/reviews.json: give that file with --join'):
            A.adapt(load_map('madeyexz-statute-faults.json'), json.dumps(STATUTES).encode(), 'faults.json', 't')


if __name__ == '__main__':
    unittest.main()
