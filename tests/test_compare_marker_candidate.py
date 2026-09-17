import tempfile
import unittest
from pathlib import Path

from compare_marker_candidate import compare
from extraction_review import read_json, save_json


class MarkerComparisonTests(unittest.TestCase):
    def test_same_explicit_migration_for_both_models_and_originals_untouched(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            a, b = root/'before', root/'after'
            raw = '(СР 1ч)'
            note = dict(field='annotation', start=0, end=7, text=raw)
            broad = dict(note, field='part')
            narrow = dict(field='part', start=4, end=6, text='1ч')
            row = dict(id='x', raw_cell=raw, expected_spans=[note, broad],
                       predicted_spans=[note, broad])
            for folder, prediction in [(a, [note,broad]), (b, [note,narrow])]:
                folder.mkdir()
                save_json(folder/'known_cases.json', [dict(row, predicted_spans=prediction)])
                save_json(folder/'structural_cases.json', [dict(row, expected_spans=[note,narrow],
                                                              predicted_spans=prediction)])
            saved = (a/'known_cases.json').read_bytes()
            compare(a, b, root/'result')
            result = read_json(root/'result/summary.json')
            self.assertEqual(result['migrated_labels'], 1)
            self.assertEqual(result['cohorts']['known']['states']['fixed'], 1)
            self.assertEqual(result['cohorts']['structural']['states']['fixed'], 1)
            self.assertEqual((a/'known_cases.json').read_bytes(), saved)
            altered = dict(row, raw_cell='changed')
            save_json(b/'known_cases.json', [altered])
            with self.assertRaisesRegex(ValueError, 'cohorts differ'):
                compare(a, b, root/'bad')
