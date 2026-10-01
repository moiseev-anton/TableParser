import unittest
from subject_candidates import SubjectIndex
from subject_policy import SubjectPolicy


def same(a,b,target,ident='1'):
    return dict(id=ident,left=a,right=b,decision=dict(relation='same',
                preferred_subject=target,canonical_status='confirmed'))


class PolicyTests(unittest.TestCase):
    def test_typo_in_archive_does_not_override_confirmation(self):
        policy=SubjectPolicy(SubjectIndex({'филасофия':{},'философия':{}},{}),
                             [same('филасофия','философия','философия')])
        self.assertEqual(policy.candidates('филасофия')['candidates'][0]['subject'],'философия')
        self.assertEqual(policy.candidates('философия')['status'],'confirmed_name')

    def test_negative_pair_filters_both_directions(self):
        a,b='Правовое обеспечение','Нормативное правовое обеспечение'
        observed=SubjectIndex({a:{},b:{}},{a:b,b:a})
        policy=SubjectPolicy(observed,[dict(left=a,right=b,decision=dict(relation='different'))])
        for query in (a,b): self.assertEqual(policy.candidates(query,exclude_self=True)['candidates'],[])

    def test_conflicts_do_not_choose_last_answer_or_follow_chains(self):
        observed=SubjectIndex({'A':{},'B':{},'C':{}},{})
        for pairs in ([same('A','B','B'),same('A','C','C','2')],
                      [same('A','B','B'),same('B','C','C','2')],
                      [same('A','B','B'),dict(left='A',right='B',decision=dict(relation='different'))]):
            self.assertEqual(SubjectPolicy(observed,pairs).candidates('A')['status'],'confirmation_conflict')

    def test_extraction_errors_do_not_become_subject_aliases(self):
        pair=same('Физика Иванов','Физика','Физика')
        pair['decision']['label_type']='extraction_error'
        policy=SubjectPolicy(SubjectIndex({'Физика Иванов':{}},{}),[pair])
        self.assertEqual(policy.candidates('Физика Иванов')['status'],'observed_exact')
        self.assertFalse(policy.canonical)
