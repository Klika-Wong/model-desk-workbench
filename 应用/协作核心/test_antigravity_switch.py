"""Tests for antigravity_switch.py -- temp-directory, no network, no app.

Coverage targets:
  1. Valid paused checkpoint -> plan status/manual flags/steps
  2. Accepted checkpoint accepted; full identity echoed
  3. Cancelled checkpoint refused
  4. Missing / wrong / incomplete identity refused
  5. Same model refused
  6. Unknown state, malformed pause metadata, non-JSON, oversize refused
  7. No side effects: checkpoint bytes, sha, directory listing unchanged
  8. Path guards: outside project, protected dirs, symlink/junction components
  9. Plan is JSON-serialisable; identity + hash derived from the same bytes
 10. Argument validation (empty fields); no leaked file handles
"""

from __future__ import annotations

import gc
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import warnings

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

from antigravity_switch import (  # noqa: E402
    MAX_CHECKPOINT_BYTES,
    SwitchPlanError,
    prepare_switch,
)


def _read_bytes(path):
    """Read a file without relying on ref-count cleanup."""
    with open(path, "rb") as fh:
        return fh.read()


def _sha256(path):
    return hashlib.sha256(_read_bytes(path)).hexdigest()


def _ckpt(project, state="running", pause=None, task_id="abc123"):
    return {
        "task_id": task_id,
        "identity": {"project": project, "goal": "g", "stage": "s", "task": "t"},
        "state": state,
        "revision": 1,
        "created_at": 0.0,
        "updated_at": 0.0,
        "history": [],
        "artifacts": {},
        "pause_record": pause,
    }


def _pause(actor="a1"):
    return {
        "actor": actor,
        "timestamp": 0.0,
        "completed": ["x"],
        "uncompleted": ["y"],
        "reason": "r",
        "next_steps": ["n"],
        "artifacts": {},
    }


_PAUSED = ("planned", "running", "review", "blocked")


class _Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.project = os.path.join(self.tmp, "proj")
        os.makedirs(self.project)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _write(self, name, data, directory=None):
        path = os.path.join(directory or self.project, name)
        with open(path, "w", encoding="utf-8") as fh:
            if isinstance(data, str):
                fh.write(data)
            else:
                json.dump(data, fh)
        return path

    def _call(self, ckpt, project=None, cur="modelA", tgt="modelB", reason="need vision"):
        return prepare_switch(
            project if project is not None else self.project,
            cur, tgt, reason, ckpt,
        )


class TestPlanShape(_Base):
    def test_paused_plan(self):
        path = self._write("task.json", _ckpt(self.project, pause=_pause()))
        plan = self._call(path)
        self.assertEqual(plan["status"], "manual_switch_required")
        self.assertIs(plan["automatic"], False)
        self.assertEqual(plan["host"], "antigravity")
        self.assertIs(plan["completes_switch"], False)
        self.assertEqual(plan["identity"]["project"], self.project)
        self.assertEqual(plan["identity"]["task_id"], "abc123")
        self.assertEqual(plan["identity"]["goal"], "g")
        self.assertEqual(plan["identity"]["stage"], "s")
        self.assertEqual(plan["identity"]["task"], "t")
        self.assertEqual(plan["identity"]["revision"], 1)
        self.assertEqual(plan["identity"]["checkpoint_state"], "paused")
        self.assertEqual(plan["models"]["current"], "modelA")
        self.assertEqual(plan["models"]["target"], "modelB")
        self.assertEqual(plan["models"]["availability_evidence"], "unknown")
        self.assertEqual(plan["checkpoint"]["relative_path"], "task.json")
        self.assertEqual(plan["checkpoint"]["sha256"], _sha256(path))
        self.assertEqual(plan["checkpoint"]["byte_length"], len(_read_bytes(path)))
        self.assertEqual(len(plan["steps"]), 4)
        self.assertIn("保存", plan["steps"][0])
        self.assertIn("观察", plan["steps"][3])
        self.assertIn("确认", plan["steps"][3])

    def test_accepted_plan(self):
        path = self._write("task.json", _ckpt(self.project, state="accepted"))
        plan = self._call(path)
        self.assertEqual(plan["identity"]["checkpoint_state"], "accepted")

    def test_accepted_returns_full_identity(self):
        path = self._write("task.json", _ckpt(self.project, state="accepted"))
        plan = self._call(path)
        for key, expected in (
            ("task_id", "abc123"), ("goal", "g"), ("stage", "s"),
            ("task", "t"), ("revision", 1),
        ):
            self.assertEqual(plan["identity"][key], expected)

    def test_every_paused_state(self):
        for state in _PAUSED:
            with self.subTest(state=state):
                path = self._write("task.json", _ckpt(self.project, state=state,
                                                     pause=_pause()))
                plan = self._call(path)
                self.assertEqual(plan["identity"]["checkpoint_state"], "paused")

    def test_json_serialisable(self):
        path = self._write("task.json", _ckpt(self.project, pause=_pause()))
        plan = self._call(path)
        roundtrip = json.loads(json.dumps(plan))
        self.assertEqual(roundtrip, plan)

    def test_nested_relative_path(self):
        sub = os.path.join(self.project, "cps")
        os.makedirs(sub)
        path = self._write("c.json", _ckpt(self.project, pause=_pause()), sub)
        plan = self._call(path)
        self.assertEqual(plan["checkpoint"]["relative_path"], "cps/c.json")

    def test_unicode_identity_and_hash_from_same_bytes(self):
        path = self._write("task.json", _ckpt(self.project, pause=_pause()))
        plan = self._call(path)
        self.assertEqual(plan["checkpoint"]["sha256"],
                         hashlib.sha256(_read_bytes(path)).hexdigest())


