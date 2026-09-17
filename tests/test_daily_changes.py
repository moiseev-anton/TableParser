import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from daily_changes import classify, prepare_changes
from extraction_review import read_json, save_json
from prospective_extraction import digest
from prospective_review import score


class DailyChangesTests(unittest.TestCase):
    def test_cohorts_distinguish_case_format_near_and_new(self):
        raw = 'Математика Иванов И.И. (1409)'
        result = classify([raw, raw.lower(), raw.replace('1409', '1407'), 'Практика'], [raw])
        self.assertEqual({k: len(v) for k, v in result.items()},
                         dict(known_exact=1, format_changed=1, near_known=1, novel=1))

    def test_pack_preserves_diagnostic_status_and_limits_before_inference(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            model = root / 'model.joblib'
            model.write_text('fake')
            metric = Path(__file__).resolve().parents[1] / 'extraction_ml.py'
            protocol = root / 'protocol.json'
            raw = 'Математика Иванов И.И. (1409)'
            save_json(protocol, dict(schema_version=1, frozen_at='2026-09-08T10:00:00+03:00',
                candidate_sha256={str(model): digest(model), str(metric): digest(metric)}, known_raw=[raw]))
            source = root / 'schedule_from_google_2026-09-09_12-00.csv'
            source.write_text('raw_cell\n'+raw+'\n'+raw.lower()+'\n'+raw.replace('1409','1407')+'\n', encoding='utf-8')
            output = root / 'pack'
            with patch('prospective_review.predictor', return_value=lambda text: []):
                prepare_changes(protocol, source, output, limit=1)
            audit = read_json(output / 'audit.json')
            self.assertFalse(audit['prospective'])
            self.assertEqual(audit['unselected_changes'], 1)
            self.assertEqual(len(read_json(output / 'predictions.json')), 1)
            path, = (output / 'review').glob('*.json')
            item = read_json(path)
            item['status'] = 'excluded'
            item['decision'].update(complete=True, reviewer='test', evidence='ambiguous')
            save_json(path, item)
            score(output, root / 'result')
            self.assertIn('Diagnostic', read_json(root / 'result/result.json')['scope'])
