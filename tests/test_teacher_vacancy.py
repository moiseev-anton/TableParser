import unittest
from types import SimpleNamespace
from parsers import parse_lesson_cell
from review_queue import process_lessons
from csv_extraction_proposals import prefill


class VacancyTests(unittest.TestCase):
    def context(self):
        return SimpleNamespace(store=SimpleNamespace(lookup_applicable=lambda *a:dict(status='none',correction_ids=[])),
            teacher_service=SimpleNamespace(repo=SimpleNamespace(is_exists=lambda v: True)),
            classroom_service=SimpleNamespace(repo=SimpleNamespace(is_exists=lambda v: v=='3209')))

    def rows(self,raw,**kwargs):
        return [dict(r,raw_cell=raw,sheet_name='1',group='А',date='2026-09-22',lesson_number=1)
                for r in parse_lesson_cell(raw,**kwargs)]

    def test_real_mixed_structure_preserved(self):
        raw='Электротехника и электроника Алексенко О.Ю. (3406) / Иностранный язык в профессиональной деятельности Лебеденко А.В. (3208) / Вакансия (3209)'
        rows=self.rows(raw)
        self.assertEqual([(r['part'],r['subgroup']) for r in rows],[(1,0),(2,1),(2,2)])
        self.assertEqual(rows[-1]['subject'],'Иностранный язык в профессиональной деятельности')
        self.assertIsNone(rows[-1]['teacher'])
        self.assertEqual(rows[-1]['classroom'],'3209')
        self.assertIn('teacher_vacancy',rows[-1]['diagnostics'])

    def test_known_subject_and_case_variants_no_missing_teacher_review(self):
        for marker in ('Вакансия','ВАКАНСИЯ','вакансия'):
            rows=self.rows('Математика '+marker+' (3209)',known_subjects=['Математика'])
            result,items=process_lessons(rows,self.context())
            self.assertIsNone(result[0]['teacher'])
            self.assertEqual(result[0]['review_status'],'parsed')
            self.assertFalse(items)

    def test_title_and_ambiguous_standalone_are_not_silently_removed(self):
        title='Тема Вакансия'
        rows=self.rows(title,known_subjects=[title])
        self.assertEqual(rows[0]['subject'],title)
        self.assertNotIn('teacher_vacancy',rows[0]['diagnostics'])
        for raw in ('Вакансия (3209)','Новый предмет Вакансия (3209)'):
            rows=self.rows(raw)
            self.assertNotIn('teacher_vacancy',rows[0]['diagnostics'])

    def test_other_review_reason_and_ml_protection(self):
        rows=self.rows('Математика Вакансия (9999)',known_subjects=['Математика'])
        result,items=process_lessons(rows,self.context())
        self.assertEqual(items[0]['reasons'],['unknown_classroom'])
        def forbidden(_): raise AssertionError('ML must not reinterpret explicit vacancy')
        output=prefill(result,items,self.context(),predict=forbidden,model_sha256='test')
        self.assertIsNone(output[0]['teacher'])
        self.assertEqual(output[0]['review_status'],'needs_review')
