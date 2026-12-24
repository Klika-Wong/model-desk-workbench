"""Tests for 协作核心/context_routes.py.  Standard library, temp projects only."""

import hashlib
import json
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import context_routes  # noqa: E402
from context_routes import ContextRouteError, load_source, plan_context  # noqa: E402


class Base(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = os.path.realpath(self._tmp.name)

    def write(self, rel, text):
        path = os.path.join(self.root, *rel.split("/"))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        if isinstance(text, bytes):
            with open(path, "wb") as fh:
                fh.write(text)
        else:
            with open(path, "w", encoding="utf-8", newline="") as fh:
                fh.write(text)
        return path

    def brief(self, body):
        return self.write("PROJECT_CONTEXT.md", body)

    def sha(self, rel):
        with open(os.path.join(self.root, *rel.split("/")), "rb") as fh:
            return hashlib.sha256(fh.read()).hexdigest()

    def plan(self, task):
        return plan_context(self.root, task)


class TagTests(Base):
    def test_casefold_substring_match_and_three_section_cap(self):
        self.write("a.md", "A\n")
        self.brief(
            "# 项目\n\n简介\n\n## 按需读取\n\n"
            "### match: Alpha 交接\n- a.md\n\n"
            "### match: BETA 进度\n- a.md\n\n"
            "### match: gamma\n- a.md\n\n"
            "### match: DELTA 模型\n- a.md\n\n"
        )
        plan = self.plan("处理ALPHA与beta还有delta")
        self.assertEqual([r["tags"] for r in plan["routes"]],
                         [["Alpha", "交接"], ["BETA", "进度"], ["DELTA", "模型"]])
        self.assertEqual(plan["routes"][0]["matched_tags"], ["Alpha"])
        self.assertEqual(plan["routes"][1]["matched_tags"], ["BETA"])
        self.assertEqual(plan["routes"][2]["matched_tags"], ["DELTA"])
        self.assertTrue(plan["available"])

    def test_substring_inside_longer_word_matches(self):
        self.write("a.md", "A\n")
        self.brief("### match: route\n- a.md\n")
        task = "please reroute the rerouting path"
        self.assertGreaterEqual(task.casefold().find("route"), 0)
        routes = self.plan(task)["routes"]
        self.assertEqual([r["matched_tags"] for r in routes], [["route"]])

    def test_heading_changes_brief_sha_and_summary(self):
        self.write("a.md", "A\n")
        self.brief("# 项目\n\n摘要文字\n\n### match: 任务\n- a.md\n")
        plan = self.plan("任务")
        self.assertEqual(plan["summary"], "摘要文字")
        self.assertEqual(plan["brief_sha256"], self.sha("PROJECT_CONTEXT.md"))


class SelectionTests(Base):
    def test_no_match_loads_nothing(self):
        self.write("a.md", "A\n")
        self.brief("### match: 交接\n- a.md\n")
        plan = self.plan("完全无关的请求")
        self.assertTrue(plan["available"])
        self.assertEqual(plan["routes"], [])
        self.assertEqual(plan["sources"], [])
        self.assertEqual(plan["unavailable"], [])

    def test_missing_brief_is_explicit_and_not_scanned(self):
        self.write("other.md", "### match: 一切\n- other.md\n")
        plan = self.plan("一切")
        self.assertFalse(plan["available"])
        self.assertEqual(plan["sources"], [])
        self.assertEqual(plan["routes"], [])
        self.assertIsNone(plan["brief_sha256"])
        self.assertIsNone(plan["token_count"])

    def test_sources_capped_at_eight_in_document_order(self):
        for i in range(10):
            self.write("f%d.md" % i, "body %d\n" % i)
        self.brief(
            "### match: 全量\n"
            + "".join("- f%d.md\n" % i for i in range(10))
        )
        plan = self.plan("全量")
        self.assertEqual(len(plan["sources"]), 8)
        self.assertEqual([s["path"] for s in plan["sources"]], ["f%d.md" % i for i in range(8)])

    def test_more_than_three_sections_only_three_parsed(self):
        for i in range(5):
            self.write("s%d.md" % i, "x\n")
        self.brief("".join("### match: 标签%d\n- s%d.md\n\n" % (i, i) for i in range(5)))
        plan = self.plan("标签 标签0 标签1 标签2 标签3 标签4")
        self.assertEqual(len(plan["routes"]), 3)

    def test_duplicate_pointers_collapsed(self):
        self.write("a.md", "A\n")
        self.write("b.md", "B\n")
        self.brief(
            "### match: 任务\n- a.md\n- ./a.md\n- b.md\n"
            "### match: 连接器\n- a.md\n- b.md\n"
        )
        plan = self.plan("任务连接器")
        self.assertEqual([s["path"] for s in plan["sources"]], ["a.md", "b.md"])
        self.assertEqual(plan["routes"][0]["paths"], ["a.md", "b.md"])
        self.assertEqual(plan["routes"][1]["paths"], ["a.md", "b.md"])

    def test_body_of_execution_section_is_not_pointers(self):
        self.write("约定记录.md", "conventions\n")
        self.write("safe.md", "safe\n")
        self.brief(
            "### match: 任务\n- safe.md\n\n"
            "### 执行约定\n\n"
            "- 约定记录.md\n"
            "- 每项先明确范围再执行\n"
        )
        plan = self.plan("任务 约定")
        self.assertEqual([s["path"] for s in plan["sources"]], ["safe.md"])
        self.assertEqual(len(plan["routes"]), 1)

    def test_pointer_list_stops_at_any_heading_level(self):
        for name in ("a.md", "late.md", "b.md", "other.md"):
            self.write(name, name + "\n")
        self.brief(
            "### match: 任务\n- a.md\n\n#### 其他\n\n- late.md\n\n"
            "##### 深一级\n\n- b.md\n\n## 执行约定\n- other.md\n"
        )
        plan = self.plan("任务")
        self.assertEqual([s["path"] for s in plan["sources"]], ["a.md"])
        self.assertEqual(plan["routes"][0]["paths"], ["a.md"])

    def test_deeper_heading_variants_bound_the_block(self):
        for name in ("a.md", "late.md"):
            self.write(name, name + "\n")
        for heading in ("#### 其他", "##### 更深", "###### 最深", "#### 直接" + "标题"):
            self.brief("### match: 任务\n- a.md\n\n" + heading + "\n\n- late.md\n")
            plan = self.plan("任务")
            self.assertEqual([s["path"] for s in plan["sources"]], ["a.md"], msg=heading)

    def test_bullets_with_prose_are_not_pointers(self):
        self.write("a.md", "A\n")
        self.brief("### match: 任务\n- a.md\n- 每项先明确范围再执行\n- 只读取当前任务相关指针\n")
        plan = self.plan("任务")
        self.assertEqual([s["path"] for s in plan["sources"]], ["a.md"])


class ProtectionTests(Base):
    def test_plan_never_returns_content(self):
        self.write("a.md", "UNIQUE-SOURCE-CONTENT\n")
        self.brief("### match: 任务\n- a.md\n")
        plan = self.plan("任务")
        self.assertEqual(plan["sources"][0]["path"], "a.md")
        self.assertEqual(plan["sources"][0]["bytes"], len(b"UNIQUE-SOURCE-CONTENT\n"))
        self.assertEqual(plan["sources"][0]["sha256"], self.sha("a.md"))
        text = json.dumps(plan, ensure_ascii=False)
        self.assertNotIn("UNIQUE-SOURCE-CONTENT", text)
        self.assertNotIn("text", plan["sources"][0])
        self.assertIsNone(plan["token_count"])

    def test_unavailable_source_does_not_block_valid_ones(self):
        self.write("ok.md", "ok\n")
        self.brief(
            "### match: 任务\n"
            "- missing.md\n"
            "- ok.md\n"
            "- app.exe\n"
            "- .model-desk/x.json\n"
            "- big.md\n"
        )
        self.write("app.exe", b"MZ\x00\x00")
        self.write("big.md", "z" * 32769)
        plan = self.plan("任务")
        self.assertEqual([s["path"] for s in plan["sources"]], ["ok.md"])
        # 5 pointers, 0-based incl. invalid ones: 0,2,3,4 fail; 1 is ok.
        self.assertEqual([item["index"] for item in plan["unavailable"]], [0, 2, 3, 4])
        for item in plan["unavailable"]:
            self.assertEqual(set(item), {"index", "reason"})
        reasons = " ".join(item["reason"] for item in plan["unavailable"])
        for leak in ("missing.md", "app.exe", ".model-desk", "big.md", "MZ"):
            self.assertNotIn(leak, reasons)
        self.assertIn("source exceeds 32768 bytes", reasons)

    def test_exactly_max_size_accepted(self):
        self.write("edge.md", "x" * 32768)
        self.brief("### match: 任务\n- edge.md\n")
        plan = self.plan("任务")
        self.assertEqual([s["path"] for s in plan["sources"]], ["edge.md"])
        self.assertEqual(plan["sources"][0]["bytes"], 32768)

    def test_candidates_beyond_eight_still_do_not_break(self):
        self.write("a.md", "A\n")
        self.brief(
            "### match: 任务\n"
            + "".join("- safe%d.md\n" % i for i in range(9))
            + "- a.md\n"
        )
        plan = self.plan("任务")
        self.assertEqual(len(plan["unavailable"]), 8)
        self.assertEqual([item["index"] for item in plan["unavailable"]], list(range(8)))
        self.assertEqual(plan["sources"], [])
        self.assertEqual(plan["routes"][0]["paths"], [])

    def test_unavailable_entries_count_toward_eight_source_cap(self):
        # Eight missing pointers fill the window before the valid one.
        self.write("ok.md", "ok\n")
        self.brief(
            "### match: 任务\n"
            + "".join("- m%d.md\n" % i for i in range(8))
            + "- ok.md\n"
        )
        plan = self.plan("任务")
        self.assertEqual([item["index"] for item in plan["unavailable"]], list(range(8)))
        self.assertEqual(plan["sources"], [])
        self.assertEqual(plan["routes"][0]["paths"], [])

    def test_route_paths_hold_only_verified_deduplicated_paths(self):
        self.write("ok.md", "ok\n")
        self.write("big.md", "z" * 32769)
        self.brief(
            "### match: 任务\n- ok.md\n- big.md\n- ./ok.md\n- missing.md\n"
            "### match: 同时\n- ../escape.md\n- ok.md\n"
        )
        plan = self.plan("任务 同时")
        for route in plan["routes"]:
            paths = route["paths"]
            self.assertEqual(len(paths), len(set(paths)))
            for path in paths:
                self.assertIn(path, [s["path"] for s in plan["sources"]])
        self.assertEqual(plan["routes"][0]["paths"], ["ok.md"])
        self.assertEqual(plan["routes"][1]["paths"], ["ok.md"])
        self.assertEqual({s["path"] for s in plan["sources"]}, {"ok.md"})

    def test_no_matching_routes_after_pointer_scan(self):
        self.write("a.md", "A\n")
        self.brief("### match: 甲\n- a.md\n### match: 乙\n- a.md\n### match: 丙\n- a.md\n"
                   "### match: 丁\n- a.md\n")
        plan = self.plan("甲 乙 丙")
        self.assertEqual(len(plan["routes"]), 3)
        self.assertEqual([s["path"] for s in plan["sources"]], ["a.md"])


class ContractTests(Base):
    def test_error_is_valueerror_compatible(self):
        self.brief("### match: 任务\n- a.md\n")
        with self.assertRaises(ValueError):
            plan_context(self.root, "")
        with self.assertRaises(ContextRouteError):
            plan_context(self.root, "")

    def test_controller_style_refusal(self):
        # The controller refuses on except ValueError; every rejection qualifies.
        self.write("src/app.py", "x\n")
        self.brief("### match: 任务\n- src/app.py\n")
        plan = self.plan("任务")
        sha = plan["sources"][0]["sha256"]
        refusals = [
            dict(path="not.md", source_sha256=sha),
            dict(path="src/app.py", source_sha256="0" * 64),
        ]
        for kwargs in refusals:
            with self.assertRaises(ValueError):
                load_source(self.root, "任务", brief_sha256=plan["brief_sha256"], **kwargs)


class LoadTests(Base):
    def setUp(self):
        super().setUp()
        self.write("src/app.py", "print('hi')\n")
        self.brief("### match: 任务\n- src/app.py\n")

    def load(self, task="任务", path="src/app.py", source_sha=None, brief_sha=None):
        plan = self.plan(task)
        entry = next((s for s in plan["sources"] if s["path"] == path), None)
        return load_source(
            self.root,
            task,
            path,
            source_sha256=source_sha or (entry and entry["sha256"]),
            brief_sha256=brief_sha or plan["brief_sha256"],
        )

    def test_loads_exact_bytes_and_hash(self):
        result = self.load()
        self.assertEqual(result["source"], "src/app.py")
        self.assertEqual(result["text"], "print('hi')\n")
        self.assertEqual(result["bytes"], len(b"print('hi')\n"))
        self.assertEqual(result["sha256"], self.sha("src/app.py"))
        self.assertEqual(result["brief_sha256"], self.sha("PROJECT_CONTEXT.md"))
        self.assertIsNone(result["token_count"])

    def test_unrouted_path_refused(self):
        self.write("other.py", "nope\n")
        plan = self.plan("任务")
        with self.assertRaises(ContextRouteError):
            load_source(self.root, "任务", "other.py",
                        source_sha256=self.sha("other.py"),
                        brief_sha256=plan["brief_sha256"])

    def test_task_without_route_refused(self):
        plan = self.plan("无关")
        with self.assertRaises(ContextRouteError):
            load_source(self.root, "无关", "src/app.py",
                        source_sha256=self.sha("src/app.py"),
                        brief_sha256=plan["brief_sha256"])

    def test_changed_brief_refused(self):
        plan = self.plan("任务")
        sha = plan["sources"][0]["sha256"]
        self.brief("### match: 任务\n- src/app.py\n\n额外一行\n")
        with self.assertRaises(ContextRouteError):
            load_source(self.root, "任务", "src/app.py",
                        source_sha256=sha, brief_sha256=plan["brief_sha256"])

    def test_route_removed_from_brief_refused(self):
        plan = self.plan("任务")
        sha = plan["sources"][0]["sha256"]
        self.brief("### match: 其他\n- src/app.py\n")
        with self.assertRaises(ContextRouteError):
            load_source(self.root, "任务", "src/app.py",
                        source_sha256=sha, brief_sha256=plan["brief_sha256"])

    def test_changed_source_refused(self):
        plan = self.plan("任务")
        sha = plan["sources"][0]["sha256"]
        self.write("src/app.py", "print('changed')\n")
        with self.assertRaises(ContextRouteError):
            load_source(self.root, "任务", "src/app.py",
                        source_sha256=sha, brief_sha256=plan["brief_sha256"])

    def test_wrong_fixed_digests_refused(self):
        plan = self.plan("任务")
        sha = plan["sources"][0]["sha256"]
        with self.assertRaises(ContextRouteError):
            load_source(self.root, "任务", "src/app.py",
                        source_sha256="0" * 64, brief_sha256=plan["brief_sha256"])
        with self.assertRaises(ContextRouteError):
            load_source(self.root, "任务", "src/app.py",
                        source_sha256=sha, brief_sha256="0" * 64)
        for bad in ("ABC", "g" * 64, 64, None, "a" * 63, "A" * 64):
            with self.assertRaises(ContextRouteError, msg=repr(bad)):
                load_source(self.root, "任务", "src/app.py",
                            source_sha256=bad, brief_sha256=plan["brief_sha256"])

    def test_external_and_traversal_paths_refused_generically(self):
        plan = self.plan("任务")
        sha = plan["sources"][0]["sha256"]
        for bad in ["../src/app.py", os.path.join(self.root, "src", "app.py"),
                    "C:/Windows/x.md", "src/../src/app.py", "src\\..\\..\\x.md",
                    ".model-desk/x.json", "src/app.py:ads", "src/con.md"]:
            with self.assertRaises(ContextRouteError, msg=repr(bad)) as ctx:
                load_source(self.root, "任务", bad, source_sha256=sha,
                            brief_sha256=plan["brief_sha256"])
            message = str(ctx.exception)
            self.assertNotIn("app.py", message)
            self.assertNotIn(self.root, message)

    def test_oversized_source_refused_even_if_routed_early(self):
        self.write("big.md", "z" * 32769)
        self.brief("### match: 任务\n- big.md\n- src/app.py\n")
        plan = self.plan("任务")
        self.assertEqual([s["path"] for s in plan["sources"]], ["src/app.py"])
        with self.assertRaises(ContextRouteError):
            load_source(self.root, "任务", "big.md",
                        source_sha256="a" * 64, brief_sha256=plan["brief_sha256"])

    def test_utf8_sig_and_bad_encoding(self):
        self.write("bom.md", b"\xef\xbb\xbfhello\n")
        self.write("latin.md", "caf\u00e9".encode("latin-1"))
        self.brief("### match: 任务\n- bom.md\n- latin.md\n")
        plan = self.plan("任务")
        by_path = {s["path"]: s["sha256"] for s in plan["sources"]}
        result = load_source(self.root, "任务", "bom.md",
                             source_sha256=by_path["bom.md"],
                             brief_sha256=plan["brief_sha256"])
        self.assertEqual(result["text"], "hello\n")
        self.assertEqual(result["bytes"], len(b"\xef\xbb\xbfhello\n"))
        with self.assertRaises(ContextRouteError):
            load_source(self.root, "任务", "latin.md",
                        source_sha256=by_path["latin.md"],
                        brief_sha256=plan["brief_sha256"])

    def test_bad_task_text(self):
        for bad in ("", "   ", None, 5, "x" * 16001):
            with self.assertRaises(ContextRouteError, msg=repr(bad)[:20]):
                plan_context(self.root, bad)
        self.assertTrue(plan_context(self.root, "x" * 16000)["available"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
