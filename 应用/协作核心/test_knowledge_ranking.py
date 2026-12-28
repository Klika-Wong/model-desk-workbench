import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from knowledge_answers import INSUFFICIENT, UNCITED, cited_answer, general_request
from knowledge_library import KnowledgeLibrary
from knowledge_grounding import check_support
from knowledge_numeric import select_number
from knowledge_rank import lexical, select, weighted


def row(path, title, body, version="1"):
    return dict(path=path, n=0, title=title, text=body, version=version)


class RankingTest(unittest.TestCase):
    def test_context_and_low_overlap(self):
        src = [row(str(n), "月份", "冬季可以滑雪") for n in range(5)]
        request = general_request("ds7b-fast", "冬季活动", src)
        self.assertNotIn("[3]", request["prompt"])
        self.assertIn("[5]", general_request("ds7b-fast", "汇总所有活动", src)["prompt"])
        self.assertIn("[5]", general_request("other", "冬季活动", src)["prompt"])
        self.assertIn("无法核实", check_support("冬季活动", "附近的滑冰场将在周末免费开放。[1]", src))
        self.assertEqual(check_support("冬季活动", "滑雪[1]", src), "滑雪[1]")

    def test_incremental_fts(self):
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        rows = [row("a", "甲", "foo.bar 缓存"), row("b", "乙", "foo_bar 重试")]
        for _ in range(2):
            self.assertEqual(lexical(db, rows, '"foo.bar" OR * --')[0], [0])
        self.assertEqual(db.execute("SELECT count(*) FROM library_fts").fetchone()[0], 2)
        rows = [row("b", "丙", "延迟", "2")]
        self.assertEqual(lexical(db, rows, "缓存 重试")[0], [])
        self.assertEqual(lexical(db, rows, "延迟")[0], [0])
        self.assertEqual(db.execute("SELECT count(*) FROM library_fts").fetchone()[0], 1)

    def test_no_fts_extension(self):
        db = Mock()
        db.execute.side_effect = sqlite3.OperationalError("no such module: fts5")
        hits, warning = lexical(db, [row("a", "甲", "轨道")], "轨道")
        self.assertEqual(hits, [0])
        self.assertIn("FTS5", warning)

    def test_rrf_and_reference(self):
        self.assertEqual(weighted([7, 6, 5, 4, 3], [1, 2, 3, 4, 5])[0], 1)
        rows = [row("a", "图册总览", "转交见《移交说明》"),
                row("b", "移交说明", "参见《更远一层》"),
                row("c", "更远一层", "其他")]
        self.assertEqual(select(rows, "图册总览", [], [0]), [0, 1])
        rows.append(row("d", "移交说明", "同名不提升"))
        self.assertEqual(select(rows, "图册总览", [], [0]), [0])

    def test_exact_code_and_comparison(self):
        rows = [row("a", "春季项目", "useCache"), row("b", "秋季项目", "user.cache"),
                row("c", "冬季项目", "user_cache")]
        self.assertEqual(select(rows, "user.cache", [], [2, 0])[0], 1)
        self.assertEqual(select(rows, "useCache 有何作用", [], [1])[0], 0)
        self.assertEqual(select(rows, "对比春季项目和冬季项目", [], [1])[:2], [0, 2])

    def test_numeric_scope(self):
        gen = Mock(return_value=dict(response='{"choice":"A"}'))
        src = [row("a", "记录数", "LIMIT_ROWS 为 123 行，等待 5 秒。")]
        ask = lambda q: select_number("ds7b-fast:latest", q, src, gen)
        self.assertEqual(ask("LIMIT_ROWS 等于多少条？"), "123行 [1]")
        for query in ("LIMIT_ROWS 为多少，为什么？", "LIMIT_ROWS 和数量分别是多少？",
                      "LIMIT_ROWS 怎么设置？", "LIMIT_ROWS 多少行多少秒？"):
            self.assertIsNone(ask(query))
        src[0]["text"] = "LIMIT_ROWS 为 -1.5"
        self.assertIsNone(ask("LIMIT_ROWS 取值为多少？"))
        self.assertEqual(gen.call_count, 1)

    def test_invalid_citation(self):
        self.assertEqual(cited_answer('{"answer":"猜测","sources":[]}', 1, True), INSUFFICIENT)
        self.assertEqual(cited_answer('{"answer":"甲","sources":[2]}', 1, True), UNCITED)
        self.assertEqual(cited_answer('{"answer":"甲","sources":[true]}', 1, True), UNCITED)
        self.assertEqual(cited_answer('{"answer":"甲","sources":[1,1]}', 2, True), "甲[1]")
        self.assertEqual(cited_answer("<think>中断 [1]", 1, False), UNCITED)
        self.assertEqual(cited_answer("甲[1]", 1, False), "甲[1]")

    def test_folder_switch_and_offline(self):
        with tempfile.TemporaryDirectory() as folder:
            lib = KnowledgeLibrary(folder)
            def post(action, **data):
                return lib.dispatch("POST", action, data)
            post("save", title="银河", text="望远镜")
            post("settings", folder=str(Path(folder)/"个人知识库"), embedding="offline")
            with patch("knowledge_library.ollama", side_effect=ValueError("offline")):
                result = post("search", query="望远镜")
            self.assertIn("关键词", result["warning"])
            self.assertTrue(result["sources"])
            post("settings", folder=str(Path(folder)/"新目录"))
            self.assertEqual(post("ask", query="望远镜")["answer"], INSUFFICIENT)

    def test_agent_revocation(self):
        with tempfile.TemporaryDirectory() as folder:
            lib = KnowledgeLibrary(folder)
            lib.dispatch("POST", "save", dict(title="甲", text="望远镜"))
            args = dict(folder=str(Path(folder)/"个人知识库"), _project="p", embedding="mock")
            lib.dispatch("POST", "settings", dict(args, agentAccess=True))
            def revoke(*_):
                lib.dispatch("POST", "settings", dict(args, agentAccess=False))
                raise ValueError("offline")
            with patch("knowledge_library.ollama", side_effect=revoke):
                with self.assertRaises(PermissionError):
                    lib.agent_search("p", "望远镜")
