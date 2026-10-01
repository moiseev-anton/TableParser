import unittest
from subject_candidates import SubjectIndex
from tools.audits.subject_generalization import audit


class GeneralizationAuditTests(unittest.TestCase):
    def test_reviewed_names_and_visual_equivalents_are_excluded(self):
        index=SubjectIndex(dict.fromkeys(['ОС','OC','ОC','Операционные системы','Физика'],{}),{})
        pairs=[dict(left='ОС',right='Операционные системы',decision=dict(
            relation='same',preferred_subject='Операционные системы',canonical_status='confirmed'),id='1')]
        rows,summary=audit(index,pairs)
        self.assertEqual([r['query'] for r in rows],['Физика'])
        self.assertEqual(summary['excluded_names'],4)
        self.assertIsNone(summary['accuracy'])
