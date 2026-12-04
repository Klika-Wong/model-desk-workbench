"""Offline temp-directory tests for report_hub.py."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

from report_hub import HubError, main, render_hub, write_hub


class TestReportHub(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.project = self.root / "proj"
        self.project.mkdir()
        self.reports = self.project / "reports"
        self.reports.mkdir()
        self.heatmap = self.reports / "heatmap.html"
        self.heatmap.write_text("<html>SENTINEL_HEATMAP_BODY</html>", encoding="utf-8")
        self.quota = self.reports / "quota.html"
        self.quota.write_text("<html>SENTINEL_QUOTA_BODY</html>", encoding="utf-8")

    def test_render_hub_contains_links_and_sections_without_embedding(self):
        html_doc = render_hub(str(self.project), str(self.heatmap), str(self.quota))
        self.assertIn("reports/heatmap.html", html_doc)
        self.assertIn("reports/quota.html", html_doc)
        self.assertIn("实测", html_doc)
        self.assertIn("估算", html_doc)
        self.assertIn("未知", html_doc)
        self.assertIn("Antigravity", html_doc)
        self.assertIn("尚未确认切换结果", html_doc)
        self.assertIn("缺失上下文信息时保持未知", html_doc)
        self.assertNotIn("核对当前模型剩余额度与上下文负载", html_doc)
        # Must NOT read or embed report contents
        self.assertNotIn("SENTINEL_HEATMAP_BODY", html_doc)
        self.assertNotIn("SENTINEL_QUOTA_BODY", html_doc)
        # Must NOT contain external resources or JS
        lowered = html_doc.lower()
        self.assertNotIn("<script", lowered)
        self.assertNotIn("http://", lowered)
        self.assertNotIn("https://", lowered)
        self.assertNotIn("onclick=", lowered)

    def test_render_hub_optional_quota_omitted(self):
        html_doc = render_hub(str(self.project), str(self.heatmap))
        self.assertIn("reports/heatmap.html", html_doc)
        self.assertIn("未提供", html_doc)

    def test_requires_explicit_absolute_project(self):
        with self.assertRaises(HubError):
            render_hub("relative_proj", str(self.heatmap))
        with self.assertRaises(HubError):
            render_hub("", str(self.heatmap))
        with self.assertRaises(HubError):
            render_hub(str(self.root / "missing_proj"), str(self.heatmap))

    def test_missing_report_rejected(self):
        with self.assertRaises(HubError):
            render_hub(str(self.project), str(self.reports / "missing.html"))
        with self.assertRaises(HubError):
            render_hub(str(self.project), str(self.heatmap), str(self.reports / "missing_q.html"))

    def test_cross_project_rejected(self):
        other = self.root / "other_project"
        other.mkdir()
        other_hm = other / "heatmap.html"
        other_hm.write_text("<html>other</html>", encoding="utf-8")
        with self.assertRaises(HubError):
            render_hub(str(self.project), str(other_hm))
        with self.assertRaises(HubError):
            render_hub(str(self.project), "../other_project/heatmap.html")
        with self.assertRaises(HubError):
            render_hub(str(self.project), str(self.heatmap), str(other_hm))
        with self.assertRaises(HubError):
            write_hub(str(self.project), str(self.heatmap), str(other / "hub.html"))

    def test_model_desk_rejected(self):
        md = self.project / ".model-desk"
        md.mkdir()
        md_hm = md / "heatmap.html"
        md_hm.write_text("<html>x</html>", encoding="utf-8")
        with self.assertRaises(HubError):
            render_hub(str(self.project), str(md_hm))
        md_alias = self.project / ".MODEL-DESK"
        with self.assertRaises(HubError):
            render_hub(str(md_alias), str(self.heatmap))
        with self.assertRaises(HubError):
            write_hub(str(self.project), str(self.heatmap), str(md / "hub.html"))

    def test_symlink_rejected(self):
        outside = self.root / "outside.html"
        outside.write_text("<html>outside</html>", encoding="utf-8")
        link_hm = self.reports / "link_hm.html"
        try:
            os.symlink(str(outside), str(link_hm))
        except (OSError, NotImplementedError):
            self.skipTest("cannot create symlink on this system")
        with self.assertRaises(HubError):
            render_hub(str(self.project), str(link_hm))

    def test_escaping_project_and_special_filename(self):
        special_proj = self.root / "proj'&1"
        special_proj.mkdir()
        sub = special_proj / "sub dir"
        sub.mkdir()
        special_hm = sub / "heat#map'1&2%.html"
        special_hm.write_text("<html>ok</html>", encoding="utf-8")
        html_doc = render_hub(str(special_proj), str(special_hm))
        # Project path must be HTML-escaped
        self.assertIn("proj&#x27;&amp;1", html_doc)
        self.assertNotIn("proj'&1", html_doc)
        # href must URL-encode # % ' & space so they cannot break href or fragment
        self.assertIn('href="sub%20dir/heat%23map%271%262%25.html"', html_doc)
        self.assertIn("heat#map&#x27;1&amp;2%.html", html_doc)

    def test_output_cannot_overwrite_input(self):
        with self.assertRaises(HubError):
            write_hub(str(self.project), str(self.heatmap), str(self.heatmap))
        with self.assertRaises(HubError):
            write_hub(
                str(self.project),
                str(self.heatmap),
                str(self.quota),
                quota_path=str(self.quota),
            )

    def test_output_cannot_overwrite_input_via_hardlink(self):
        hardlink_out = self.reports / "heatmap_alias.html"
        try:
            os.link(str(self.heatmap), str(hardlink_out))
        except (OSError, NotImplementedError):
            self.skipTest("cannot create hardlink on this filesystem")
        with self.assertRaises(HubError):
            write_hub(str(self.project), str(self.heatmap), str(hardlink_out))
        self.assertEqual(
            self.heatmap.read_text(encoding="utf-8"),
            "<html>SENTINEL_HEATMAP_BODY</html>",
        )

    def test_non_html_and_sensitive_report_paths_rejected_without_creating_secrets(self):
        plain_txt = self.reports / "notes.txt"
        plain_txt.write_text("plain text", encoding="utf-8")
        with self.assertRaises(HubError):
            render_hub(str(self.project), str(plain_txt))
        # Reject sensitive/protected paths without creating credential-like files
        for bad in (
            self.project / ".env",
            self.project / ".env.html",
            self.reports / "my_secret.html",
            self.reports / "api_token.htm",
            self.project / ".ssh" / "report.html",
            self.project / ".git" / "report.html",
        ):
            with self.assertRaises(HubError):
                render_hub(str(self.project), str(bad))

    def test_cli_writes_hub_with_relative_links(self):
        out = self.reports / "hub.html"
        rc = main([
            "--project", str(self.project),
            "--heatmap", str(self.heatmap),
            "--quota", str(self.quota),
            "--output", str(out),
        ])
        self.assertEqual(rc, 0)
        written = out.read_text(encoding="utf-8")
        self.assertIn('href="heatmap.html"', written)
        self.assertIn('href="quota.html"', written)

    def test_cli_rejects_overwrite_input(self):
        with self.assertRaises(SystemExit) as ctx:
            main([
                "--project", str(self.project),
                "--heatmap", str(self.heatmap),
                "--output", str(self.heatmap),
            ])
        self.assertNotEqual(ctx.exception.code, 0)


if __name__ == "__main__":
    unittest.main()
