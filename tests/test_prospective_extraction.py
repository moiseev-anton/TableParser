import tempfile
import unittest
from pathlib import Path

from extraction_review import save_json
from prospective_extraction import audit, is_future, select


class ProspectiveTests(unittest.TestCase):
    def test_old_observations_are_not_independent(self):
        protocol = {'frozen_at': '2026-09-08T21:00:30+03:00'}
        self.assertFalse(is_future(Path('schedule_from_google_2026-09-08_21-00.csv'), protocol))
        self.assertTrue(is_future(Path('schedule_from_google_2026-09-09_08-00.csv'), protocol))

    def test_exact_and_near_duplicates_are_excluded(self):
        known = ['Математика Иванов И.И. (1207)']
        counts, novel = select([known[0], known[0].lower(),
                               'Математика Иванов И.И. (1208)', 'Физкультура'], known)
        self.assertEqual(counts, dict(known=1, near_known=1, novel=1))
        self.assertEqual(novel, ['Физкультура'])

    def test_changed_candidate_rejected_before_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            candidate = base / 'model'
            candidate.write_text('changed')
            protocol = base / 'protocol.json'
            save_json(protocol, dict(schema_version=1, candidate_sha256={str(candidate): 'wrong'}))
            with self.assertRaisesRegex(ValueError, 'candidate changed'):
                audit(protocol, base / 'source.csv', base / 'output')
            self.assertFalse((base / 'output').exists())