class TestStateAndPauseRefusals(_Base):
    def _refuse(self, record):
        path = self._write("task.json", record)
        with self.assertRaises(SwitchPlanError):
            self._call(path)

    def test_cancelled(self):
        self._refuse(_ckpt(self.project, state="cancelled", pause=_pause()))

    def test_running_without_pause(self):
        self._refuse(_ckpt(self.project, state="running"))

    def test_planned_without_pause(self):
        self._refuse(_ckpt(self.project, state="planned"))

    def test_unknown_state_without_pauser(self):
        self._refuse(_ckpt(self.project, state="paused"))

    def test_unknown_state_with_pause(self):
        self._refuse(_ckpt(self.project, state="paused", pause=_pause()))

    def test_case_variant_state(self):
        self._refuse(_ckpt(self.project, state="Accepted", pause=_pause()))

    def test_pause_record_false(self):
        self._refuse(_ckpt(self.project, state="running", pause=False))

    def test_pause_record_zero(self):
        self._refuse(_ckpt(self.project, state="running", pause=0))

    def test_pause_record_empty_string(self):
        self._refuse(_ckpt(self.project, state="running", pause=""))

    def test_pause_record_empty_dict(self):
        self._refuse(_ckpt(self.project, state="running", pause={}))

    def test_pause_record_list(self):
        self._refuse(_ckpt(self.project, state="running", pause=[]))

    def test_pause_record_missing_key(self):
        for key in ("actor", "reason", "completed", "uncompleted",
                    "next_steps", "artifacts"):
            with self.subTest(key=key):
                record = _pause()
                del record[key]
                self._refuse(_ckpt(self.project, state="running", pause=record))

    def test_pause_record_blank_actor(self):
        record = _pause()
        record["actor"] = "   "
        self._refuse(_ckpt(self.project, state="running", pause=record))

    def test_pause_record_empty_list(self):
        record = _pause()
        record["completed"] = []
        self._refuse(_ckpt(self.project, state="running", pause=record))

    def test_pause_record_non_str_item(self):
        record = _pause()
        record["next_steps"] = [1]
        self._refuse(_ckpt(self.project, state="running", pause=record))

    def test_accepted_with_malformed_pause(self):
        self._refuse(_ckpt(self.project, state="accepted", pause="stale"))

    def test_pause_record_key_absent(self):
        record = _ckpt(self.project, state="running")
        del record["pause_record"]
        self._refuse(record)


class TestIdentityRefusals(_Base):
    def _refuse_identity(self, mutate):
        record = _ckpt(self.project, pause=_pause())
        mutate(record)
        path = self._write("task.json", record)
        with self.assertRaises(SwitchPlanError):
            self._call(path)

    def test_wrong_project_identity(self):
        self._refuse_identity(
            lambda r: r["identity"].__setitem__("project", "/elsewhere"))

    def test_blank_project_identity(self):
        self._refuse_identity(lambda r: r["identity"].__setitem__("project", " "))

    def test_missing_identity(self):
        self._refuse_identity(lambda r: r.pop("identity"))

    def test_identity_not_object(self):
        self._refuse_identity(lambda r: r.__setitem__("identity", ["p"]))

    def test_identity_missing_key(self):
        for key in ("project", "goal", "stage", "task"):
            with self.subTest(key=key):
                self._refuse_identity(lambda r, k=key: r["identity"].pop(k))

    def test_identity_blank_value(self):
        for key in ("goal", "stage", "task"):
            with self.subTest(key=key):
                self._refuse_identity(lambda r, k=key: r["identity"].__setitem__(k, "  "))

    def test_identity_non_string_value(self):
        self._refuse_identity(lambda r: r["identity"].__setitem__("task", 5))

    def test_missing_task_id(self):
        self._refuse_identity(lambda r: r.pop("task_id"))

    def test_blank_task_id(self):
        self._refuse_identity(lambda r: r.__setitem__("task_id", " "))

    def test_non_string_task_id(self):
        self._refuse_identity(lambda r: r.__setitem__("task_id", 12))

    def test_missing_revision(self):
        self._refuse_identity(lambda r: r.pop("revision"))

    def test_negative_revision(self):
        self._refuse_identity(lambda r: r.__setitem__("revision", -1))

    def test_bool_revision(self):
        self._refuse_identity(lambda r: r.__setitem__("revision", True))

    def test_string_revision(self):
        self._refuse_identity(lambda r: r.__setitem__("revision", "1"))

    def test_missing_state(self):
        self._refuse_identity(lambda r: r.pop("state"))

    def test_blank_state(self):
        self._refuse_identity(lambda r: r.__setitem__("state", " "))


