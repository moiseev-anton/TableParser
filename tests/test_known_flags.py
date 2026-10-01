import csv
import io
import unittest
from contextlib import redirect_stdout
from types import SimpleNamespace
from services import TeacherService, ClassroomService
from schedule_csv import write_schedule


class KnownFlagTests(unittest.TestCase):
    def test_three_states_for_both_entities_and_csv(self):
        repo=SimpleNamespace(is_exists=lambda value: value=='known')
        for service,field,flag in ((TeacherService(repo),'teacher','teacher_known'),
                                   (ClassroomService(repo),'classroom','classroom_known')):
            original=[{field:value} for value in (None,'','   ','known','unknown')]
            with redirect_stdout(io.StringIO()):
                result=service.enrich(original)
            self.assertEqual([r[flag] for r in result],[None,None,None,True,False])
            self.assertNotIn(flag,original[0])
            stream=io.StringIO(newline=''); write_schedule(stream,result)
            exported=list(csv.DictReader(io.StringIO(stream.getvalue())))
            self.assertEqual([r[flag] for r in exported],['','','','True','False'])
