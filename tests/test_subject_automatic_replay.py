import json
import sqlite3
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from subject_feedback_reuse import load
from tools.audits.subject_automatic_replay import run_time


class HistoricalSubjectTests(unittest.TestCase):
    def test_confirmation_and_revocation_follow_recording_time(self):
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'history.sqlite3'
            with sqlite3.connect(path) as db:
                db.execute('CREATE TABLE confirmed_corrections (id INTEGER, context TEXT, output TEXT, evidence TEXT, confirmed_at TEXT)')
                db.execute('CREATE TABLE correction_revocations (correction_id INTEGER, revoked_at TEXT)')
                context=json.dumps(dict(sheet_name='1',group='A',date='2026-09-30',lesson_number='1'))
                feedback=[dict(original='Истoрия',final='История',status='accepted_candidate')]
                db.execute('INSERT INTO confirmed_corrections VALUES(?,?,?,?,?)',
                           (1,context,'[]','CSV review hash; subject_feedback='+json.dumps(feedback),'2026-09-18T10:00:00+00:00'))
                db.execute('INSERT INTO correction_revocations VALUES(?,?)',(1,'2026-09-20T10:00:00+00:00'))
            db.close()
            self.assertFalse(load(path,as_of=datetime(2026,9,18,9,tzinfo=timezone.utc)))
            self.assertEqual(load(path,as_of=datetime(2026,9,19,tzinfo=timezone.utc))[('1','A','Истoрия')][0]['confirmation_id'],1)
            self.assertFalse(load(path,as_of=datetime(2026,9,21,tzinfo=timezone.utc)))
            with self.assertRaises(ValueError): load(path,as_of=datetime(2026,9,19))

    def test_run_directory_is_moscow_time(self):
        time=run_time('2026-09-20_11-13-22-660131')
        self.assertEqual(time.astimezone(timezone.utc).hour,8)
