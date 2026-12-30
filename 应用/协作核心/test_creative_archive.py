import hashlib
from io import BytesIO
from unittest.mock import patch
from zipfile import ZipFile

import creative_archive as archive
from creative_sample_files import png
from test_creative_review import Fixture


class ArchiveTests(Fixture):
    def setUp(self):
        super().setUp()
        self.scope(selection=("coat", "scene"))
        digest = hashlib.sha256(archive._fixture("scene")[1]).hexdigest()
        self.change(1, digest=digest, adopted_digest=digest)
        self.lab = archive.ArchiveRehearsal(self.gate)

    def prepare(self):
        self.allow(original=True)
        return self.lab.prepare(self.gate.check("preview"))

    def test_copy_permission_is_not_original_permission(self):
        self.allow(unrestricted_copy=True)
        with self.assertRaises(PermissionError):
            self.lab.prepare(self.gate.check("preview"))

    def test_final_names_sizes_and_digests(self):
        plan = self.prepare()
        self.assertIn("元数据", plan.warning)
        self.assertEqual([item.name for item in plan.entries], ["Frame.png", "frame (2).png"])
        raw = self.lab.confirm(plan.operation)
        with ZipFile(BytesIO(raw)) as result:
            self.assertEqual(result.namelist(), [item.name for item in plan.entries])
            self.assertEqual(sum(row.file_size for row in result.infolist()), plan.total_bytes)
            for row in plan.entries:
                self.assertEqual(hashlib.sha256(result.read(row.name)).hexdigest(), row.sha256)
        with self.assertRaises(PermissionError):
            self.lab.confirm(plan.operation)

    def test_rename_or_replace_requires_confirmation(self):
        for name, raw in [("renamed.png", png()), ("Frame.png", png(b"\x00\x00\x00"))]:
            operation = self.prepare().operation
            with patch.object(archive, "_fixture", side_effect=[(name, raw), archive._fixture("scene")]):
                with self.assertRaises(PermissionError):
                    self.lab.confirm(operation)
        with patch.object(archive, "_fixture", return_value=("../outside.png", png())):
            with self.assertRaises(ValueError):
                self.prepare()

    def test_interruption_does_not_return_partial_archive_or_replay(self):
        operation = self.prepare().operation
        original = ZipFile.writestr

        def interrupted(handle, info, data):
            if handle.namelist():
                raise OSError("simulated full volume")
            original(handle, info, data)

        with patch.object(ZipFile, "writestr", interrupted), self.assertRaises(OSError):
            self.lab.confirm(operation)
        with self.assertRaises(PermissionError):
            self.lab.confirm(operation)

    def test_cancel_and_revoke_mid_build(self):
        operation = self.prepare().operation
        self.lab.cancel()
        with self.assertRaises(PermissionError):
            self.lab.confirm(operation)
        operation = self.prepare().operation
        verify = archive._verify

        def revoke(buffer, entries):
            verify(buffer, entries)
            self.allow(original=False)

        with patch.object(archive, "_verify", revoke), self.assertRaises(PermissionError):
            self.lab.confirm(operation)

    def test_normalization_collision(self):
        files = [("Café.png", png()), ("CAFE\u0301.png", archive._fixture("scene")[1])]
        with patch.object(archive, "_fixture", side_effect=files * 2):
            plan = self.prepare()
            self.assertEqual([item.name for item in plan.entries], ["Café.png", "CAFÉ (2).png"])
            self.assertTrue(self.lab.confirm(plan.operation))

    def test_cancel_during_verification(self):
        operation = self.prepare().operation
        verify = archive._verify

        def cancel(buffer, entries):
            verify(buffer, entries)
            self.lab.cancel()

        with patch.object(archive, "_verify", cancel), self.assertRaises(PermissionError):
            self.lab.confirm(operation)
