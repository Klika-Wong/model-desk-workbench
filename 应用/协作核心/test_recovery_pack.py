import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from evidence import EvidenceError
import recovery_pack


class RecoveryPackTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.folder = self.root / '工作台项目记录' / '交接包'
        self.folder.mkdir(parents=True)
        (self.root / 'app.py').write_bytes(b'VALUE=1\r\n')
        self.target = self.folder / 'fixture.zip'

    def tearDown(self):
        self.temp.cleanup()

    def create(self, paths=None, **kwargs):
        return recovery_pack.create_pack(self.root, paths or ['app.py'], self.target, git_head='a' * 40, **kwargs)

    def test_exact_bytes_metadata_and_readonly_verification(self):
        result = self.create(snapshots={'calls.json': {'calls': [{'value': None, 'quality': 'unknown'}]}})
        self.assertTrue(result['ok'])
        self.assertEqual(result['sha256'], hashlib.sha256(self.target.read_bytes()).hexdigest())
        before = self.target.read_bytes()
        with zipfile.ZipFile(self.target) as archive:
            self.assertEqual(archive.read('files/app.py'), b'VALUE=1\r\n')
            self.assertIsNone(json.loads(archive.read('snapshots/calls.json'))['calls'][0]['value'])
        recovery_pack.verify_pack(self.target)
        self.assertEqual(self.target.read_bytes(), before)
        self.assertFalse((self.folder / 'files').exists())

    def test_existing_pack_is_never_overwritten(self):
        self.create()
        before = self.target.read_bytes()
        with self.assertRaises(FileExistsError):
            self.create()
        self.assertEqual(self.target.read_bytes(), before)

    def test_denied_paths_and_unknown_snapshots_leave_no_pack(self):
        for name in ['../outside.md', '.model-desk/task.json', '.env', 'auth.json']:
            with self.subTest(name=name), self.assertRaises(EvidenceError):
                self.create([name])
        with self.assertRaises(ValueError):
            self.create(snapshots={'transcript.json': 'not allowed'})
        self.assertFalse(self.target.exists())

    def test_source_changes_after_manifest_refused(self):
        original = recovery_pack.build_manifest
        def changed(*args, **kwargs):
            manifest = original(*args, **kwargs)
            (self.root / 'app.py').write_text('VALUE=2')
            return manifest
        with patch('recovery_pack.build_manifest', side_effect=changed):
            with self.assertRaises(ValueError):
                self.create()
        self.assertFalse(self.target.exists())

    def test_altered_or_extra_members_are_rejected(self):
        self.create()
        with zipfile.ZipFile(self.target) as archive:
            rows = {name: archive.read(name) for name in archive.namelist()}
        with zipfile.ZipFile(self.target, 'w') as archive:
            for name, raw in rows.items():
                archive.writestr(name, b'altered' if name == 'files/app.py' else raw)
        with self.assertRaises(ValueError):
            recovery_pack.verify_pack(self.target)

    def test_malformed_manifest_has_a_bounded_generic_failure(self):
        self.create()
        with zipfile.ZipFile(self.target) as archive:
            rows = {name: archive.read(name) for name in archive.namelist()}
        catalog = json.loads(rows['bundle-manifest.json'])
        catalog['entries'][0]['path'] = ['not a path']
        with zipfile.ZipFile(self.target, 'w') as archive:
            for name, raw in rows.items():
                archive.writestr(name, json.dumps(catalog).encode() if name == 'bundle-manifest.json' else raw)
        with self.assertRaises(ValueError):
            recovery_pack.verify_pack(self.target)
        with zipfile.ZipFile(self.target, 'w') as archive:
            for name, raw in rows.items():
                archive.writestr(name, raw)
            archive.writestr('../escape.md', 'invalid')
        with self.assertRaises(ValueError):
            recovery_pack.verify_pack(self.target)


if __name__ == '__main__':
    unittest.main()
