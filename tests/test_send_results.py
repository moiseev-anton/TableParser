import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from send_results import pair, local_delivery, inspect_destination, REMOTE_SCRIPT, sha


class DeliveryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.data = self.root / 'source'
        self.data.mkdir()
        self.files = [self.data / 'schedule_from_google_2026-09-10_10-00.csv',
                      self.data / 'groups_from_google_2026-09-10_10-00.txt']
        for p in self.files:
            p.write_text('new results', encoding='utf-8')
        self.target = self.root / 'target'
        self.target.mkdir()
        (self.target / 'old.csv').write_text('old')

    def test_pair_never_mixes_runs_or_falls_back_silently(self):
        self.assertEqual(pair(self.data), self.files)
        (self.data / 'schedule_from_google_2026-09-11_10-00.csv').write_text('new')
        with self.assertRaisesRegex(ValueError, 'того же запуска'):
            pair(self.data)

    def test_explicit_older_pair_and_outside_path(self):
        (self.data / 'schedule_from_google_2026-09-11_10-00.csv').write_text('new')
        self.assertEqual(pair(self.data,self.files[0]),self.files)
        with self.assertRaises(ValueError): pair(self.data,self.root/self.files[0].name)

    def test_web_transport_does_not_prompt_and_reports_failure(self):
        import subprocess
        from send_results import run_remote
        with patch('send_results.subprocess.run') as run:
            run_remote(Path('key'),dict(action='prepare'),interactive=False)
            command=run.call_args.args[0]
            self.assertIn('BatchMode=yes',command)
            self.assertIn('StrictHostKeyChecking=yes',command)
            self.assertEqual(run.call_args.kwargs['timeout'],180)
        with patch('send_results.subprocess.run',side_effect=subprocess.CalledProcessError(255,'ssh',stderr='Permission denied')):
            with self.assertRaisesRegex(ValueError,'Permission denied'):
                run_remote(Path('key'),{},interactive=False)

    def test_local_replaces_all_contents_after_staging(self):
        (self.target / 'old_dir').mkdir()
        (self.target / 'old_dir/file').write_text('old')
        local_delivery(self.files, self.target, self.target)
        self.assertEqual({p.name for p in self.target.iterdir()}, {p.name for p in self.files})
        self.assertEqual(sha(self.target / self.files[0].name), sha(self.files[0]))

    def test_wrong_destination_is_rejected(self):
        with self.assertRaises(ValueError):
            inspect_destination(self.target, self.root / 'different')
        self.assertTrue((self.target / 'old.csv').exists())

    def test_copy_failure_keeps_old_contents(self):
        with patch('send_results.shutil.copyfile', side_effect=OSError('disk full')):
            with self.assertRaises(OSError):
                local_delivery(self.files, self.target, self.target)
        self.assertEqual([p.name for p in self.target.iterdir()], ['old.csv'])

    def remote(self, payload):
        script = REMOTE_SCRIPT.replace("'/home/eazy/worker_data'", repr(str(self.target.resolve())))
        with patch('sys.stdin', io.StringIO(json.dumps(payload))), patch('sys.stdout', io.StringIO()):
            exec(compile(script, '<remote-test>', 'exec'), {})

    def test_remote_checksum_failure_keeps_old_then_valid_commit_replaces(self):
        stage = '.delivery-' + 'a'*32
        self.remote(dict(action='prepare', stage=stage))
        expected = {}
        for p in self.files:
            (self.target / stage / p.name).write_bytes(p.read_bytes())
            expected[p.name] = sha(p)
        with self.assertRaisesRegex(ValueError, 'checksum'):
            self.remote(dict(action='commit', stage=stage, files={p.name: 'wrong' for p in self.files}))
        self.assertTrue((self.target / 'old.csv').exists())
        self.remote(dict(action='commit', stage=stage, files=expected))
        self.assertEqual({p.name for p in self.target.iterdir()}, set(expected))

    def test_remote_stage_escape_rejected(self):
        with self.assertRaises(ValueError):
            self.remote(dict(action='prepare', stage='../outside'))
