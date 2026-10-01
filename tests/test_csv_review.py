import csv
import json
import tempfile
import unittest
from pathlib import Path

from csv_review import inspect, apply
from knowledge_store import KnowledgeStore
from schedule_csv import write_schedule_file
from review_queue import item_id, process_lessons
from types import SimpleNamespace


class CSVReviewTests(unittest.TestCase):
    def test_compact_export_preserves_notes_and_evidence_after_archiving(self):
        notes = [dict(kind='consultation', text='Консультация', raw='(Консультация 1ч)', duration_hours=1)]
        write_schedule_file(self.path, [dict(self.row, annotations=notes,
            diagnostics=['teacher_vacancy'], extraction_model_sha256='model-hash')])
        with self.path.open(encoding='utf-8-sig', newline='') as stream:
            columns = csv.DictReader(stream).fieldnames
        self.assertNotIn('annotations', columns)
        self.assertNotIn('extraction_model_sha256', columns)
        self.edit(review_action='confirm')
        archive = self.root / 'archive'
        archive.mkdir()
        old = self.path
        self.path = archive / old.name
        old.rename(self.path)
        Path(str(old) + '.review.json').rename(Path(str(self.path) + '.review.json'))
        plans, warnings = inspect(self.path)
        self.assertFalse(warnings)
        self.assertFalse(plans[0]['changed'])
        self.assertEqual(plans[0]['lessons'][0]['annotations'], notes)
        self.assertEqual(plans[0]['lessons'][0]['diagnostics'], ['teacher_vacancy'])
        self.assertEqual(plans[0]['extraction_proposals'][0]['extraction_model_sha256'], 'model-hash')
        self.edit(annotation='Экзамен')
        plans, _ = inspect(self.path)
        self.assertEqual(plans[0]['lessons'][0]['annotations'][0]['kind'], 'exam')

    def test_legacy_snapshot_is_supported(self):
        sidecar = Path(str(self.path) + '.review.json')
        saved = json.loads(sidecar.read_text(encoding='utf-8'))
        saved['schema_version'] = 1
        sidecar.write_text(json.dumps(saved), encoding='utf-8')
        self.edit(review_action='confirm')
        self.assertFalse(inspect(self.path)[0][0]['changed'])

    def test_history_evidence_comes_from_original_snapshot(self):
        row=dict(self.row,review_status='needs_review',suggested_teacher='Иванов И.И.',
                 teacher_history_policy='confirmed_history_v1',teacher_history_sha256='snapshot',
                 teacher_history_confirmation_ids='[42]',classroom_proposal='{"original":"2C"}',
                 subject_proposal='{"original":"Истoрия"}')
        write_schedule_file(self.path,[row])
        self.edit(review_action='confirm',teacher_history_confirmation_ids='[999]',classroom_proposal='tampered')
        plans,warnings=inspect(self.path)
        self.assertFalse(warnings)
        evidence=plans[0]['teacher_proposals'][0]
        self.assertEqual(evidence['teacher_history_confirmation_ids'],'[42]')
        self.assertEqual(evidence['teacher_history_sha256'],'snapshot')
        apply(self.store,plans,'tester','hash')
        with self.store.connect() as db:
            saved=db.execute('SELECT evidence FROM confirmed_corrections').fetchone()[0]
        self.assertIn('snapshot',saved)
        self.assertNotIn('999',saved)
        self.assertIn('2C',saved)
        self.assertNotIn('tampered',saved)
        self.assertIn('Истoрия',saved)

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.path = self.root / 'schedule_from_google_2026-09-10_10-00.csv'
        self.context = dict(date='2026-09-10', lesson_number='1', group='A', sheet_name='1')
        self.row = dict(self.context, raw_cell='Физика Иванов', subject='Физика', teacher='Иванов',
            classroom=None, part=0, subgroup=0, annotations=[], diagnostics=[], review_status='parsed')
        write_schedule_file(self.path, [self.row])
        self.store = KnowledgeStore(self.root / 'db.sqlite3')

    def edit(self, **changes):
        with self.path.open(encoding='utf-8-sig', newline='') as f:
            reader = csv.DictReader(f)
            columns, rows = reader.fieldnames, list(reader)
        rows[0].update(changes)
        columns += [key for key in changes if key not in columns]
        with self.path.open('w', encoding='utf-8-sig', newline='') as f:
            writer = csv.DictWriter(f, fieldnames=columns)
            writer.writeheader()
            writer.writerows(rows)

    def rewrite_rows(self, transform):
        with self.path.open(encoding='utf-8-sig', newline='') as f:
            reader = csv.DictReader(f)
            columns, rows = reader.fieldnames, list(reader)
        with self.path.open('w', encoding='utf-8-sig', newline='') as f:
            writer = csv.DictWriter(f, fieldnames=columns)
            writer.writeheader()
            writer.writerows(transform(rows))

    def test_group_scope_requires_explicit_csv_value(self):
        self.edit(teacher='Иванов И.И.', review_action='confirm', review_scope='group')
        plans, warnings=inspect(self.path)
        self.assertEqual(plans[0]['context'], {'sheet_name':'1','group':'A'})
        apply(self.store,plans,'owner','hash')
        self.assertEqual(self.store.lookup_applicable(self.row['raw_cell'],
            dict(self.context,date='2026-09-20'))['status'],'confirmed')
        self.edit(review_scope='all')
        with self.assertRaisesRegex(ValueError,'review_scope'):
            inspect(self.path)

    def test_explicit_confirm_any_status_and_idempotence(self):
        self.edit(teacher='Иванов И.И.', review_action='confirm')
        plans, warnings = inspect(self.path)
        self.assertTrue(plans[0]['changed'])
        apply(self.store, plans, 'owner', 'hash')
        apply(self.store, plans, 'owner', 'hash')
        self.assertEqual(self.store.stats()['confirmed_corrections'], 1)
        self.assertEqual(self.store.lookup_applicable(self.row['raw_cell'], self.context)['lessons'][0]['teacher'], 'Иванов И.И.')

    def test_unmarked_edit_warns_without_import(self):
        self.edit(teacher='Иванов И.И.', review_comment='corrected')
        plans, warnings = inspect(self.path)
        self.assertFalse(plans)
        self.assertEqual(len(warnings), 1)

    def test_partial_cell_confirmation_rejected(self):
        write_schedule_file(self.path, [dict(self.row, subgroup=1), dict(self.row, subgroup=2)])
        self.edit(review_action='confirm')
        with self.assertRaisesRegex(ValueError, 'все строки'):
            inspect(self.path)

    def test_exact_confirmation_replaced_but_broad_rule_retained(self):
        self.edit(review_action='confirm')
        plans, _ = inspect(self.path)
        apply(self.store, plans, 'owner', 'old')
        self.edit(teacher='Иванов И.И.')
        plans, _ = inspect(self.path)
        apply(self.store, plans, 'owner', 'new')
        self.assertEqual(self.store.lookup_applicable(self.row['raw_cell'], self.context)['status'], 'confirmed')
        old = dict(plans[0]['lessons'][0], teacher='Другой Д.Д.')
        self.store.confirm(self.row['raw_cell'], dict(group='A', sheet_name='1'), [old], 'owner', 'broad')
        before = self.store.stats()['confirmed_corrections']
        with self.assertRaisesRegex(ValueError, 'широким'):
            apply(self.store, plans, 'owner', 'again')
        self.assertEqual(self.store.stats()['confirmed_corrections'], before)

    def test_scalar_annotation_edit_is_imported(self):
        self.edit(annotation='Консультация', review_action='confirm')
        plans, _ = inspect(self.path)
        self.assertEqual(plans[0]['lessons'][0]['annotations'][0]['kind'], 'consultation')

    def test_deleted_row_is_not_silently_confirmed(self):
        self.edit(raw_cell='changed')
        with self.assertRaises(ValueError):
            inspect(self.path)

    def test_batch_failure_rolls_back_earlier_confirmations(self):
        self.edit(review_action='confirm')
        plans, _ = inspect(self.path)
        invalid = dict(plans[0], raw_cell='другая строка', lessons=[dict(plans[0]['lessons'][0], part=-1)])
        with self.assertRaises(ValueError):
            apply(self.store, plans + [invalid], 'owner', 'batch')
        self.assertEqual(self.store.stats()['confirmed_corrections'], 0)

    def test_split_one_row_into_two_parts_and_apply_to_next_parse(self):
        self.rewrite_rows(lambda rows: [dict(rows[0], part='1', review_action='confirm_structure'),
                                      dict(rows[0], part='2', subject='Химия', review_action='confirm_structure')])
        plans, _ = inspect(self.path)
        self.assertTrue(plans[0]['structure_changed'])
        self.assertEqual(len(plans[0]['lessons']), 2)
        apply(self.store, plans, 'owner', 'split')
        output, queue = process_lessons([self.row], SimpleNamespace(store=self.store))
        self.assertEqual([row['part'] for row in output], [1, 2])
        self.assertFalse(queue)

    def test_merge_rows_requires_explicit_structure_confirmation(self):
        write_schedule_file(self.path, [dict(self.row, subgroup=1), dict(self.row, subgroup=2)])
        self.rewrite_rows(lambda rows: [dict(rows[0], subgroup='0', review_action='confirm')])
        with self.assertRaisesRegex(ValueError, 'confirm_structure'):
            inspect(self.path)
        self.edit(review_action='confirm_structure')
        plans, _ = inspect(self.path)
        self.assertEqual(len(plans[0]['lessons']), 1)

    def test_delete_entire_cell_requires_explicit_id_and_produces_empty_decision(self):
        self.rewrite_rows(lambda rows: [])
        with self.assertRaisesRegex(ValueError, 'delete-cell'):
            inspect(self.path)
        key = item_id(self.row['raw_cell'], self.context)
        plans, _ = inspect(self.path, [key])
        self.assertEqual(plans[0]['lessons'], [])
        apply(self.store, plans, 'owner', 'delete')
        output, queue = process_lessons([self.row], SimpleNamespace(store=self.store))
        self.assertEqual(output, [])
        self.assertEqual(queue, [])

    def test_changed_or_missing_identity_and_duplicate_slots_are_rejected(self):
        self.edit(review_cell_id='wrong', review_action='confirm')
        with self.assertRaisesRegex(ValueError, 'review_cell_id'):
            inspect(self.path)
        write_schedule_file(self.path, [self.row])
        self.rewrite_rows(lambda rows: [dict(rows[0], review_action='confirm_structure'),
                                      dict(rows[0], review_action='confirm_structure')])
        with self.assertRaisesRegex(ValueError, 'Дублируются'):
            inspect(self.path)

    def test_full_deletion_flag_cannot_delete_present_or_unknown_cell(self):
        key = item_id(self.row['raw_cell'], self.context)
        with self.assertRaisesRegex(ValueError, 'должна отсутствовать'):
            inspect(self.path, [key])
        with self.assertRaisesRegex(ValueError, 'Неизвестный'):
            inspect(self.path, ['unknown'])

    def test_accepting_prefilled_value_requires_confirm_and_keeps_model_provenance(self):
        write_schedule_file(self.path, [dict(self.row, teacher='Иванов И.И.', teacher_original='Иванов',
            suggested_teacher='Иванов И.И.', teacher_proposal_applied=True,
            teacher_proposal_policy='teacher_prefill_v1', teacher_model_sha256='frozen', parse_source='ml_proposal')])
        plans, _ = inspect(self.path)
        self.assertFalse(plans)
        self.edit(review_action='confirm')
        plans, _ = inspect(self.path)
        self.assertFalse(plans[0]['changed'])
        self.assertEqual(plans[0]['teacher_proposals'][0]['teacher_original'], 'Иванов')
        apply(self.store, plans, 'owner', 'prefill')
        correction = self.store.lookup_applicable(self.row['raw_cell'], self.context)
        evidence = self.store.correction(correction['correction_ids'][0])['evidence']
        self.assertIn('frozen', evidence)
        self.assertEqual(correction['lessons'][0]['teacher'], 'Иванов И.И.')