class TestRefusals(_Base):
    def test_same_model(self):
        path = self._write("task.json", _ckpt(self.project, pause=_pause()))
        with self.assertRaises(SwitchPlanError):
            self._call(path, cur="m", tgt="m")

    def test_missing_checkpoint(self):
        with self.assertRaises(SwitchPlanError):
            self._call(os.path.join(self.project, "nope.json"))

    def test_wrong_project_identity(self):
        path = self._write("task.json",
                           _ckpt(os.path.join(self.tmp, "other"), pause=_pause()))
        with self.assertRaises(SwitchPlanError):
            self._call(path)

    def test_missing_project_dir(self):
        path = self._write("task.json", _ckpt(self.project, pause=_pause()))
        with self.assertRaises(SwitchPlanError):
            self._call(path, project=os.path.join(self.tmp, "ghost"))

    def test_relative_project(self):
        path = self._write("task.json", _ckpt(self.project, pause=_pause()))
        with self.assertRaises(SwitchPlanError):
            self._call(path, project="proj")

    def test_checkpoint_outside_project(self):
        other = os.path.join(self.tmp, "outside")
        os.makedirs(other)
        path = self._write("task.json", _ckpt(self.project, pause=_pause()), other)
        with self.assertRaises(SwitchPlanError):
            self._call(path)

    def test_relative_checkpoint(self):
        path = self._write("task.json", _ckpt(self.project, pause=_pause()))
        with self.assertRaises(SwitchPlanError):
            self._call(os.path.basename(path))

    def test_non_json(self):
        path = self._write("task.json", "{not json")
        with self.assertRaises(SwitchPlanError):
            self._call(path)

    def test_non_utf8(self):
        path = os.path.join(self.project, "bad.json")
        with open(path, "wb") as fh:
            fh.write(b"\xff\xfe{}")
        with self.assertRaises(SwitchPlanError):
            self._call(path)

    def test_non_object_json(self):
        path = self._write("task.json", "[1,2,3]")
        with self.assertRaises(SwitchPlanError):
            self._call(path)

    def test_empty_file(self):
        path = self._write("task.json", "")
        with self.assertRaises(SwitchPlanError):
            self._call(path)

    def test_oversize(self):
        path = os.path.join(self.project, "big.json")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(" " * (MAX_CHECKPOINT_BYTES + 10))
        with self.assertRaises(SwitchPlanError):
            self._call(path)

    def test_exactly_at_limit_is_accepted(self):
        record = json.dumps(_ckpt(self.project, pause=_pause()))
        pad = MAX_CHECKPOINT_BYTES - len(record)
        self.assertGreaterEqual(pad, 0)
        blob = record[:-1] + " " * pad + "}"
        self.assertEqual(len(blob.encode()), MAX_CHECKPOINT_BYTES)
        path = self._write("task.json", blob)
        plan = self._call(path)
        self.assertEqual(plan["checkpoint"]["sha256"],
                         hashlib.sha256(blob.encode()).hexdigest())

    def test_empty_args(self):
        path = self._write("task.json", _ckpt(self.project, pause=_pause()))
        for kwargs in (
            {"cur": ""}, {"tgt": "  "}, {"reason": ""},
            {"cur": None}, {"tgt": 1},
        ):
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(SwitchPlanError):
                    self._call(path, **kwargs)

    def test_empty_project_arg(self):
        path = self._write("task.json", _ckpt(self.project, pause=_pause()))
        for project in ("", "   ", None):
            with self.subTest(project=project):
                with self.assertRaises(SwitchPlanError):
                    prepare_switch(project, "a", "b", "r", path)


