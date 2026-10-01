import tempfile
import unittest
from pathlib import Path
from file_utils import save_json
from train_extraction_partial import train


class LineageTests(unittest.TestCase):
    def test_inherited_heads_require_explicit_background(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            save_json(root/'summary.json',dict(preserved_heads=['subject','teacher','classroom']))
            with self.assertRaisesRegex(ValueError,'background-manifest'):
                train(root,root/'unused',root/'output')
            self.assertFalse((root/'output').exists())
