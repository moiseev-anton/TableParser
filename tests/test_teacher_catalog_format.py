import unittest
from types import SimpleNamespace
from teacher_catalog_format import canonicalize


def repo(*names):
    return SimpleNamespace(items=[SimpleNamespace(id=i,short_name=n) for i,n in enumerate(names)])


class CatalogFormatTests(unittest.TestCase):
    def test_unique_full_name_not_new_identity(self):
        row=dict(teacher='Воробьева Д.А.',subject='Предмет',classroom='100')
        result=canonicalize([row],repo('Воробьёва Д.А.'))[0]
        self.assertEqual(result['teacher'],'Воробьёва Д.А.')
        self.assertEqual(result['teacher_original'],'Воробьева Д.А.')
        self.assertEqual(row['teacher'],'Воробьева Д.А.')
        self.assertEqual(result['classroom'],'100')

    def test_incomplete_wrong_initials_and_ambiguity_not_changed(self):
        for name in ('Воробьева','Воробьева Д.В.','Воробиева Д.А.'):
            rows=[dict(teacher=name)]
            self.assertEqual(canonicalize(rows,repo('Воробьёва Д.А.')),rows)
        rows=[dict(teacher='Воробьева Д. А.')]
        self.assertEqual(canonicalize(rows,repo('Воробьёва Д.А.','Воробьева Д.А.')),rows)
        self.assertEqual(canonicalize(rows,repo('Воробьёва Д.А.','Воробьёва Д.А.')),rows)

    def test_exact_priority_idempotence_and_no_catalog(self):
        rows=[dict(teacher='Воробьева Д.А.')]
        catalog=repo('Воробьева Д.А.','Воробьёва Д.А.')
        self.assertEqual(canonicalize(rows,catalog),rows)
        self.assertEqual(canonicalize(rows,None),rows)
        result=canonicalize(rows,repo('Воробьёва Д.А.'))
        self.assertEqual(canonicalize(result,repo('Воробьёва Д.А.')),result)
