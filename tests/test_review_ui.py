import copy
import http.client
import tempfile
import threading
import unittest
from pathlib import Path

from extraction_ml import FIELDS
from extraction_review import read_json, save_json
from prospective_extraction import digest
from review_ui import ReviewEditor, make_server
from review_ui import default_pack
from unittest.mock import patch


class ReviewUITests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.pack = Path(tmp.name)
        (self.pack / 'review').mkdir()
        self.source = dict(id='sample', raw_cell='Физика Иванов')
        for name in ('audit.json', 'protocol_snapshot.json'):
            save_json(self.pack / name, {})
        save_json(self.pack / 'unlabelled.json', [self.source])
        save_json(self.pack / 'predictions.json', [{'secret': 'do not reveal'}])
        save_json(self.pack / 'manifest.json', dict(schema_version=1, case_ids=['sample'], files_sha256={
            name: digest(self.pack / name) for name in ('audit.json', 'unlabelled.json', 'predictions.json', 'protocol_snapshot.json')}))
        save_json(self.pack / 'review/sample.json', dict(self.source, status='pending',
            decision=dict(spans=[], absent=[], complete=False, reviewer='', evidence='')))
        self.editor = ReviewEditor(self.pack)

    def complete(self):
        item = self.editor.read('sample')
        item.update(status='reviewed')
        item['decision'].update(reviewer='test', spans=[dict(field='subject', start=0, end=6, text='Физика'),
            dict(field='teacher', start=7, end=13, text='Иванов')], absent=[f for f in FIELDS if f not in ('subject', 'teacher')])
        return item

    def test_save_and_conflict_do_not_overwrite_frozen_files(self):
        before = digest(self.pack / 'predictions.json')
        stale = self.complete()
        saved = self.editor.save(stale)
        self.assertTrue(saved['decision']['complete'])
        with self.assertRaises(FileExistsError):
            self.editor.save(stale)
        self.assertEqual(digest(self.pack / 'predictions.json'), before)

    def test_incomplete_can_be_draft_but_not_completed(self):
        item = self.editor.read('sample')
        self.editor.save(item)
        item = self.editor.read('sample')
        item.update(status='reviewed')
        with self.assertRaises(ValueError):
            self.editor.save(item)

    def test_exclusion_requires_reason(self):
        item = self.editor.read('sample')
        item.update(status='excluded')
        item['decision']['reviewer'] = 'test'
        with self.assertRaises(ValueError):
            self.editor.save(item)
        item['decision']['evidence'] = 'Неоднозначно'
        self.assertEqual(self.editor.save(item)['status'], 'excluded')

    def test_easy_launch_reuses_decisions_and_rejects_changed_source(self):
        root = self.pack / 'project'
        directory = root / 'data/extraction_ml/prospective_names_v3_05'
        directory.mkdir(parents=True)
        source = root / 'data/schedule_from_google_2026-09-09_17-27.csv'
        source.write_text('raw_cell\nФизика\n', encoding='utf-8')
        protocol = directory / 'protocol.json'
        save_json(protocol, {})
        pack = directory / 'review_2026-09-09_17-27'
        pack.mkdir()
        save_json(pack / 'manifest.json', {})
        save_json(pack / 'audit.json', dict(source_sha256=digest(source), protocol_sha256=digest(protocol)))
        with patch('review_ui.prepare') as preparation:
            self.assertEqual(default_pack(root), pack)
            preparation.assert_not_called()
        source.write_text('changed')
        with self.assertRaisesRegex(ValueError, 'не перезаписано'):
            default_pack(root)

    def test_easy_launch_prepares_latest_source(self):
        root = self.pack / 'project'
        directory = root / 'data/extraction_ml/prospective_names_v3_05'
        directory.mkdir(parents=True)
        save_json(directory / 'protocol.json', {})
        for day in ('08', '09'):
            (root / f'data/schedule_from_google_2026-09-{day}_17-27.csv').write_text('raw_cell\n')
        with patch('review_ui.prepare') as preparation:
            pack = default_pack(root)
            self.assertEqual(pack.name, 'review_2026-09-09_17-27')
            self.assertEqual(preparation.call_args.args[1].name, 'schedule_from_google_2026-09-09_17-27.csv')

    def test_http_does_not_serve_predictions_and_rejects_unauthorized_write(self):
        server = make_server(self.editor)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            conn = http.client.HTTPConnection('127.0.0.1', server.server_port)
            for path, expected in [('/api/cases', 200), ('/predictions.json', 404), ('/../predictions.json', 404)]:
                conn.request('GET', path)
                response = conn.getresponse()
                self.assertEqual(response.status, expected)
                self.assertNotIn(b'do not reveal', response.read())
            conn.request('POST', '/api/save', body='{}')
            response = conn.getresponse()
            self.assertEqual(response.status, 403)
            response.read()
            conn.request('GET', '/', headers={'Host': 'evil.invalid'})
            response = conn.getresponse()
            self.assertEqual(response.status, 403)
            response.read()
            conn.close()
        finally:
            server.shutdown()
            server.server_close()
            thread.join()
