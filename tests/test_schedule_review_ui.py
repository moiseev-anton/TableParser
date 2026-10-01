import copy
import csv
import http.client
import json
import re
import tempfile
import threading
import unittest
from pathlib import Path

from csv_review import inspect
from file_utils import digest
from knowledge_store import KnowledgeStore
from schedule_csv import write_schedule_file
from schedule_review_ui import ScheduleEditor, ScheduleWorkspace, make_server, latest_csv, EDITABLE


class ScheduleUITests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.path=self.root/'schedule_from_google_2026-09-22_17-01.csv'
        self.db=self.root/'test.sqlite3'
        self.row=dict(date='2026-09-22',lesson_number='1',sheet_name='1 курс',group='А',
            raw_cell='Физика Иванов (100)',subject='Физика',teacher='Иванов',classroom='100',
            part=0,subgroup=0,annotations=[],diagnostics=[],review_status='needs_review',
            review_reason='Нужно проверить преподавателя',teacher_known=False,classroom_known=True)
        write_schedule_file(self.path,[self.row,dict(self.row,lesson_number='2',review_status='confirmed'),
                                       dict(self.row,lesson_number='3',review_status='parsed')])
        self.editor=ScheduleEditor(self.path,self.db,catalogs={'teachers':['Иванов И.И.'],'classrooms':['100']})

    def request(self,index=0):
        state=self.editor.state()
        cell=state['cases'][index]
        return dict(revision=state['revision'],id=cell['id'],marked=True,comment='Проверено',scope='occurrence',
                    lessons=[{f:r[f] for f in EDITABLE} for r in cell['lessons']])

    def test_tabs_save_and_apply_preserve_other_rows_and_snapshot(self):
        state=self.editor.state()
        self.assertEqual([r['status'] for r in state['cases']],['needs_review','confirmed'])
        self.assertEqual(state['excluded'],1)
        before=digest(Path(str(self.path)+'.review.json'))
        request=self.request()
        request['lessons'][0]['teacher']='Иванов И.И.'
        result=self.editor.save(request)
        self.assertEqual(result['cases'][0]['lessons'][0]['teacher'],'Иванов И.И.')
        self.assertEqual(result['cases'][1]['lessons'][0]['teacher'],'Иванов')
        self.assertEqual(before,digest(Path(str(self.path)+'.review.json')))
        self.assertFalse(self.db.exists())
        self.editor.confirm(dict(revision=result['revision'],reviewer='tester'))
        self.assertEqual(KnowledgeStore(self.db).stats()['confirmed_corrections'],1)
        self.editor.confirm(dict(revision=result['revision'],reviewer='tester'))
        self.assertEqual(KnowledgeStore(self.db).stats()['confirmed_corrections'],1)
        with self.path.open(encoding='utf-8-sig',newline='') as stream:
            rows=list(csv.DictReader(stream))
        self.assertEqual(rows[0]['teacher_known'],'True')
        self.assertEqual(rows[2]['review_status'],'parsed')

    def test_nested_split_and_merge_set_structure_action(self):
        request=self.request()
        original=request['lessons'][0]
        request['lessons']=[dict(original,part='1',subgroup='1'),dict(original,part='1',subgroup='2',teacher='Петров П.П.'),
                            dict(original,part='2',subgroup='0',subject='Химия')]
        state=self.editor.save(request)
        plans,_=inspect(self.path)
        self.assertTrue(plans[0]['structure_changed'])
        self.assertEqual([(r['part'],r['subgroup']) for r in plans[0]['lessons']],[(1,1),(1,2),(2,0)])
        request=self.request()
        request['lessons']=[dict(original)]
        self.editor.save(request)
        self.assertEqual(len(inspect(self.path)[0][0]['lessons']),1)

    def test_invalid_duplicates_and_unconfirmed_structure_do_not_write(self):
        request=self.request()
        before=self.path.read_bytes()
        request['lessons']*=2
        with self.assertRaisesRegex(ValueError,'Дублируются'):
            self.editor.save(request)
        self.assertEqual(self.path.read_bytes(),before)
        request['lessons'][1]=dict(request['lessons'][1],part='2')
        request['marked']=False
        with self.assertRaisesRegex(ValueError,'Проверено'):
            self.editor.save(request)
        self.assertEqual(self.path.read_bytes(),before)

    def test_confirmed_can_be_edited_and_blank_entity_has_blank_known_flag(self):
        request=self.request(1)
        request['lessons'][0]['teacher']=''
        state=self.editor.save(request)
        self.assertEqual(state['cases'][1]['lessons'][0]['teacher'],'')
        with self.path.open(encoding='utf-8-sig',newline='') as stream:
            self.assertEqual(list(csv.DictReader(stream))[1]['teacher_known'],'')

    def test_context_edits_roundtrip_but_do_not_train_old_context(self):
        request=self.request()
        request['lessons'][0].update(date='2026-09-25',lesson_number='4',group='Б')
        state=self.editor.save(request)
        lesson=state['cases'][0]['lessons'][0]
        self.assertEqual((lesson['date'],lesson['lesson_number'],lesson['group']),('2026-09-25','4','Б'))
        self.assertEqual(state['cases'][0]['id'],request['id'])
        reopened=ScheduleEditor(self.path,self.db).state()
        self.assertEqual(reopened['cases'][0]['lessons'][0],lesson)
        plans,warnings=inspect(self.path)
        self.assertFalse(plans)
        self.assertIn('контексте',warnings[0]['message'])
        result=self.editor.confirm(dict(revision=state['revision'],reviewer='tester'))
        self.assertEqual(result['confirmed'],0)
        self.assertFalse(self.db.exists())

    def test_bad_dates_and_empty_groups_do_not_save(self):
        for field,value in [('date','2026-02-30'),('group',' '),('lesson_number','0')]:
            request=self.request()
            request['lessons'][0][field]=value
            before=self.path.read_bytes()
            with self.assertRaises(ValueError):self.editor.save(request)
            self.assertEqual(self.path.read_bytes(),before)

    def test_stale_csv_and_snapshot_are_not_overwritten(self):
        request=self.request()
        self.path.write_bytes(self.path.read_bytes()+b'\r\n')
        with self.assertRaises(FileExistsError): self.editor.save(request)
        request=self.request()
        snapshot=Path(str(self.path)+'.review.json')
        snapshot.write_text(snapshot.read_text(encoding='utf-8')+' ',encoding='utf-8')
        with self.assertRaises(FileExistsError): self.editor.save(request)

    def test_no_editing_context_or_removing_entire_cell(self):
        request=self.request()
        request['lessons'][0]['raw_cell']='wrong'
        with self.assertRaises(ValueError): self.editor.save(request)
        request['lessons']=[]
        with self.assertRaisesRegex(ValueError,'хотя бы одно'): self.editor.save(request)

    def test_latest_selects_timestamp_not_mtime(self):
        older=self.root/'schedule_from_google_2026-09-21_17-01.csv'
        older.write_text('old')
        self.assertEqual(latest_csv(self.root),self.path)

    def test_select_file_and_bind_saves_to_its_name(self):
        other=self.root/'schedule_from_google_2026-09-21_17-01.csv'
        write_schedule_file(other,[dict(self.row,subject='Химия')])
        workspace=ScheduleWorkspace(self.editor)
        selected=workspace.state(other.name)
        self.assertEqual(selected['cases'][0]['lessons'][0]['subject'],'Химия')
        original=self.path.read_bytes()
        request=self.request()
        request.update(filename=other.name,revision=selected['revision'])
        request['lessons'][0]['subject']='Литература'
        workspace.mutate('save',request)
        self.assertEqual(self.path.read_bytes(),original)
        self.assertEqual(workspace.state(other.name)['cases'][0]['lessons'][0]['subject'],'Литература')
        with self.assertRaises(ValueError):workspace.state('../'+other.name)

    def test_send_selected_snapshot_reports_partial_failure_and_blocks_double_send(self):
        from time import monotonic,sleep
        groups=self.path.with_name(self.path.name.replace('schedule_','groups_')).with_suffix('.txt')
        groups.write_text('А',encoding='utf-8')
        started,release=threading.Event(),threading.Event()
        captured=[]
        def sender(files,**kwargs):
            captured.extend((p.name,p.read_bytes()) for p in files)
            kwargs['progress']('prepare','done')
            kwargs['progress']('local','done')
            kwargs['progress']('remote','running')
            started.set()
            release.wait(3)
            raise ValueError('test network failure')
        workspace=ScheduleWorkspace(self.editor,sender)
        request=dict(filename=self.path.name,revision=digest(self.path))
        original=self.path.read_bytes()
        workspace.send(request)
        self.assertTrue(started.wait(2))
        try:
            with self.assertRaisesRegex(ValueError,'уже'):workspace.send(request)
            with self.assertRaisesRegex(ValueError,'Дождитесь'):workspace.mutate('save',self.request())
            self.path.write_bytes(original+b'\n')
        finally:release.set()
        deadline=monotonic()+3
        while workspace.delivery()['status']=='running' and monotonic()<deadline:sleep(.01)
        job=workspace.delivery()
        self.assertEqual(job['status'],'failed')
        self.assertEqual(job['steps'],dict(prepare='done',local='done',remote='failed'))
        self.assertEqual(captured,[(self.path.name,original),(groups.name,groups.read_bytes())])

    def test_send_missing_groups_or_stale_csv_does_not_start(self):
        from unittest.mock import Mock
        sender=Mock()
        workspace=ScheduleWorkspace(self.editor,sender)
        with self.assertRaises(ValueError):workspace.send(dict(filename=self.path.name,revision=digest(self.path)))
        with self.assertRaises(FileExistsError):workspace.send(dict(filename=self.path.name,revision='stale'))
        sender.assert_not_called()

    def test_http_token_and_host_checks_and_save(self):
        server=make_server(self.editor)
        thread=threading.Thread(target=server.serve_forever,daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        connection=http.client.HTTPConnection('127.0.0.1',server.server_port)
        self.addCleanup(connection.close)
        connection.request('GET','/')
        response=connection.getresponse()
        html=response.read().decode()
        token=re.search("const TOKEN='([^']+)'",html).group(1)
        connection.request('POST','/api/save',json.dumps(self.request()))
        response=connection.getresponse();response.read()
        self.assertEqual(response.status,403)
        connection.request('GET','/api/state',headers={'Host':'evil.test'})
        response=connection.getresponse();response.read()
        self.assertEqual(response.status,403)
        connection.request('POST','/api/save',json.dumps(self.request()),headers={'X-Review-Token':token})
        response=connection.getresponse();payload=json.loads(response.read())
        self.assertEqual(response.status,200)
        self.assertTrue(payload['cases'][0]['marked'])
