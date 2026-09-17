import unittest

from audit_confirmations import summarize


class ConfirmationAuditTests(unittest.TestCase):
    def row(self, ident, date='2026-09-01', teacher='Иванов И.И.', diagnostics=None, revoked=None):
        return dict(id=ident,raw_cell='Физика Иванов',
            context=dict(sheet_name='1',group='А',date=date,lesson_number=str(ident)),
            output=[dict(subject='Физика',teacher=teacher,classroom=None,part=0,subgroup=0,
                         annotations=[],diagnostics=diagnostics or [])],
            confirmed_at='2026-09-01T10:00:00+00:00',revoked_at=revoked)

    def test_diagnostics_do_not_create_business_conflict(self):
        group,=summarize([self.row(1),self.row(2,date='2026-09-08',diagnostics=['unresolved_parenthesis'])])
        self.assertTrue(group['consistent'])
        self.assertEqual(group['technical_variants'],2)
        self.assertEqual(group['candidate'],'repeat_across_dates')
        self.assertEqual(len(group['review_days']),1)

    def test_real_conflict_not_resolved_by_majority(self):
        group,=summarize([self.row(1),self.row(2),self.row(3,teacher='Петров П.П.')])
        self.assertEqual(group['conflicting_fields'],['teacher'])
        self.assertEqual(group['candidate'],'conflict')

    def test_revoked_and_other_group_are_separate(self):
        other=self.row(3)
        other['context']['group']='Б'
        groups=summarize([self.row(1),self.row(2,teacher='Петров П.П.',revoked='now'),other])
        self.assertEqual(len(groups),2)
        self.assertTrue(all(g['consistent'] for g in groups))
        self.assertEqual(sum(g['confirmation_count'] for g in groups),2)