class TestLinkRefusals(_Base):
    def _try_symlink(self, target, link):
        try:
            os.symlink(target, link)
        except (OSError, NotImplementedError):
            self.skipTest("symlink requires privileges on this platform")

    def test_symlink_checkpoint(self):
        target = self._write("real.json", _ckpt(self.project, pause=_pause()))
        link = os.path.join(self.project, "link.json")
        self._try_symlink(target, link)
        with self.assertRaises(SwitchPlanError):
            self._call(link)

    def test_symlink_parent_component(self):
        real_dir = os.path.join(self.project, "real")
        os.makedirs(real_dir)
        path = self._write("c.json", _ckpt(self.project, pause=_pause()), real_dir)
        link_dir = os.path.join(self.project, "linkdir")
        self._try_symlink(real_dir, link_dir)
        with self.assertRaises(SwitchPlanError):
            self._call(os.path.join(link_dir, "c.json"))

    def test_symlinked_project(self):
        link = os.path.join(self.tmp, "projlink")
        self._try_symlink(self.project, link)
        path = self._write("task.json", _ckpt(link, pause=_pause()))
        with self.assertRaises(SwitchPlanError):
            self._call(path, project=link)

    @unittest.skipUnless(os.name == "nt", "junctions are Windows-only")
    def test_junction_parent_component(self):
        real_dir = os.path.join(self.project, "realdir")
        os.makedirs(real_dir)
        self._write("c.json", _ckpt(self.project, pause=_pause()), real_dir)
        junction = os.path.join(self.project, "junc")
        linked = subprocess.run(
            ["cmd", "/c", "mklink", "/J", junction, real_dir],
            capture_output=True, text=True,
        )
        if linked.returncode != 0:
            self.skipTest("cannot create junction: %s"
                          % (linked.stderr or linked.stdout))
        # A junction is reached, not followed, by the guard: refuse.
        with self.assertRaises(SwitchPlanError):
            self._call(os.path.join(junction, "c.json"))


class TestProtectedPathGuard(_Base):
    def _write_hidden(self, hidden_name):
        hidden = os.path.join(self.project, hidden_name)
        os.makedirs(hidden)
        path = os.path.join(hidden, "c.json")
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(_ckpt(self.project, pause=_pause()), fh)
        return hidden, path

    def test_checkpoint_under_model_desk(self):
        _hidden, path = self._write_hidden(".model-desk")
        with self.assertRaises(SwitchPlanError):
            self._call(path)

    def test_checkpoint_under_git(self):
        _hidden, path = self._write_hidden(".git")
        with self.assertRaises(SwitchPlanError):
            self._call(path)

    def test_project_under_model_desk(self):
        md = os.path.join(self.tmp, ".model-desk")
        os.makedirs(md)
        path = os.path.join(md, "c.json")
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(_ckpt(md, pause=_pause()), fh)
        with self.assertRaises(SwitchPlanError):
            self._call(path, project=md)


class TestNoSideEffects(_Base):
    def test_readonly(self):
        path = self._write("task.json", _ckpt(self.project, pause=_pause()))
        before_sha = _sha256(path)
        before_bytes = _read_bytes(path)
        before_list = sorted(os.listdir(self.project))
        self._call(path)
        self.assertEqual(_sha256(path), before_sha)
        self.assertEqual(_read_bytes(path), before_bytes)
        self.assertEqual(sorted(os.listdir(self.project)), before_list)

    def test_refusal_has_no_side_effects(self):
        path = self._write("task.json", _ckpt(self.project, state="cancelled",
                                              pause=_pause()))
        before = _sha256(path)
        before_list = sorted(os.listdir(self.project))
        with self.assertRaises(SwitchPlanError):
            self._call(path)
        self.assertEqual(_sha256(path), before)
        self.assertEqual(sorted(os.listdir(self.project)), before_list)

    def test_plan_is_new_object_each_call(self):
        path = self._write("task.json", _ckpt(self.project, pause=_pause()))
        p1 = self._call(path)
        p1["steps"].append("mutated")
        p2 = self._call(path)
        self.assertNotIn("mutated", p2["steps"])

    def test_no_temp_files_created(self):
        path = self._write("task.json", _ckpt(self.project, pause=_pause()))
        before = sorted(os.listdir(self.tmp))
        self._call(path)
        self.assertEqual(sorted(os.listdir(self.tmp)), before)

    def test_no_leaked_file_handles(self):
        path = self._write("task.json", _ckpt(self.project, pause=_pause()))
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always", ResourceWarning)
            self._call(path)
            gc.collect()
        resource = [str(w.message) for w in caught
                    if issubclass(w.category, ResourceWarning)]
        self.assertEqual(resource, [])

    def test_checkpoint_unlocked_after_call(self):
        """A leaked handle would keep the file unrenamable on Windows."""
        path = self._write("task.json", _ckpt(self.project, pause=_pause()))
        self._call(path)
        moved = os.path.join(self.project, "moved.json")
        try:
            os.replace(path, moved)
        except OSError as exc:  # pragma: no cover -- only on a leak
            self.fail("checkpoint handle still open: %s" % exc)
        self.assertTrue(os.path.isfile(moved))


if __name__ == "__main__":
    unittest.main()
