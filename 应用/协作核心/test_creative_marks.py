"""Run from this directory on macOS using isolated temporary projects."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
from threading import Barrier
import unittest
from unittest.mock import patch

import creative_image
from creative_marks import Conflict, OwnerMarks
from creative_sample_files import chunk, jpeg, png, populate
import evidence
from knowledge_library import KnowledgeLibrary
from v6_store import V6Store
from workspace_catalog import files


MAC = sys.platform == "darwin" and hasattr(os, "O_NOFOLLOW_ANY")


@unittest.skipUnless(MAC, "macOS ImageIO required")
class ImageTests(unittest.TestCase):
    def test_format_and_corruption(self):
        for ext in (".jpg", ".jpeg"):
            self.assertEqual(creative_image.decode(jpeg(), ext), (1, 1))
        self.assertEqual(creative_image.decode(png(), ".png"), (1, 1))
        for raw, ext in [(png(), ".jpg"), (jpeg(), ".png"), (jpeg()[:-1], ".jpeg"),
                         (b"\xff\xd8\xff\xd9", ".jpg"), (png()[:-1], ".png"),
                         (png()[:40] + b"bad" + png()[43:], ".png"), (png(), ".gif")]:
            with self.assertRaises(ValueError):
                creative_image.decode(raw, ext)

    def test_pixel_and_edge_limits(self):
        self.assertEqual(creative_image.decode(png(width=4096, height=2048), ".png"), (4096, 2048))
        self.assertEqual(creative_image.decode(png(width=8192), ".png"), (8192, 1))
        for w, h in ((4096, 2049), (8193, 1)):
            with self.assertRaises(ValueError):
                creative_image.decode(png(width=w, height=h), ".png")

    def test_real_byte_limit(self):
        image = png()
        filler = chunk(b"vpAg", bytes(creative_image.MAX_BYTES - len(image) - 12))
        raw = image[:-12] + filler + image[-12:]
        self.assertEqual(len(raw), creative_image.MAX_BYTES)
        self.assertEqual(creative_image.decode(raw, ".png"), (1, 1))
        with self.assertRaises(ValueError):
            creative_image.decode(raw + b"x", ".png")


@unittest.skipUnless(MAC, "macOS ImageIO required")
class MarkTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.project = Path(temp.name).resolve()
        populate(self.project)
        self.store = V6Store(self.project, hosts_override={})
        self.library = KnowledgeLibrary(self.project)
        self.marks = OwnerMarks(self.project, self.store, self.library)
        self.coat = self.project / "红外套-v2.png"

    def review(self, name=None, role="服装"):
        return self.marks.review("project", name or self.coat.name, role)

    def test_paging_and_read_only_source(self):
        def catalog(**query):
            return files(self.project, self.store, self.library, dict(source="project", **query))
        before = self.coat.stat()
        self.assertEqual(catalog()["total"], 51)
        row, = catalog(offset=50)["rows"]
        initial = self.review(row["relative"])
        self.assertEqual(initial.state, "未标记")
        self.assertEqual(initial.image.sha256, hashlib.sha256(self.coat.read_bytes()).hexdigest())
        self.assertEqual(self.marks.save(initial, "已采用"), 1)
        self.assertEqual(self.marks.save(initial, "已采用"), 1)
        for query in (dict(q="红外套"), dict(offset=50, q="")):
            row, = catalog(**query)["rows"]
            self.assertEqual(self.review(row["relative"]).state, "已采用")
        self.assertEqual(self.coat.stat().st_ctime_ns, before.st_ctime_ns)
        with self.assertRaises(evidence.EvidenceError):
            evidence.build_manifest(str(self.project), [self.coat.name])

    def test_conflicting_windows_and_roles(self):
        other = OwnerMarks(self.project, V6Store(self.project, hosts_override={}), self.library)
        a = self.review()
        b = other.review("project", self.coat.name, "服装")
        barrier = Barrier(2)

        def change(window, review, state):
            barrier.wait(timeout=5)
            try:
                window.save(review, state)
                return state
            except Conflict:
                return "conflict"

        with ThreadPoolExecutor(max_workers=2) as pool:
            changes = [pool.submit(change, self.marks, a, "已采用"), pool.submit(change, other, b, "备选")]
            results = [future.result() for future in changes]
        self.assertCountEqual(results, ["conflict", self.review().state])
        self.assertEqual(self.review().revision, 1)
        scene = self.review("灯塔-v1.jpg", "场景")
        self.assertEqual(scene.revision, 0)
        self.marks.save(scene, "已采用")
        self.assertEqual(self.review().revision, 1)

    def test_exclusive_choice_must_be_explicit(self):
        self.marks.save(self.review(), "已采用")
        new = self.review("黄雨衣-v3.png")
        with self.assertRaises(Conflict):
            self.marks.save(new, "已采用")
        self.assertEqual(self.review().state, "已采用")
        self.marks.save(new, "已采用", replace=True)
        self.assertEqual(self.review().state, "备选")
        self.assertEqual(self.review("黄雨衣-v3.png").state, "已采用")

    def test_replacement_rename_and_change_during_decode(self):
        self.marks.save(self.review(), "已采用")
        before = self.review()
        moved = self.project / "moved.png"
        self.coat.rename(moved)
        self.assertEqual(self.review(moved.name).state, "未标记")
        self.coat.write_bytes(moved.read_bytes())
        self.assertEqual(self.review().state, "未标记")
        with self.assertRaises(Conflict):
            self.marks.save(before, "废弃")
        self.marks.save(self.review(), "已采用", replace=True)
        self.coat.write_bytes(png(b"\x01\x02\x03"))
        self.assertEqual(self.review().state, "未标记")
        original = creative_image.decode

        def swap(raw, suffix):
            moved.replace(self.coat)
            return original(raw, suffix)

        with patch.object(creative_image, "decode", side_effect=swap), self.assertRaises(ValueError):
            self.review()

    def test_no_alternate_sources_even_if_source_field_is_forged(self):
        for name in ("个人知识库", "Mount", "Child"):
            folder = self.project / name
            folder.mkdir()
            (folder / "item.png").write_bytes(png())
        for filename, name in (("roots.json", "Child"), ("mounts.json", "Mount")):
            (self.project / ".workbench" / filename).write_text(
                json.dumps([{"path": str(self.project / name)}]), encoding="utf-8")
        with self.assertRaises(ValueError):
            self.marks.review("library", self.coat.name, "服装")
        for rel in ("个人知识库/item.png", "Mount/item.png", "Child/item.png", "child/item.png",
                    "../bad.png", str(self.coat), ".workbench/item.png", "secrets/api_token.png"):
            with self.assertRaises(ValueError, msg=rel):
                self.review(rel)

    def test_links_fifo_and_file_size(self):
        (self.project / "link.png").symlink_to(self.coat)
        (self.project / "dir").symlink_to(self.project, target_is_directory=True)
        os.mkfifo(self.project / "pipe.png")
        os.link(self.coat, self.project / "hard.png")
        with (self.project / "big.png").open("wb") as stream:
            stream.truncate(creative_image.MAX_BYTES + 1)
        for name in ("link.png", "dir/练习-0.png", "hard.png", self.coat.name, "pipe.png", "big.png"):
            with self.assertRaises(ValueError, msg=name):
                self.review(name)

    def test_project_binding_and_new_exclusion_after_review(self):
        review = self.review()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            populate(root)
            other = OwnerMarks(root, V6Store(root, hosts_override={}), KnowledgeLibrary(root))
            with self.assertRaises(Conflict):
                other.save(review, "已采用")
        (self.project / ".workbench/mounts.json").write_text(
            json.dumps([dict(path=str(self.project))]), encoding="utf-8")
        with self.assertRaises(ValueError):
            self.marks.save(review, "已采用")
