import unittest
from datetime import datetime, timezone

from tools.audits.confirmed_review_repeats import earlier_support


class RepeatAuditTests(unittest.TestCase):
    def test_only_confirmations_available_at_run_time_count(self):
        cutoff=datetime(2026,9,20,12,tzinfo=timezone.utc)
        context=dict(sheet_name='1',group='A',date='2026-09-21',lesson_number='1')
        item=dict(raw_cell='raw',context=context)
        base=dict(raw_cell='raw',context=dict(context,date='2026-09-10'),
                  confirmed_at='2026-09-19T12:00:00+00:00',revoked_at=None)
        records=[dict(base,id=1),dict(base,id=2,confirmed_at='2026-09-21T12:00:00+00:00'),
                 dict(base,id=3,revoked_at='2026-09-20T11:00:00+00:00'),
                 dict(base,id=4,revoked_at='2026-09-21T11:00:00+00:00'),
                 dict(base,id=5,context=dict(context,group='B')),
                 dict(base,id=6,raw_cell='different')]
        self.assertEqual([r['id'] for r in earlier_support(records,item,cutoff)],[1,4])
