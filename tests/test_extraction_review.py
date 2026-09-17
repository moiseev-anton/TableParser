import copy
import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from extraction_review import (confirm, connect, export_labels, load_source, make_item,
                               save_json, select_rows, validate)


class BoundaryReviewTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.dataset = self.root / 'dataset.jsonl'
        self.row = {'id': 'example', 'raw_cell': 'Физика иванов (14079)',
                    'lessons': [dict(subject='Физика', teacher='Иванов И.И.', classroom='1409', part=0, subgroup=0)],
                    'split': 'test', 'output_status': 'confirmed_output', 'sources': [],
                    'unresolved': [], 'spans': []}
        self.dataset.write_text(json.dumps(self.row) + '\n', encoding='utf-8')
        digest = hashlib.sha256(self.dataset.read_bytes()).hexdigest()
        self.item = make_item(self.row, self.dataset, digest)
        self.item['decision'].update(complete=True, reviewer='owner', evidence='checked boundaries', spans=[
            {'target': 'subject', 'start': 0, 'end': 6, 'text': 'Физика'},
            {'target': 'teacher', 'start': 7, 'end': 13, 'text': 'иванов'},
            {'target': 'classroom', 'start': 15, 'end': 20, 'text': '14079'},
        ])
        # Positions are Unicode characters; corrected classroom need not occur in raw.
        self.path = self.root / 'example.json'
        self.db = self.root / 'labels.sqlite3'

    def test_surface_and_normalized_values_are_separate(self):
        validate(self.item, self.row)
        self.assertEqual(self.item['targets']['classroom'], '1409')

    def test_wrong_offsets_and_missing_field_are_rejected(self):
        broken = copy.deepcopy(self.item)
        broken['decision']['spans'][0]['end'] = 5
        with self.assertRaisesRegex(ValueError, 'exact raw substring'):
            validate(broken, self.row)
        broken = copy.deepcopy(self.item)
        broken['decision']['spans'].pop()
        with self.assertRaisesRegex(ValueError, 'Every target'):
            validate(broken, self.row)

    def test_absence_requires_explanation(self):
        self.item['decision']['spans'].pop()
        self.item['decision']['absent']['classroom'] = ''
        with self.assertRaises(ValueError):
            validate(self.item, self.row)
        self.item['decision']['absent']['classroom'] = 'Value supplied externally; no reliable surface'
        self.item['decision']['ignored'] = [dict(start=15, end=20, text='14079', reason='Uncertain source fragment')]
        validate(self.item, self.row)

    def test_complete_fields_cannot_hide_unlabeled_meaningful_text(self):
        self.item['decision']['spans'][1].update(end=12, text='ивано')
        with self.assertRaisesRegex(ValueError, 'Unlabeled'):
            validate(self.item, self.row)

    def test_confirmation_needs_explicit_completeness_and_author(self):
        for field, value in [('complete', False), ('reviewer', ''), ('evidence', '')]:
            broken = copy.deepcopy(self.item)
            broken['decision'][field] = value
            with self.assertRaises(ValueError):
                validate(broken, self.row)

    def test_modified_source_values_and_dataset_are_rejected(self):
        self.item['targets']['teacher'] = 'Другой И.И.'
        with self.assertRaisesRegex(ValueError, 'Source text'):
            validate(self.item, self.row)
        self.dataset.write_text('{}\n', encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'dataset changed'):
            load_source(self.item)

    def test_overlap_is_rejected(self):
        self.item['decision']['spans'][1].update(start=0, end=6, text='Физика')
        with self.assertRaisesRegex(ValueError, 'Overlapping'):
            validate(self.item, self.row)

    def test_nested_part_annotation_is_supported(self):
        row = dict(self.row, raw_cell='Физика (СР 1ч)', lessons=[dict(subject='Физика', teacher=None,
                   classroom=None, part=1, subgroup=0,
                   annotations=[dict(raw='(СР 1ч)', kind='self_study', text='Самостоятельная работа')])])
        item = make_item(row, self.dataset, 'unused')
        item['decision'].update(complete=True, reviewer='owner', evidence='nested', spans=[
            dict(target='subject', start=0, end=6, text='Физика'),
            dict(target='annotation:0', start=7, end=14, text='(СР 1ч)'),
            dict(target='part', start=7, end=14, text='(СР 1ч)')])
        validate(item, row)

    def test_idempotence_export_and_revocation_do_not_revive_old_revision(self):
        save_json(self.path, self.item)
        first = confirm(self.path, self.db)
        self.assertEqual(confirm(self.path, self.db), first)
        self.item['decision']['evidence'] = 'second explicit review'
        save_json(self.path, self.item)
        second = confirm(self.path, self.db)
        self.assertNotEqual(first, second)
        self.assertEqual(export_labels(self.db, self.root / 'export1'), 1)
        db = connect(self.db)
        with db:
            db.execute('INSERT INTO boundary_revocations VALUES(?,?,?,?)', (second, 'owner', 'wrong', 'now'))
        db.close()
        self.assertEqual(export_labels(self.db, self.root / 'export2'), 0)
        with self.assertRaisesRegex(ValueError, 'revoked'):
            confirm(self.path, self.db)

    def test_prepare_is_pending_and_selection_does_not_take_training_rows(self):
        item = make_item(self.row, self.dataset, 'unused')
        self.assertEqual(item['status'], 'pending')
        self.assertFalse(item['decision']['complete'])
        pool = [self.row, dict(self.row, id='duplicate'), dict(self.row, id='train', split='train')]
        selected = select_rows(pool, 12)
        self.assertEqual(len(selected), 1)
        self.assertEqual(selected[0]['split'], 'test')

    def test_conflicting_values_for_same_raw_cannot_be_exported_as_gold(self):
        save_json(self.path, self.item)
        confirm(self.path, self.db)
        other = copy.deepcopy(self.row)
        other['id'] = 'other'
        other['lessons'][0]['teacher'] = 'Иванов П.П.'
        dataset = self.root / 'other.jsonl'
        dataset.write_text(json.dumps(other) + '\n', encoding='utf-8')
        item = make_item(other, dataset, hashlib.sha256(dataset.read_bytes()).hexdigest())
        item['decision'] = copy.deepcopy(self.item['decision'])
        path = self.root / 'other.json'
        save_json(path, item)
        confirm(path, self.db)
        with self.assertRaisesRegex(ValueError, 'Conflicting'):
            export_labels(self.db, self.root / 'conflict')
        self.assertFalse((self.root / 'conflict').exists())


if __name__ == '__main__':
    unittest.main()
