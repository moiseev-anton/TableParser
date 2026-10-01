import unittest
from subject_candidates import SubjectIndex
from subject_policy import SubjectPolicy
from subject_suggestions import SubjectSuggestions


class SuggestionTests(unittest.TestCase):
    def engine(self,names,aliases):
        return SubjectSuggestions(SubjectPolicy(SubjectIndex(dict.fromkeys(names,{}),aliases),[]))

    def test_archive_errors_cannot_be_targets(self):
        engine=self.engine(['История','Истoрия'],{'Истoрия':'История'})
        self.assertEqual(engine.suggest('История')['status'],'known_target')
        self.assertEqual(engine.suggest('Иcтория')['candidates'][0]['subject'],'История')
        self.assertNotIn('Истoрия',engine.targets)

    def test_added_word_and_different_code_are_not_dropped(self):
        target='МДК.09.01 Проектирование веб-приложений'
        engine=self.engine([target],{'старое название':target})
        for query in (target+' БД',target.replace('09.01','09.02')):
            self.assertEqual(engine.suggest(query)['candidates'],[])
        self.assertTrue(engine.suggest(target.replace('приложений','прилождений'))['candidates'])

    def test_legitimate_latin_and_unverified_new_names_preserved(self):
        engine=self.engine(['Основы UX/UI','Основы UX/U'],{})
        self.assertEqual(engine.suggest('Основы UX/UI')['status'],'unknown')
        self.assertFalse(engine.suggest('Основы UX/UI')['automatic_application'])

    def test_alias_cycles_do_not_produce_targets(self):
        engine=self.engine(['A','B'],{'A':'B','B':'A'})
        self.assertFalse(engine.targets)
