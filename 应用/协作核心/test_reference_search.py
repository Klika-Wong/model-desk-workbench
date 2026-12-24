"""Project-local recommendation tests. All memories, task outcomes and manifests are synthetic."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from memory_flow import MemoryFlow
from project_connector import Exchange
from reference_search import search, rate
from project_resources import _catalogs, catalog_page


class ReferenceTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        folder = Path(tmp.name).resolve()
        self.root = folder/"project"
        self.root.mkdir()
        self.lib = folder/"library"
        self.home = folder/"home"
        for guard in (patch.object(Path,"home",return_value=self.home),
                      patch("skill_sharing.LIBRARY",self.lib),
                      patch.object(MemoryFlow,"_init_version_control"),
                      patch.object(MemoryFlow,"_version_control_commit")):
            guard.start()
            self.addCleanup(guard.stop)
        self.addCleanup(_catalogs.clear)
        self.x = Exchange(self.root)
        (self.root/"proof.txt").write_text("test",encoding="utf8")
        self.manifest("usage-a")
        self.manifest("usage-b")

    def manifest(self,name):
        file = self.root/".agents"/"skills"/name/"SKILL.md"
        file.parent.mkdir(parents=True,exist_ok=True)
        file.write_text("Never load this manifest body",encoding="utf8")
        return file

    def start(self):
        tid = self.x.enqueue("test","check",["proof.txt"],["verify"])["id"]
        return tid,self.x.claim(tid,"fixture")["claim"]

    def test_lesson_lifecycle_and_opt_in_details(self):
        memory = MemoryFlow(self.root)
        def add(stage,title,scope="project"):
            return memory.append_event("user",stage,"lesson",
                     dict(title=title,body="usage 注意事项 "+"甲"*100+"更多细节",scope=scope))["entry_id"]
        old = add("import","usage-old")
        memory.append_event("user","discard","lesson",{},entry_id=old)
        add("propose","usage-pending")
        add("import","usage-private","private")
        live = add("import","usage-current")
        result = search(self.x,"usage")
        self.assertEqual(result["total"],3)
        self.assertNotIn("更多细节",str(result))
        self.assertNotIn("Never load",str(result))
        self.assertNotIn("SKILL.md",str(result))
        item = next(r for r in result["items"] if r["kind"]=="lesson")
        self.assertEqual(item["start"],"usage-current")
        self.assertEqual(search(self.x,"项目经验")["items"],[item])
        full = search(self.x,"usage",item_id=item["id"])["item"]
        self.assertIn("更多细节",full["method"])
        memory.append_event("user","supersede","lesson",{"superseded_by":"next"},entry_id=live)
        with self.assertRaises(ValueError):
            rate(self.x,"usage",item["id"],1)
        self.assertEqual(search(self.x,"usage")["total"],2)

    def test_feedback_idempotent_undo_topic_and_project_scope(self):
        rows = search(self.x,"usage")["items"]
        a,b = [item["id"] for item in rows]
        for _ in range(2):
            rate(self.x," USAGE ",b,1)
        self.assertEqual(search(Exchange(self.root),"usage")["items"][0]["id"],b)
        self.assertNotIn("rating",search(self.x,"usage-b")["items"][0])
        with self.x.connect() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM reference_ratings").fetchone()[0],1)
        rate(self.x,"usage",b,0)
        self.assertEqual(search(self.x,"usage")["items"],rows)
        rate(self.x,"usage",a,-1)
        self.assertEqual(search(self.x,"usage")["items"][0]["id"],b)
        other = self.root.parent/"other"
        other.mkdir()
        with self.assertRaises(ValueError):
            rate(Exchange(other),"usage",b,1)
        self.manifest("usage")
        self.assertEqual(search(self.x,"usage",refresh=True)["items"][0]["start"],"usage")
        self.manifest("usage-a").write_text("new",encoding="utf8")
        self.assertNotIn(a,str(search(self.x,"usage")))

    def test_usage_is_self_reported_review_is_independent(self):
        a,b = search(self.x,"usage")["items"]
        tid,claim = self.start()
        with self.assertRaises(ValueError):
            self.x.submit(tid,claim,"ok",["invalid"])
        self.assertEqual(self.x.get(tid)["state"],"running")
        self.x.submit(tid,claim,"ok",[b["id"],b["id"]])
        self.assertEqual(search(self.x,"usage")["items"],[a,b])
        self.x.review(tid,"accepted","checked")
        first = search(self.x,"usage")["items"][0]
        self.assertEqual((first["id"],first["accepted"]),(b["id"],1))
        tid,claim = self.start()
        self.x.submit(tid,claim,"ok",[b["id"]])
        self.x.review(tid,"blocked","fix")
        self.assertEqual(search(self.x,"usage",item_id=b["id"])["item"]["blocked"],1)
        self.x.recover(tid,"retry")
        second = self.x.claim(tid,"next")
        self.x.submit(tid,second["claim"],"new")
        self.x.review(tid,"accepted","verified")
        self.assertEqual(search(self.x,"usage")["items"][0],first)

    def test_examples_and_history_filter(self):
        folder = self.lib/"workbench-reference"/"references"
        folder.mkdir(parents=True)
        row = dict(tags=["命令"],start="运行命令",end="核验产物",shortcut="只读核对",detail="references/demo.md")
        (folder/"index.json").write_text(json.dumps([row]),encoding="utf8")
        import sqlite3
        from contextlib import closing
        with closing(sqlite3.connect(self.x.directory/"v6_workbench.sqlite3")) as db, db:
            db.executescript("""CREATE TABLE v6_runs(run_id,state);
              CREATE TABLE v6_stages(run_id,stage_id,state);
              CREATE TABLE v6_examples(run_id,stage_id,steps,delivered);""")
            for run in ("a","b","c"):
                db.execute("INSERT INTO v6_runs VALUES (?,?)",(run,"accepted" if run!="c" else "blocked"))
                db.execute("INSERT INTO v6_stages VALUES (?,'s1','accepted')",(run,))
                db.execute("INSERT INTO v6_examples VALUES (?,'s1','运行命令|读取文件',1)",(run,))
        items=search(self.x,"命令")["items"]
        self.assertEqual({i["kind"] for i in items},{"example","history"})
        h=next(i for i in items if i["kind"]=="history")
        self.assertEqual(h["accepted_runs"],2)
        self.assertNotIn("读取文件",str(h))
        self.assertIn("读取文件",search(self.x,"命令",item_id=h["id"])["item"]["method"])
        self.assertEqual(catalog_page(self.root,"命令",view="hints")["examples"][0]["start"],"运行命令")

    def test_managed_copies_do_not_compete_with_sources(self):
        from skill_sharing import manage
        source = self.root/".agents/skills/usage-a/SKILL.md"
        manage(self.root,str(source),"codex","share")
        with patch("skill_sharing._files",side_effect=AssertionError):
            result = search(self.x,"usage-a")
        self.assertEqual(result["total"],1)
        self.assertIn(".agents",result["items"][0]["end"])

    def test_query_caps_and_empty_avoid_discovery(self):
        with patch("reference_search.discovery",side_effect=AssertionError):
            self.assertFalse(search(self.x,"")["items"])
            for term in ["x"*161,None]:
                with self.assertRaises(ValueError):
                    search(self.x,term)
        for i in range(9):
            self.manifest(f"usage-{i}")
        self.manifest("usage-239")
        self.assertEqual(search(self.x,"usage-239")["total"],1)
        self.assertEqual(search(self.x,"请用usage-239核对")["items"][0]["start"],"usage-239")
        first=search(self.x,"usage")
        self.assertTrue(first["has_more"])
        self.assertEqual(len(first["items"]),6)
        self.assertEqual(len(search(self.x,"usage",offset=6)["items"]),6)
