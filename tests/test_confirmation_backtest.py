import unittest
from datetime import datetime,timezone
from backtest_confirmation_reuse import propose,truth


class TemporalTests(unittest.TestCase):
    def row(self, ident, ready, revoked=None, teacher='Иванов'):
        return dict(id=ident,raw_cell='Физика Иванов',confirmed_at=ready,revoked_at=revoked,
            context=dict(sheet_name='1',group='А',date='2026-09-01',lesson_number=str(ident)),
            output=[dict(subject='Физика',teacher=teacher,classroom=None,part=0,subgroup=0)])

    def test_future_and_revocation_timing(self):
        r=self.row(1,'2026-09-02T10:00:00+00:00','2026-09-04T10:00:00+00:00')
        ctx=dict(r['context'],date='2026-09-08')
        for time,status in [('2026-09-02T10:00:00+00:00','no_history'),
                            ('2026-09-03T10:00:00+00:00','proposal'),
                            ('2026-09-04T10:00:00+00:00','no_history')]:
            self.assertEqual(propose([r],r['raw_cell'],ctx,datetime.fromisoformat(time),1)['status'],status)

    def test_same_batch_not_independent_and_conflict(self):
        a=self.row(1,'2026-09-02T10:00:00+00:00')
        b=self.row(2,a['confirmed_at'])
        b['context']['date']='2026-09-03'
        ctx=dict(a['context'],date='2026-09-08'); now=datetime(2026,9,9,tzinfo=timezone.utc)
        self.assertEqual(propose([a,b],a['raw_cell'],ctx,now,2)['status'],'insufficient_repetition')
        b['output'][0]['teacher']='Петров'
        self.assertEqual(propose([a,b],a['raw_cell'],ctx,now,1)['status'],'conflict')
        self.assertEqual(propose([a],a['raw_cell'],a['context'],now,1)['status'],'already_scoped')

    def test_later_truth_does_not_enter_prediction_and_revoked_truth_is_excluded(self):
        a=self.row(1,'2026-09-05T10:00:00+00:00')
        at=datetime(2026,9,4,tzinfo=timezone.utc)
        now=datetime(2026,9,9,tzinfo=timezone.utc)
        self.assertEqual(propose([a],a['raw_cell'],a['context'],at,1)['status'],'no_history')
        self.assertIsNotNone(truth([a],a['raw_cell'],a['context'],at,now))
        a['revoked_at']='2026-09-06T10:00:00+00:00'
        self.assertIsNone(truth([a],a['raw_cell'],a['context'],at,now))
