"""Exercise synthetic skills and optional discovery. No production manifests are opened."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import project_resources as resources


class SkillIndexTests(unittest.TestCase):
    def setUp(self):
        sandbox = tempfile.TemporaryDirectory()
        self.addCleanup(sandbox.cleanup)
        self.root = Path(sandbox.name).resolve()
        self.project = self.root / "project"
        self.project.mkdir()
        self.home = self.root / "home"
        self.lib = self.root / "library"
        for scoped in (patch.object(Path, "home", return_value=self.home), patch("skill_sharing.LIBRARY", self.lib)):
            scoped.start()
            self.addCleanup(scoped.stop)
        self.addCleanup(resources._catalogs.clear)

    def add(self, name, project=None):
        path = (project or self.project) / ".agents/skills" / name / "SKILL.md"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("not returned to clients", encoding="utf8")

    def test_catalog_is_bounded_and_fresh(self):
        self.add("one")
        with patch("project_resources.monotonic", return_value=4) as clock:
            first = resources.discovery(self.project)
            first[0]["name"] = "modified"
            self.add("two")
            self.assertEqual([x["name"] for x in resources.discovery(self.project)], ["one"])
            self.assertEqual(len(resources.discovery(self.project, refresh=True)), 2)
            self.add("three")
            clock.return_value = 20
            self.assertEqual(len(resources.discovery(self.project)), 3)
            for i in range(4):
                other = self.root / str(i)
                self.add("new",other)
                self.assertEqual([r["name"] for r in resources.discovery(other)], ["new"])
            self.assertLessEqual(len(resources._catalogs), 3)

    def test_hints_skip_skill_discovery_and_hide_method(self):
        example = dict(start="起点",end="结果",shortcut="可选过程",detail="references/case.md")
        with patch("project_resources.skill_catalog",side_effect=AssertionError), patch(
                "project_resources.matching_examples",return_value=[example]):
            call = resources.catalog_page
            self.assertEqual(call(self.project, "用量", view="hints")["examples"], [dict(start="起点",end="结果")])
            self.assertEqual(call(self.project, view="hints")["examples"], [])
            self.assertEqual(call(self.project, "参考 用量")["examples"], [example])
            self.assertNotIn("base",call(self.project, "用量",view="hints"))

    def test_page_and_reversible_paths(self):
        for i in range(23):
            self.add("例子-"+str(i))
        self.add("例子-0",self.home)
        rows = resources.skill_catalog(self.project)
        page = resources.compact_skills(rows)
        for raw, light in zip(rows,page["skills"],strict=True):
            group = page["roots"][light["root"]]
            self.assertEqual(raw["path"], group["prefix"]+light["name"]+group["suffix"])
        full = resources.catalog_page(self.project)
        first = resources.catalog_page(self.project,view="index")
        last = resources.catalog_page(self.project,offset=20,view="index")
        self.assertEqual([len(first["skills"]),len(last["skills"]),last["total"]], [20,4,24])
        self.assertIn("path",full["skills"][0])
        self.assertNotIn("path",first["skills"][0])
        self.assertNotIn("not returned",json.dumps(first))
        with self.assertRaises(ValueError):
            resources.catalog_page(self.project,view="other")
        with self.assertRaises(ValueError):
            resources.catalog_page(self.project,offset=-1)

    def test_large_scan_is_not_kept(self):
        with patch("project_resources.skill_catalog", return_value=[{}] * 2049) as scan:
            resources.discovery(self.project)
            resources.discovery(self.project)
            self.assertEqual(scan.call_count,2)
