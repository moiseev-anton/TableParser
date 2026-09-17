import copy
import unittest

from extraction_marker_training import repair, variants


class MarkerTrainingTests(unittest.TestCase):
    def test_narrow_hours_preserves_note_and_source(self):
        raw = '(Самостоятельная работа 1ч.)'
        spans = [dict(field=f, start=0, end=len(raw), text=raw) for f in ('part', 'annotation')]
        row = dict(raw_cell=raw, spans=spans)
        before = copy.deepcopy(row)
        updated = repair(row)
        self.assertEqual(updated['spans'][0]['text'], '1ч.')
        self.assertEqual(updated['spans'][1]['text'], raw)
        self.assertEqual(row, before)

    def test_ambiguous_and_uncovered_labels_rejected(self):
        for raw in ('(1ч / 2ч)', '(СР 1ч)'):
            with self.assertRaises(ValueError):
                repair(dict(raw_cell=raw, spans=[dict(field='part', start=0, end=len(raw), text=raw)]))

    def test_variants_preserve_subject_teacher_room_and_have_literal_hours(self):
        raw = 'Физика Иванов (1207)'
        spans = [dict(field=f, start=a, end=b, text=raw[a:b]) for f,a,b in
                 [('subject',0,6), ('teacher',7,13), ('classroom',15,19)]]
        row = dict(id='x', augmentation='original', raw_cell=raw, spans=spans)
        generated = variants(row)
        self.assertEqual(len(generated), 12)
        for item in generated:
            for field in ('subject', 'teacher', 'classroom'):
                self.assertEqual([s['text'] for s in item['spans'] if s['field']==field],
                                 [s['text'] for s in spans if s['field']==field])
            self.assertTrue(all(s['text'] in ('1ч', '1ч.', '2ч') for s in item['spans'] if s['field']=='part'))
        self.assertEqual(variants(dict(row, augmentation='synthetic')), [])
