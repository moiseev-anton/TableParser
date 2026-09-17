import importlib
from pathlib import Path
import subprocess
import sys
import unittest


class AuditEntrypointsTests(unittest.TestCase):
    def test_old_and_module_commands_keep_the_same_options(self):
        root=Path(__file__).resolve().parents[1]
        for name in ('audit_confirmations','backtest_confirmation_reuse','review_workload'):
            with self.subTest(command=name):
                old=importlib.import_module(name)
                new=importlib.import_module('tools.audits.'+name)
                self.assertIs(old.main,new.main)
                for args in ([name+'.py','--help'],['-m','tools.audits.'+name,'--help']):
                    result=subprocess.run([sys.executable,*args],cwd=root,capture_output=True,
                                          text=True,encoding='utf-8',check=True)
                    self.assertIn('--reviews',result.stdout)
                    self.assertIn('--output',result.stdout)
