import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from knowledge_library import KnowledgeLibrary
from knowledge_git import sync


class LibraryTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.library = KnowledgeLibrary(self.root)
        self.repo = self.root / "remote.git"
        self.books = self.root / "个人知识库"

    def api(self, action, **data):
        return self.library.dispatch("POST", action, data)

    def test_search_read_and_project_consent(self):
        path = self.api("save", title="交付复核", text="执行验收后检查缺口", source="任务一")["path"]
        found = self.api("search", query="验收")["sources"][0]
        self.assertEqual(found["path"], path)
        self.assertEqual(self.api("search", query="冷冻")["sources"], [])
        with self.assertRaises(PermissionError):
            self.library.agent_search("A", "验收")
        self.api("settings",folder=str(self.books),agentAccess=True,_project="A")
        self.assertEqual(self.library.agent_search("A","验收")["sources"][0]["version"],found["version"])
        with self.assertRaises(PermissionError):
            self.library.agent_search("B","验收")
        (self.books/path).write_text("# 其他资料\n修复驱动",encoding="utf-8")
        with self.assertRaises(ValueError):
            self.library.dispatch("GET","read",dict(path=path,version=found["version"]))
        self.assertEqual(self.api("search", query="验收")["sources"], [])
        (self.books/path).unlink()
        self.assertEqual(self.api("search", query="驱动")["sources"], [])

    def test_git_roundtrip_conflict_noop_and_scope(self):
        subprocess.run(["git","init","--bare",str(self.repo)],check=True,capture_output=True)
        def run(root,cache,base=""):
            return sync(root,self.root/cache,str(self.repo),"main",base)[0]
        name = self.api("save", title="模板",text="初版")["path"]
        (self.books/"private.md").write_text("private",encoding="utf-8")
        first = run(self.books,"cache1")
        self.assertEqual(run(self.books,"cache1",first),first)
        other = self.root/"副本"
        self.assertEqual(run(other,"cache2"), first)
        self.assertFalse((other/"private.md").exists())
        (other/name).write_text("远端更新",encoding="utf-8")
        second = run(other,"cache2",first)
        (self.books/name).write_text("本地修改",encoding="utf-8")
        with self.assertRaisesRegex(ValueError,"双方"):
            run(self.books,"cache1",first)
        self.assertEqual((self.books/name).read_text(encoding="utf-8"),"本地修改")
        (self.books/name).write_bytes((other/name).read_bytes())
        self.assertEqual(run(self.books,"cache1",first),second)
        (other/name).unlink()
        third = run(other,"cache2",second)
        self.assertEqual(run(self.books,"cache1",second), third)
        self.assertFalse((self.books/name).exists())

    def test_model_retrieval_and_cache(self):
        self.api("save",title="交付",text="冻结版本")
        self.api("settings",folder=str(self.books),model="mock",embedding="mock")
        def reply(endpoint,body):
            if endpoint=="generate":
                return dict(response="应冻结版本。[1]")
            count=len(body["input"]) if isinstance(body["input"],list) else 1
            return dict(embeddings=[[1.,0.] for _ in range(count)])
        with patch("knowledge_library.ollama",side_effect=reply) as mock:
            self.assertIn("[1]",self.api("ask",query="baseline")["answer"])
            self.assertEqual(mock.call_count,3)
            self.api("search",query="baseline")
            self.assertEqual(mock.call_count,4)

    def test_existing_markdown_scope(self):
        notes=self.books/"工作流"
        notes.mkdir(parents=True)
        (notes/"工具.md").write_text("视频裁剪",encoding="utf-8")
        (self.books/".private.md").write_text("private",encoding="utf-8")
        self.assertFalse(self.api("search",query="裁剪")["sources"])
        self.api("settings",folder=str(self.books), allMarkdown=True)
        self.assertEqual(self.api("search",query="裁剪")["sources"][0]["path"],"工作流/工具.md")
        self.assertFalse(self.api("search",query="private")["sources"])
        subprocess.run(["git","init","--bare",str(self.repo)],check=True,capture_output=True)
        rev,_=sync(self.books,self.root/"cache",str(self.repo),"main","",True)
        other=self.root/"second"
        self.assertEqual(sync(other,self.root/"cache2",str(self.repo),"main","",True)[0], rev)
        self.assertTrue((other/"工作流"/"工具.md").is_file())

    def test_offline_sync_accepts_concurrent_save(self):
        self.api("settings",folder=str(self.books),remote="https://github.com/example/library")
        def offline(*args):
            self.api("save",title="途中收藏",text="断网仍能保存")
            with self.assertRaisesRegex(ValueError,"正在同步"):
                self.api("sync")
            raise ValueError("测试网络离线")
        with patch("knowledge_library.sync",side_effect=offline):
            with self.assertRaisesRegex(ValueError,"离线"):
                self.api("sync")
        self.assertTrue(self.api("search",query="断网")["sources"])

    def test_scheduled_catchup_and_duplicate_suppression(self):
        self.api("save",title="周期",text="计划")
        self.api("settings",folder=str(self.books),remote="https://github.com/example/library",days=1)
        self.api("scheduled")
        with self.library.database() as db:
            cfg=self.library.settings(db)
            cfg["next"]=1
            self.library.update(db,cfg)
        with patch("knowledge_library.sync",return_value=("test",{})) as op:
            self.api("scheduled")
            self.api("scheduled")
            self.assertEqual(op.call_count,1)

if __name__ == "__main__":
    unittest.main()

