import unittest
from subject_candidates import SubjectIndex, clean_index
from classroom_proposals import build_index, choose
from dto import ClassroomDTO


class SubjectCandidatesTests(unittest.TestCase):
    def test_notes_removed_but_subject_parentheses_and_provenance_preserved(self):
        names={'Физика (Консультация перед экзаменом)':{'confirmations':[1]},
               'Физика':{'observations':[2]},'Средства ДУ (пилотирования)':{}}
        index,conflicts=clean_index(SubjectIndex(names,{}))
        self.assertEqual(len(index.entries['Физика']['variants']),2)
        self.assertIn('Средства ДУ (пилотирования)',index.entries)
        self.assertEqual(index.entries['Физика']['variants'][0]['evidence'],{'confirmations':[1]})
        self.assertFalse(conflicts)

    def test_cleaning_does_not_choose_between_conflicting_aliases(self):
        names=dict.fromkeys(['Физика','Физика (Консультация)','A','B'],{})
        index,conflicts=clean_index(SubjectIndex(names,{'Физика':'A','Физика (Консультация)':'B'}))
        self.assertNotIn('Физика',index.aliases)
        self.assertEqual(conflicts['Физика'],['A','B'])

    def test_typo_visual_and_valid_latin(self):
        names=['Основы философии','Основные принципы UX/UI','IT-технологии']
        index=SubjectIndex(dict.fromkeys(names,{}),{})
        for query in ('Основы филасофии','Основы филoсофии'):
            self.assertEqual(index.candidates(query)['candidates'][0]['subject'],names[0])
        for name in names:
            self.assertEqual(index.candidates(name)['status'],'exact')
        self.assertEqual(index.candidates('Совершенно новая дисциплина')['status'],'unknown')

    def test_different_module_codes_do_not_fuzzy_merge(self):
        index=SubjectIndex({'МДК.01.02 Разработка систем':{}},{})
        self.assertEqual(index.candidates('МДК.01.03 Разработка систем')['status'],'unknown')

    def test_practice_numbers_are_not_spelling_errors(self):
        index=SubjectIndex({'ПП.11 Производственная практика':{},
                            'ПП.08 Производственная практика':{}},{})
        self.assertEqual(index.candidates('ПП.01. Призводственная практика')['status'],'unknown')
        self.assertEqual(index.candidates('ПП.04 Производственная практика')['status'],'unknown')
        index=SubjectIndex({'ПП.01 Производственная практика':{}},{})
        self.assertEqual(index.candidates('ПП.01. Призводственная практика')['candidates'][0]['subject'],
                         'ПП.01 Производственная практика')

    def test_visual_collision_is_not_automatically_resolved(self):
        index=SubjectIndex({'ОС':{},'OC':{}},{})
        self.assertEqual(len(index.candidates('ОC')['candidates']),2)

    def test_prebuilt_classroom_index(self):
        index=build_index([ClassroomDTO(1,'2С')])
        self.assertEqual(choose('2C',index=index)['status'],'proposal')
