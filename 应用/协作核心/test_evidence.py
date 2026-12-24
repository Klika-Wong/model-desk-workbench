"""Tests for 协作核心/evidence.py.  Standard library only, temp dirs only."""

import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import evidence  # noqa: E402

MODULE = os.path.join(HERE, "evidence.py")


class Base(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = os.path.realpath(self._tmp.name)
        self.write("notes.md", "# notes\nhello\n")
        self.write("src/app.py", "print('hi')\n")
        self.write("docs/readme.txt", "readme\n")

    def write(self, rel, text, root=None):
        path = os.path.join(root or self.root, *rel.split("/"))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        if isinstance(text, bytes):
            with open(path, "wb") as fh:
                fh.write(text)
        else:
            # newline="" keeps "\n" byte-exact across platforms.
            with open(path, "w", encoding="utf-8", newline="") as fh:
                fh.write(text)
        return path


class BuildTests(Base):
    def test_normal_manifest(self):
        m = evidence.build_manifest(self.root, ["notes.md", "src/app.py"])
        self.assertEqual(m["schema"], 1)
        self.assertEqual(m["project"]["path"], self.root)
        self.assertEqual([f["path"] for f in m["files"]], ["notes.md", "src/app.py"])
        for entry in m["files"]:
            self.assertEqual(set(entry), {"path", "size", "sha256"})
            self.assertEqual(len(entry["sha256"]), 64)
        self.assertEqual(m["files"][0]["size"], os.path.getsize(os.path.join(self.root, "notes.md")))
        self.assertNotIn("hello", json.dumps(m, ensure_ascii=False))

    def test_hash_matches_reference(self):
        m = evidence.build_manifest(self.root, ["docs/readme.txt"])
        with open(os.path.join(self.root, "docs", "readme.txt"), "rb") as fh:
            expected = hashlib.sha256(fh.read()).hexdigest()
        self.assertEqual(m["files"][0]["sha256"], expected)

    def test_deterministic_and_order_independent(self):
        a = evidence.build_manifest(self.root, ["notes.md", "src/app.py", "docs/readme.txt"])
        b = evidence.build_manifest(self.root, ["docs/readme.txt", "src/app.py", "notes.md"])
        self.assertEqual(a, b)
        self.assertEqual(json.dumps(a, sort_keys=True), json.dumps(b, sort_keys=True))

    def test_duplicate_paths_normalized_once(self):
        m = evidence.build_manifest(self.root, ["notes.md", "./notes.md", "notes.md"])
        self.assertEqual([f["path"] for f in m["files"]], ["notes.md"])

    def test_duplicate_alias_spelling_refused(self):
        with self.assertRaises(evidence.EvidenceError):
            evidence.build_manifest(self.root, ["notes.md", "NOTES.md"])

    def test_traversal_in_duplicate_list_refused(self):
        for rel in ["src/../notes.md", "src/./../notes.md", "a/..", "..", "../x.md"]:
            with self.assertRaises(evidence.EvidenceError, msg=rel):
                evidence.build_manifest(self.root, ["notes.md", rel, "notes.md"])

    def test_backslash_paths_accepted(self):
        m = evidence.build_manifest(self.root, ["src\\app.py"])
        self.assertEqual([f["path"] for f in m["files"]], ["src/app.py"])

    def test_verify_roundtrip(self):
        m = evidence.build_manifest(self.root, ["notes.md", "src/app.py"])
        result = evidence.verify_manifest(self.root, m)
        self.assertTrue(result["ok"])
        self.assertEqual(result["checked"], 2)
        self.assertEqual(result["problems"], [])


class RejectionTests(Base):
    def test_absolute_path_refused(self):
        abs_path = os.path.join(self.root, "notes.md")
        with self.assertRaises(evidence.EvidenceError):
            evidence.build_manifest(self.root, [abs_path])

    def test_traversal_refused(self):
        for bad in ["../notes.md", "src/../../notes.md", "..", "a/../b", "..\\..\\x.md"]:
            with self.assertRaises(evidence.EvidenceError, msg=bad):
                evidence.build_manifest(self.root, [bad])

    def test_alias_and_absolute_forms_refused(self):
        for bad in [
            "notes.md:secret",            # NTFS ADS
            "notes.md::$DATA",
            "C:notes.md",                 # drive-relative
            "C:/notes.md",                # drive-absolute
            "\\\\?\\C:\\notes.md",        # device path
            "\\\\server\\share\\x.md",    # UNC
            "sub/./notes.md ",            # trailing space
            "sub/notes.md.",              # trailing dot
            " sub/notes.md",              # leading space
            "notes\u202emd",              # bidi control
            "notes\x00.md",               # NUL
        ]:
            with self.assertRaises(evidence.EvidenceError, msg=repr(bad)):
                evidence.build_manifest(self.root, [bad])

    def test_reserved_device_names_refused(self):
        for rel in ["con.txt", "aux.md", "sub/nul.json", "COM1.txt", "lpt9.md"]:
            with self.assertRaises(evidence.EvidenceError, msg=rel):
                evidence.build_manifest(self.root, [rel])

    def test_runtime_and_session_extensions_refused(self):
        for rel in ["run.log", "app.env", "state.session", "auth.token", "cfg.ENV.json"]:
            self.write(rel, "x")
            with self.assertRaises(evidence.EvidenceError, msg=rel):
                evidence.build_manifest(self.root, [rel])

    def test_env_variants_refused(self):
        for rel in [".env.json", ".env.local", ".ENV", ".env.development.json", "sub/.env.production"]:
            self.write(rel, "PLACEHOLDER")
            with self.assertRaises(evidence.EvidenceError, msg=rel):
                evidence.build_manifest(self.root, [rel])

    def test_sensitive_directories_refused(self):
        for rel in [
            ".git/config",
            ".model-desk/x.json",
            ".env",
            "sub/.env.local",
            ".SSH/config.md",
            "Secrets/notes.md",
            "private/key.md",
            ".workbuddy/state.json",
            ".codex/config.toml",
            ".aws/credentials.md",
        ]:
            with self.assertRaises(evidence.EvidenceError, msg=rel):
                evidence.build_manifest(self.root, [rel])

    def test_sensitive_names_refused(self):
        for rel in [
            "api_token.txt",
            "credentials.json",
            "user_session.md",
            "server.pem",
            "id_rsa",
            "private_key.txt",
        ]:
            self.write(rel, "x")
            with self.assertRaises(evidence.EvidenceError, msg=rel):
                evidence.build_manifest(self.root, [rel])

    def test_missing_directory_and_unsupported_refused(self):
        self.write("app.exe", b"MZ\x00\x00")
        for rel in ["missing.md", "src", "app.exe", "noext"]:
            with self.assertRaises(evidence.EvidenceError, msg=rel):
                evidence.build_manifest(self.root, [rel])

    def test_binary_refused(self):
        self.write("blob.txt", b"\x00\x01\x02\x00")
        with self.assertRaises(evidence.EvidenceError):
            evidence.build_manifest(self.root, ["blob.txt"])

    def test_size_limit(self):
        self.write("big.txt", "x" * 64)
        with self.assertRaises(evidence.EvidenceError):
            evidence.build_manifest(self.root, ["big.txt"], max_bytes=16)
        # exactly at the limit is allowed
        ok = evidence.build_manifest(self.root, ["big.txt"], max_bytes=64)
        self.assertEqual(ok["files"][0]["size"], 64)

    def test_invalid_arguments(self):
        with self.assertRaises(evidence.EvidenceError):
            evidence.build_manifest(self.root, [])
        with self.assertRaises(evidence.EvidenceError):
            evidence.build_manifest(self.root, ["notes.md"], max_bytes=0)
        with self.assertRaises(evidence.EvidenceError):
            evidence.build_manifest(self.root, ["notes.md"], max_bytes=True)
        with self.assertRaises(evidence.EvidenceError):
            evidence.build_manifest(self.root, [123])
        with self.assertRaises(evidence.EvidenceError):
            evidence.build_manifest(os.path.join(self.root, "nope"), ["notes.md"])

    @unittest.skipUnless(hasattr(os, "symlink"), "symlinks unsupported")
    def test_symlink_escape_refused(self):
        outside = tempfile.TemporaryDirectory()
        self.addCleanup(outside.cleanup)
        target = os.path.join(outside.name, "secret.md")
        with open(target, "w", encoding="utf-8") as fh:
            fh.write("outside\n")
        link = os.path.join(self.root, "link.md")
        try:
            os.symlink(target, link)
        except (OSError, NotImplementedError):
            self.skipTest("cannot create symlink")
        with self.assertRaises(evidence.EvidenceError):
            evidence.build_manifest(self.root, ["link.md"])

    @unittest.skipUnless(hasattr(os, "symlink"), "symlinks unsupported")
    def test_symlink_dir_escape_refused(self):
        outside = tempfile.TemporaryDirectory()
        self.addCleanup(outside.cleanup)
        with open(os.path.join(outside.name, "note.md"), "w", encoding="utf-8") as fh:
            fh.write("outside\n")
        link = os.path.join(self.root, "linked")
        try:
            os.symlink(outside.name, link, target_is_directory=True)
        except (OSError, NotImplementedError):
            self.skipTest("cannot create directory symlink")
        with self.assertRaises(evidence.EvidenceError):
            evidence.build_manifest(self.root, ["linked/note.md"])

    @unittest.skipUnless(hasattr(os, "symlink"), "symlinks unsupported")
    def test_symlink_inside_project_refused(self):
        self.write("real/notes2.md", "text\n")
        link = os.path.join(self.root, "alias")
        try:
            os.symlink(os.path.join(self.root, "real"), link, target_is_directory=True)
        except (OSError, NotImplementedError):
            self.skipTest("cannot create directory symlink")
        with self.assertRaises(evidence.EvidenceError):
            evidence.build_manifest(self.root, ["alias/notes2.md"])

    @unittest.skipUnless(hasattr(os, "symlink"), "symlinks unsupported")
    def test_symlink_to_sensitive_target_refused(self):
        # Link target name is denied; must not be reachable under an alias.
        self.write("sub/secret_notes.md", "text\n")
        link = os.path.join(self.root, "link.md")
        try:
            os.symlink(os.path.join(self.root, "sub", "secret_notes.md"), link)
        except (OSError, NotImplementedError):
            self.skipTest("cannot create file symlink")
        with self.assertRaises(evidence.EvidenceError):
            evidence.build_manifest(self.root, ["link.md"])

    @unittest.skipUnless(hasattr(os, "symlink"), "symlinks unsupported")
    def test_verify_rejects_symlink_entry(self):
        m = evidence.build_manifest(self.root, ["src/app.py"])
        link = os.path.join(self.root, "app_link.py")
        try:
            os.symlink(os.path.join(self.root, "src", "app.py"), link)
        except (OSError, NotImplementedError):
            self.skipTest("cannot create file symlink")
        bad = json.loads(json.dumps(m))
        bad["files"][0]["path"] = "app_link.py"
        result = evidence.verify_manifest(self.root, bad)
        self.assertFalse(result["ok"])
        self.assertIn("symbolic links", result["problems"][0]["reason"])


class VerifyRejectionTests(Base):
    def setUp(self):
        super().setUp()
        self.manifest = evidence.build_manifest(self.root, ["notes.md", "src/app.py"])

    @staticmethod
    def clone(manifest):
        return json.loads(json.dumps(manifest))

    def assertRejected(self, manifest, project=None):
        with self.assertRaises(evidence.EvidenceError):
            evidence.verify_manifest(project or self.root, manifest)

    def test_tampered_hash_detected(self):
        bad = self.clone(self.manifest)
        bad["files"][0]["sha256"] = "0" * 64
        result = evidence.verify_manifest(self.root, bad)
        self.assertFalse(result["ok"])
        self.assertEqual(result["problems"][0]["path"], "notes.md")
        self.assertEqual(result["problems"][0]["reason"], "sha256 mismatch")

    def test_tampered_size_detected(self):
        bad = self.clone(self.manifest)
        bad["files"][1]["size"] += 1
        result = evidence.verify_manifest(self.root, bad)
        self.assertFalse(result["ok"])
        self.assertEqual(result["problems"][0]["path"], "src/app.py")
        self.assertEqual(result["problems"][0]["reason"], "size mismatch")

    def test_modified_file_detected(self):
        m = evidence.build_manifest(self.root, ["notes.md"])
        self.write("notes.md", "changed\n")
        result = evidence.verify_manifest(self.root, m)
        self.assertFalse(result["ok"])
        self.assertIn("mismatch", result["problems"][0]["reason"])

    def test_same_size_modification_detected(self):
        m = evidence.build_manifest(self.root, ["notes.md"])
        replacement = "# notes\nHELLO\n"
        self.assertEqual(len(replacement.encode("utf-8")), m["files"][0]["size"])
        self.write("notes.md", replacement)
        result = evidence.verify_manifest(self.root, m)
        self.assertFalse(result["ok"])
        self.assertEqual(result["problems"][0]["reason"], "sha256 mismatch")

    def test_missing_file_detected(self):
        m = evidence.build_manifest(self.root, ["notes.md"])
        os.remove(os.path.join(self.root, "notes.md"))
        result = evidence.verify_manifest(self.root, m)
        self.assertFalse(result["ok"])
        self.assertIn("does not exist", result["problems"][0]["reason"])

    def test_project_mismatch_rejected(self):
        other = tempfile.TemporaryDirectory()
        self.addCleanup(other.cleanup)
        self.assertRejected(self.manifest, project=os.path.realpath(other.name))

    def test_project_path_tampered_rejected(self):
        bad = self.clone(self.manifest)
        bad["project"]["path"] = "/elsewhere"
        self.assertRejected(bad)

    def test_project_identity_tampered_rejected(self):
        bad = self.clone(self.manifest)
        bad["project"]["dev_ino"] = [0, 0]
        self.assertRejected(bad)

    def test_relative_project_accepted(self):
        cwd = os.getcwd()
        os.chdir(self.root)
        try:
            m = evidence.build_manifest(".", ["notes.md"])
            self.assertEqual(m["project"]["path"], self.root)
            self.assertTrue(evidence.verify_manifest(".", m)["ok"])
        finally:
            os.chdir(cwd)

    def test_schema_mismatch_rejected(self):
        for schema in (2, "1", None, True, 1.0, 1.5, [1]):
            bad = self.clone(self.manifest)
            bad["schema"] = schema
            self.assertRejected(bad)

    def test_valid_schema_int_accepted(self):
        good = self.clone(self.manifest)
        good["schema"] = 1
        self.assertTrue(evidence.verify_manifest(self.root, good)["ok"])

    def test_malformed_project_rejected(self):
        for dev_ino in ([0], [0, 0, 0], [0, False], [False, 0], "00", None, [0, 0.0]):
            bad = self.clone(self.manifest)
            bad["project"]["dev_ino"] = dev_ino
            self.assertRejected(bad)

    def test_alias_duplicate_entry_rejected(self):
        bad = self.clone(self.manifest)
        bad["files"].append(dict(bad["files"][0], path="NOTES.md"))
        bad["files"].sort(key=lambda entry: entry["path"])
        self.assertRejected(bad)

    def test_traversal_and_aliases_rejected_by_verify(self):
        for bad_path in [
            "../notes.md",
            "src/../notes.md",
            "notes.md:ads",
            "con.txt",
            ".env.json",
            "run.log",
            "notes.md.",
        ]:
            bad = self.clone(self.manifest)
            bad["files"][0]["path"] = bad_path
            self.assertRejected(bad)

    def test_malformed_manifests_rejected(self):
        cases = []

        def case():
            b = self.clone(self.manifest)
            cases.append(b)
            return b

        case().pop("files")
        case()["files"] = []
        case()["files"] = ["notes.md"]
        case()["files"][0]["sha256"] = "zz" * 32
        case()["files"][0]["sha256"] = "A" * 64
        case()["files"][0]["sha256"] = "a" * 63
        case()["files"][0]["size"] = -1
        case()["files"][0]["size"] = "10"
        case()["files"][0]["size"] = True
        case()["files"][0]["path"] = "/etc/passwd"
        case()["files"][0]["path"] = "./notes.md"
        case()["files"][0]["path"] = ".git/config"
        case()["files"][0]["path"] = "api_token.md"
        dupe = case()
        dupe["files"].append(dict(dupe["files"][0]))
        case()["files"].reverse()
        case()["unexpected"] = True
        case()["max_bytes"] = 0
        case()["max_bytes"] = True
        cases.extend([[], None, "manifest"])

        for index, bad in enumerate(cases):
            with self.assertRaises(evidence.EvidenceError, msg="case %d" % index):
                evidence.verify_manifest(self.root, bad)

    def test_manifest_has_no_content_fields(self):
        text = json.dumps(self.manifest, ensure_ascii=False)
        self.assertNotIn("content", text)
        self.assertNotIn("hello", text)
        for entry in self.manifest["files"]:
            self.assertEqual(set(entry), {"path", "size", "sha256"})


class BinaryScanTests(Base):
    def test_nul_beyond_first_chunk_refused(self):
        payload = b"a" * (300 * 1024) + b"\x00" + b"b" * 16
        self.write("late_nul.txt", payload)
        with self.assertRaises(evidence.EvidenceError):
            evidence.build_manifest(self.root, ["late_nul.txt"], max_bytes=1024 * 1024)

    def test_control_bytes_beyond_first_chunk_refused(self):
        payload = b"a" * (200 * 1024) + b"\x01" * 64
        self.write("late_ctrl.txt", payload)
        with self.assertRaises(evidence.EvidenceError):
            evidence.build_manifest(self.root, ["late_ctrl.txt"], max_bytes=1024 * 1024)

    def test_plain_text_over_one_chunk_accepted(self):
        payload = "line of text\n" * 20000
        self.write("large.txt", payload)
        m = evidence.build_manifest(self.root, ["large.txt"], max_bytes=1024 * 1024)
        self.assertEqual(m["files"][0]["size"], len(payload.encode("utf-8")))


class CliTests(Base):
    def run_cli(self, *args):
        return subprocess.run(
            [sys.executable, MODULE, *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
        )

    def test_cli_manifest_and_verify(self):
        proc = self.run_cli("manifest", "--project", self.root, "notes.md", "src/app.py")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        data = json.loads(proc.stdout)
        self.assertEqual(data["schema"], 1)
        self.assertEqual(len(data["files"]), 2)

        manifest_path = os.path.join(self.root, "manifest.json")
        with open(manifest_path, "w", encoding="utf-8") as fh:
            json.dump(data, fh)
        proc = self.run_cli("verify", "--project", self.root, manifest_path)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertTrue(json.loads(proc.stdout)["ok"])

    def test_cli_safe_error(self):
        proc = self.run_cli("manifest", "--project", self.root, "../escape.md")
        self.assertEqual(proc.returncode, 2)
        payload = json.loads(proc.stdout)
        self.assertFalse(payload["ok"])
        self.assertIn("traversal", payload["error"])

    def test_cli_sensitive_error_without_content(self):
        self.write("api_token.txt", "SUPER-SECRET-VALUE")
        proc = self.run_cli("manifest", "--project", self.root, "api_token.txt")
        self.assertEqual(proc.returncode, 2)
        self.assertNotIn("SUPER-SECRET-VALUE", proc.stdout)
        self.assertNotIn("Traceback", proc.stdout + proc.stderr)

    def test_cli_missing_manifest_file(self):
        proc = self.run_cli("verify", "--project", self.root, os.path.join(self.root, "nope.json"))
        self.assertEqual(proc.returncode, 2)
        self.assertFalse(json.loads(proc.stdout)["ok"])
        self.assertNotIn("Traceback", proc.stdout + proc.stderr)

    def test_cli_invalid_json_manifest(self):
        manifest_path = os.path.join(self.root, "bad.json")
        with open(manifest_path, "w", encoding="utf-8") as fh:
            fh.write("{not json")
        proc = self.run_cli("verify", "--project", self.root, manifest_path)
        self.assertEqual(proc.returncode, 2)
        self.assertIn("not valid JSON", json.loads(proc.stdout)["error"])

    def test_cli_verify_failure_exit_code(self):
        data = evidence.build_manifest(self.root, ["notes.md"])
        manifest_path = os.path.join(self.root, "m.json")
        with open(manifest_path, "w", encoding="utf-8") as fh:
            json.dump(data, fh)
        self.write("notes.md", "different\n")
        proc = self.run_cli("verify", "--project", self.root, manifest_path)
        self.assertEqual(proc.returncode, 2)
        self.assertFalse(json.loads(proc.stdout)["ok"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
