"""Reviewer checks independent of the worker's test suite."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import evidence


class ReviewerTests(unittest.TestCase):
    def test_lexical_parent_link_refused_without_link_privileges(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            (root / 'src').mkdir()
            (root / 'src/a.py').write_text('pass', encoding='utf-8')
            with patch.object(evidence, '_is_link', side_effect=lambda p: os.path.normcase(p) == os.path.normcase(str(root / 'src'))):
                with self.assertRaises(evidence.EvidenceError):
                    evidence.build_manifest(root, ['src/a.py'])

    def test_mixed_case_sort_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name in ('Z.py', 'a.py'):
                (root / name).write_text('pass', encoding='utf-8')
            manifest = evidence.build_manifest(root, ['a.py', 'Z.py', './Z.py'])
            self.assertTrue(evidence.verify_manifest(root, manifest)['ok'])
            self.assertEqual(len(manifest['files']), 2)

    def test_late_binary_beyond_scan_budget(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'a.py').write_bytes(b'a' * 900000 + b'\x01')
            with self.assertRaises(evidence.EvidenceError):
                evidence.build_manifest(root, ['a.py'])
