import copy
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from extraction_ml import FIELDS
from extraction_review import read_json, save_json
from prospective_extraction import digest
from prospective_review import prepare, score, validate_review


class ProspectiveReviewTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.model = self.base / 'model.joblib'
        self.model.write_text('mock weights')
        metric = Path(__file__).resolve().parents[1] / 'extraction_ml.py'
        self.protocol = self.base / 'protocol.json'
        save_json(self.protocol, dict(schema_version=1, frozen_at='2026-09-08T20:00:00+03:00',
            candidate_sha256={str(self.model): digest(self.model), str(metric): digest(metric)}, known_raw=[]))
        self.source = self.base / 'schedule_from_google_2026-09-09_09-00.csv'
        self.source.write_text('raw_cell\nФизика Иванов\n', encoding='utf-8')
        self.spans = [dict(field='subject', start=0, end=6, text='Физика'),
                      dict(field='teacher', start=7, end=13, text='Иванов')]
        self.pack = self.base / 'pack'

    def prepared(self, predictions=None):
        predictions = self.spans if predictions is None else predictions
        with patch('prospective_review.predictor', return_value=lambda raw: predictions):
            prepare(self.protocol, self.source, self.pack)
        path, = (self.pack / 'review').glob('*.json')
        return path

    def reviewed(self, path):
        item = read_json(path)
        item['status'] = 'reviewed'
        item['decision'] = dict(spans=copy.deepcopy(self.spans),
            absent=[f for f in FIELDS if f not in ('subject', 'teacher')],
            complete=True, reviewer='test', evidence='')
        save_json(path, item)
        return item

    def test_prepare_has_no_predictions_in_review_and_score_uses_frozen_answers(self):
        path = self.prepared(self.spans[:1])
        item = read_json(path)
        self.assertEqual(item['decision']['spans'], [])
        self.assertNotIn('predicted_spans', item)
        self.reviewed(path)
        score(self.pack, self.base / 'result')
        result = read_json(self.base / 'result/result.json')
        self.assertEqual(result['exact_cell_accuracy'], 0)
        self.assertEqual(result['metrics']['fields']['teacher']['fn'], 1)
        self.assertEqual(result['value_metrics']['fields']['teacher']['fn'], 1)
        self.assertEqual(result['value_metric_policy'], 'outer_parentheses_v1')

    def test_pending_missing_and_mutated_reviews_rejected(self):
        path = self.prepared()
        with self.assertRaisesRegex(ValueError, 'incomplete'):
            score(self.pack, self.base / 'result')
        item = self.reviewed(path)
        item['raw_cell'] += '.'
        save_json(path, item)
        with self.assertRaisesRegex(ValueError, 'raw text changed'):
            score(self.pack, self.base / 'result')
        path.unlink()
        with self.assertRaisesRegex(ValueError, 'missing'):
            score(self.pack, self.base / 'result')

    def test_tampered_predictions_rejected(self):
        path = self.prepared()
        self.reviewed(path)
        save_json(self.pack / 'predictions.json', [])
        with self.assertRaisesRegex(ValueError, 'Frozen pack changed'):
            score(self.pack, self.base / 'result')

    def test_exclusions_are_counted_not_correct(self):
        path = self.prepared()
        item = read_json(path)
        item.update(status='excluded')
        item['decision'].update(complete=True, reviewer='test', evidence='Ambiguous source')
        save_json(path, item)
        score(self.pack, self.base / 'result')
        result = read_json(self.base / 'result/result.json')
        self.assertEqual(len(result['excluded']), 1)
        self.assertIsNone(result['exact_cell_accuracy'])
        self.assertIsNone(result['value_cell_accuracy'])

    def test_invalid_offsets_and_absent_fields_rejected(self):
        path = self.prepared()
        item = self.reviewed(path)
        source = dict(id=item['id'], raw_cell=item['raw_cell'])
        item['decision']['spans'][1]['end'] = 12
        with self.assertRaisesRegex(ValueError, 'offsets'):
            validate_review(item, source)
        item = self.reviewed(path)
        item['decision']['absent'].append('teacher')
        with self.assertRaisesRegex(ValueError, 'not both'):
            validate_review(item, source)

    def test_empty_pack_has_no_accuracy(self):
        self.source.write_text('raw_cell\n', encoding='utf-8')
        with patch('prospective_review.predictor') as loader:
            prepare(self.protocol, self.source, self.pack)
            loader.assert_not_called()
        score(self.pack, self.base / 'result')
        self.assertIsNone(read_json(self.base / 'result/result.json')['metrics'])
