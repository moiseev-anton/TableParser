import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from extraction_registry import register, verify, assess, change
from extraction_review import read_json, save_json
from prospective_extraction import digest
from prospective_review import prepare
from extraction_ml import FIELDS


class RegistryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.source = self.root / 'source'
        self.source.mkdir()
        for name in ('model.joblib', 'training_manifest.json', 'summary.json', 'predictions.json'):
            (self.source / name).write_text('{}')
        self.registry = self.root / 'registry'
        register(self.registry, 'v1', self.source)

    def test_snapshot_is_independent_and_cannot_be_overwritten(self):
        (self.source / 'model.joblib').write_text('changed')
        verify(self.registry, 'v1')
        with self.assertRaises(FileExistsError):
            register(self.registry, 'v1', self.source)
        with self.assertRaises(ValueError):
            register(self.registry, '../escape', self.source)

    def test_unvalidated_candidate_cannot_be_selected(self):
        self.assertFalse(assess(self.registry, 'v1')['eligible'])
        with self.assertRaisesRegex(ValueError, 'blocked'):
            change(self.registry, version='v1')
        self.assertFalse((self.registry / 'selection.json').exists())
        self.assertFalse((self.registry / 'selection.lock').exists())

    def test_rollback_checks_artifacts_and_retains_history(self):
        register(self.registry, 'v2', self.source)
        with patch('extraction_registry.assess', return_value={'eligible': True}):
            change(self.registry, version='v1')
            change(self.registry, version='v2')
        state = change(self.registry, rollback=True)
        self.assertEqual(state['active'], 'v1')
        self.assertEqual(len(state['history']), 3)
        (self.registry / 'versions/v2/model.joblib').write_text('tampered')
        with self.assertRaisesRegex(ValueError, 'artifact changed'):
            change(self.registry, rollback=True)

    def test_foreign_lock_is_preserved(self):
        lock = self.registry / 'selection.lock'
        lock.write_text('another writer')
        with self.assertRaises(FileExistsError):
            change(self.registry, version='v1')
        self.assertEqual(lock.read_text(), 'another writer')

    def test_gate_recalculates_labels_and_binds_model(self):
        metric = Path(__file__).resolve().parents[1] / 'extraction_ml.py'
        protocol = self.root / 'protocol.json'
        save_json(protocol, dict(schema_version=1, frozen_at='2026-09-08T20:00:00+03:00',
            known_raw=[], candidate_sha256={str(self.source / 'model.joblib'): digest(self.source / 'model.joblib'),
                                           str(metric): digest(metric)}))
        source = self.root / 'schedule_from_google_2026-09-09_10-00.csv'
        source.write_text('raw_cell\nФизика\n', encoding='utf-8')
        pack = self.root / 'pack'
        spans = [dict(field='subject', start=0, end=6, text='Физика')]
        with patch('prospective_review.predictor', return_value=lambda raw: spans):
            prepare(protocol, source, pack)
        path, = (pack / 'review').glob('*.json')
        item = read_json(path)
        item.update(status='reviewed', decision=dict(spans=spans, absent=[f for f in FIELDS if f != 'subject'],
                    complete=True, reviewer='test', evidence=''))
        save_json(path, item)
        policy = self.root / 'policy.json'
        save_json(policy, dict(minimum_reviewed_cells=1, minimum_exact_cell_accuracy=1,
                               maximum_excluded_fraction=0))
        self.assertTrue(assess(self.registry, 'v1', policy, pack)['eligible'])
        (self.source / 'model.joblib').write_text('different weights')
        register(self.registry, 'v2', self.source)
        self.assertIn('review_is_for_another_model', assess(self.registry, 'v2', policy, pack)['blockers'])
