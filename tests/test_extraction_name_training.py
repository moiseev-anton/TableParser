import copy
import unittest

from extraction_name_training import name_variants, bare_name_variants, negative_name_variants, vacancy_variant
from extraction_ml import bio_labels
from teacher_names import same_name_span


class NameTrainingTests(unittest.TestCase):
    def test_combined_missing_initials_and_room_keeps_teacher_boundaries(self):
        raw = 'Химия Петров П.П. (2206)'
        row = dict(id='combined', raw_cell=raw, spans=[
            dict(field=f, start=raw.index(t), end=raw.index(t)+len(t), text=t)
            for f, t in [('subject', 'Химия'), ('teacher', 'Петров П.П.'), ('classroom', '2206')]])
        original = copy.deepcopy(row)
        variants = bare_name_variants(row)
        self.assertEqual(row, original)
        self.assertEqual(len(variants), 2)
        for variant in variants:
            bio_labels(variant['raw_cell'], variant['spans'])
            self.assertNotIn('2206', variant['raw_cell'])
            self.assertEqual({s['field'] for s in variant['spans']}, {'subject', 'teacher'})
        self.assertEqual([s['text'] for s in variants[1]['spans'] if s['field']=='teacher'], ['петров'])

    def test_corruptions_retain_labels_and_move_room_offsets(self):
        raw='Физика Иванов И.И. (1207)'
        row={'id':'sample','raw_cell':raw,'spans':[
            dict(field=f,start=raw.index(t),end=raw.index(t)+len(t),text=t)
            for f,t in [('subject','Физика'),('teacher','Иванов И.И.'),('classroom','1207')]]}
        before=copy.deepcopy(row)
        variants=name_variants(row)
        self.assertEqual(row,before)
        self.assertEqual(len(variants),4)
        for v in variants:
            bio_labels(v['raw_cell'],v['spans'])
            for s in v['spans']: self.assertEqual(v['raw_cell'][s['start']:s['end']],s['text'])
        self.assertEqual(variants[0]['raw_cell'],'Физика Иванов (1207)')
        self.assertEqual(variants[1]['raw_cell'],'Физика иванов (1207)')

    def test_subject_only_is_not_given_a_fake_teacher(self):
        self.assertEqual(name_variants({'id':'none','raw_cell':'Тестирование ИС','spans':[]}),[])

    def test_capitalized_subject_end_is_a_negative_teacher_example(self):
        raw='История России'
        variants=negative_name_variants(dict(id='negative',raw_cell=raw,spans=[dict(field='subject',start=0,end=len(raw),text=raw)]))
        self.assertEqual(variants[0]['raw_cell'],'История РОССИИ')
        for row in variants:
            _, labels=bio_labels(row['raw_cell'],row['spans'])
            self.assertEqual(set(labels['teacher']),{'O'})

    def test_punctuation_equivalence_requires_same_name_and_location(self):
        raw='Иванов И.И.. / Иванов И.И.'
        span=lambda a,b:dict(start=a,end=b,text=raw[a:b])
        self.assertTrue(same_name_span(raw,span(0,11),span(0,12)))
        self.assertFalse(same_name_span(raw,span(0,11),span(15,len(raw))))
        self.assertFalse(same_name_span(raw,span(0,6),span(0,11)))

    def test_vacancy_augmentation_has_no_teacher_and_preserves_source(self):
        raw='Физика Иванов И.И. (1207)'
        row={'id':'vacancy_source','raw_cell':raw,'spans':[
            dict(field=f,start=raw.index(t),end=raw.index(t)+len(t),text=t)
            for f,t in [('subject','Физика'),('teacher','Иванов И.И.'),('classroom','1207')]]}
        before=copy.deepcopy(row)
        variant,=vacancy_variant(row)
        _, labels=bio_labels(variant['raw_cell'],variant['spans'])
        self.assertEqual(row,before)
        self.assertEqual(vacancy_variant(row),[variant])
        self.assertTrue(variant['raw_cell'].lower().endswith('вакансия'))
        self.assertNotIn('Иванов',variant['raw_cell'])
        self.assertEqual(set(labels['teacher']),{'O'})
        self.assertEqual(set(labels['classroom']),{'O'})
