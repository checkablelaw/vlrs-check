"""python3 -I -B -W error -m unittest discover -s tests"""
import gzip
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


def load_map(name):
    with open(os.path.join(HERE, 'maps', name), encoding='utf-8') as f:
        return json.load(f)


class Adapt(unittest.TestCase):
    def run_adapter(self, m, file_name, data):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        src, out, map_path = os.path.join(d.name, file_name), os.path.join(d.name, 'out'), os.path.join(d.name, 'map.json')
        with open(src, 'wb') as f:
            f.write(data)
        with open(map_path, 'w', encoding='utf-8') as f:
            json.dump(m, f)
        p = subprocess.run([sys.executable, '-I', '-B', os.path.join(HERE, 'adapt.py'), map_path, src, out,
                            '--prefix', 't', '--retrieved', '2026-12-19'], check=True, capture_output=True, text=True)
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


if __name__ == '__main__':
    unittest.main()
