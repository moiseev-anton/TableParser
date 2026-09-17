import copy
import unittest

from extraction_ml import FIELDS, bio_labels, tokens
from extraction_v2 import (STATES, augment, is_close, joint_decode, marker_variants,
                           remove_fields, transition, complete_marked_annotations)


class ExtractionV2Tests(unittest.TestCase):
    def row(self):
        raw = 'Физика (Экзамен) Иванов И.И. (100)'
        spans = []
        for field, text in [('subject','Физика'),('annotation','(Экзамен)'),('teacher','Иванов И.И.'),('classroom','100')]:
            start = raw.index(text)
            spans.append(dict(field=field, start=start, end=start+len(text), text=text))
        return dict(id='example',raw_cell=raw,spans=spans)

    def test_removing_teacher_and_room_preserves_remaining_labels(self):
        row = self.row()
        new = remove_fields(row, {'teacher','classroom'})
        bio_labels(new['raw_cell'],new['spans'])
        self.assertNotIn('Иванов',new['raw_cell'])
        self.assertNotIn('()',new['raw_cell'])
        self.assertEqual({s['field'] for s in new['spans']},{'subject','annotation'})
        self.assertIn('Иванов',row['raw_cell'])

    def test_all_augmentations_preserve_offsets_and_do_not_mutate_source(self):
        row = self.row()
        before = copy.deepcopy(row)
        variants = augment(row)
        self.assertEqual(row,before)
        self.assertEqual(variants,augment(row))
        for variant in variants:
            bio_labels(variant['raw_cell'],variant['spans'])
            for span in variant['spans']:
                self.assertEqual(variant['raw_cell'][span['start']:span['end']],span['text'])
        lower = next(r for r in variants if r['augmentation']=='lowercase_teacher')
        self.assertIn('иванов',lower['raw_cell'])
        note = next(r for r in variants if r['augmentation']=='annotation_at_end')
        self.assertTrue(note['raw_cell'].endswith('(Экзамен)'))

    def test_subject_only_variant_is_a_negative_teacher_example(self):
        row = next(r for r in augment(self.row()) if r['augmentation']=='subject_only')
        self.assertEqual(row['raw_cell'],'Физика')
        _, labels = bio_labels(row['raw_cell'],row['spans'])
        self.assertEqual(set(labels['teacher']),{'O'})

    def test_markers_preserve_nested_annotation_and_part(self):
        rows = marker_variants(self.row())
        for row in rows:
            bio_labels(row['raw_cell'],row['spans'])
        nested = next(r for r in rows if r['augmentation']=='marker_self_study_hour')
        note = next(s for s in nested['spans'] if s['field']=='annotation')
        part = next(s for s in nested['spans'] if s['field']=='part')
        self.assertEqual((note['start'],note['end']),(part['start'],part['end']))

    def test_states_allow_only_annotation_part_overlap(self):
        for state in STATES:
            active = {f for f, tag in zip(FIELDS,state) if tag!='O'}
            self.assertTrue(len(active)<=1 or active=={'annotation','part'})

    def test_invalid_bio_and_second_teacher_start_are_rejected(self):
        empty = ('O',)*len(FIELDS)
        teacher_i = tuple('I' if f=='teacher' else 'O' for f in FIELDS)
        teacher_b = tuple('B' if f=='teacher' else 'O' for f in FIELDS)
        self.assertIsNone(transition(empty,teacher_i,0))
        mask = transition(empty,teacher_b,0)
        self.assertIsNone(transition(empty,teacher_b,mask))
        self.assertEqual(transition(teacher_b,teacher_i,mask),mask)

    def test_joint_path_resolves_conflicting_token_labels(self):
        raw = 'Физика Иванов 100'
        parts = tokens(raw)
        probs = {f:[{'O':.98,'B':.01,'I':.01} for _ in parts] for f in FIELDS}
        probs['subject'][0]={'O':.01,'B':.98,'I':.01}
        probs['teacher'][1]={'O':.01,'B':.98,'I':.01}
        probs['teacher'][2]={'O':.2,'B':.7,'I':.1}
        probs['classroom'][2]={'O':.01,'B':.98,'I':.01}
        spans=joint_decode(raw,parts,probs)
        self.assertEqual([(s['field'],s['text']) for s in spans],[('subject','Физика'),('teacher','Иванов'),('classroom','100')])

    def test_holdout_filter_applies_to_transformed_text(self):
        transformed = next(r for r in augment(self.row()) if r['augmentation']=='subject_only')
        self.assertTrue(is_close(transformed['raw_cell'],['Физика']))

    def test_punctuation_and_words_cannot_be_parts_even_with_high_scores(self):
        for raw in ('(', ')', '(Самостоятельная работа)', '(1207)'):
            with self.subTest(raw=raw):
                parts = tokens(raw)
                probs = {f: [{'O': .98, 'B': .01, 'I': .01} for _ in parts] for f in FIELDS}
                probs['part'] = [{'O': .001, 'B': .999 if i == 0 else .001,
                                  'I': .999 if i else .001} for i in range(len(parts))]
                self.assertFalse(any(s['field'] == 'part' for s in joint_decode(raw, parts, probs)))

    def test_real_markers_survive_including_missing_brackets_and_spaces(self):
        for raw, field in [('(1ч)', 'part'), ('(СР 1ч)', 'part'), ('(1 ч.)', 'part'),
                           ('1ч)', 'part'), ('(1ч', 'part'), ('(2п)', 'subgroup'), ('1 п)', 'subgroup')]:
            with self.subTest(raw=raw):
                parts = tokens(raw)
                probs = {f: [{'O': .98, 'B': .01, 'I': .01} for _ in parts] for f in FIELDS}
                probs[field] = [{'O': .001, 'B': .999 if i == 0 else .001,
                                 'I': .999 if i else .001} for i in range(len(parts))]
                spans = joint_decode(raw, parts, probs)
                self.assertEqual([s['text'] for s in spans if s['field'] == field], [raw])

    def test_note_completion_uses_selected_region_and_preserves_other_fields(self):
        for raw in ('(СР 1ч)', '(Консультация 1ч.)', '(СР 1ч', 'СР 1ч)'):
            with self.subTest(raw=raw):
                span = dict(field='part', start=0, end=len(raw), text=raw)
                result = complete_marked_annotations(raw, [span])
                self.assertEqual([s['text'] for s in result if s['field'] == 'annotation'], [raw])
                self.assertIn(span, result)
        raw = '(Самостоятельная работа)'
        self.assertEqual(complete_marked_annotations(raw, []), [])
        subject = dict(field='subject', start=0, end=len(raw), text=raw)
        self.assertEqual(complete_marked_annotations(raw, [subject]), [subject])
        raw = '(пилотирования)'
        span = dict(field='annotation', start=0, end=1, text='(')
        self.assertEqual(complete_marked_annotations(raw, [span]), [span])

    def test_annotation_cannot_end_on_a_single_bracket(self):
        raw = '('
        probs = {f: [{'O': .98, 'B': .01, 'I': .01}] for f in FIELDS}
        probs['annotation'] = [{'O': .001, 'B': .999, 'I': .001}]
        self.assertEqual(joint_decode(raw, tokens(raw), probs), [])


if __name__ == '__main__':
    unittest.main()
