import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from file_utils import read_json, save_json, digest


class FileHelpersTests(unittest.TestCase):
    def test_legacy_format_and_hash_are_preserved(self):
        from extraction_review import read_json as old_read, save_json as old_save
        from prospective_extraction import digest as old_digest
        with tempfile.TemporaryDirectory() as folder:
            new,old=Path(folder)/'new.json',Path(folder)/'old.json'
            data={'teacher':'Телятник М.В.','annotations':[], 'missing':None}
            save_json(new,data)
            old_save(old,data)
            self.assertEqual(new.read_bytes(),old.read_bytes())
            self.assertEqual(digest(new),old_digest(old))
            new.write_bytes(b'\xef\xbb\xbf'+new.read_bytes())
            self.assertEqual(read_json(new),old_read(new))

    def test_csv_review_import_does_not_load_research_modules(self):
        code="import csv_review, sys; assert not ({'extraction_review','prospective_extraction','structural_review','extraction_ml'} & set(sys.modules))"
        subprocess.run([sys.executable,'-c',code],check=True,cwd=Path(__file__).resolve().parents[1])
