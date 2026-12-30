"""Synthetic ownership, pressure and cache tests, plus a short Windows smoke test."""
from concurrent.futures import ThreadPoolExecutor
import gc
import os
import subprocess
import sys
import unittest
import weakref

from workbench_resources import ResourceMonitor


class Probe:
    def __init__(self):
        self.now = 0
        self.total, self.free = 16384, 8192
        self.memory_reads = self.tree_reads = 0
        self.inventory = {1: [(2, "qt_other"), (3, "qt_other"), (4, "other"), (6, "other")],
                          4: [(5, "other")], 9: [(10, "executors")]}
        self.versions = {}
        self.denied, self.visits = set(), []

    def physical(self):
        self.memory_reads += 1
        if not self.total:
            raise OSError("no status")
        return self.total, self.free

    def children(self):
        self.tree_reads += 1
        if self.inventory is None:
            raise OSError("not available")
        return 100, self.inventory

    def process(self, pid):
        self.visits.append(pid)
        if pid in self.denied:
            raise PermissionError("access denied")
        return self.versions.get(pid, pid + 10), pid << 20, 2 * pid << 20


@unittest.skipUnless(sys.platform == "darwin", "macOS")
class MacResources(unittest.TestCase):
    def test_sample_synthetic_child_without_exposing_process_metadata(self):
        with subprocess.Popen([sys.executable, "-I", "-c", "import sys;sys.stdin.readline()"],
                              stdin=subprocess.PIPE) as child:
            try:
                row = ResourceMonitor(executor_pids=[child.pid]).snapshot()
                self.assertGreater(row["total_mb"], 0)
                self.assertGreater(row["tree_mb"], 0)
                self.assertEqual(row["groups"]["executors"]["count"], 1)
                self.assertGreater(row["groups"]["executors"]["working_set_mb"], 0)
                self.assertTrue(row["partial"])
                self.assertIsNone(row["private_mb"])
                self.assertTrue(all(group["private_mb"] is None for group in row["groups"].values()))
            finally:
                child.stdin.close()

    def test_policy_reads_only_system_memory_and_keeps_last_profile_on_failure(self):
        from unittest.mock import patch
        from types import SimpleNamespace
        now = [0]
        monitor = ResourceMonitor(_clock=lambda: now[0])
        low = SimpleNamespace(total=16 << 30, available=512 << 20)
        with patch("psutil.virtual_memory", side_effect=[low, OSError()]), patch("psutil.Process") as process:
            self.assertEqual(monitor.policy()["pressure"], "critical")
            now[0] = 11
            policy = monitor.policy()
            self.assertEqual(policy["pressure"], "unknown")
            self.assertEqual(policy["profile"], "constrained")
            process.assert_not_called()

    def test_machine_readings_use_sample_deltas(self):
        from collections import namedtuple
        from unittest.mock import patch
        from types import SimpleNamespace
        import machine_status
        cpu = namedtuple("cpu", "user system idle")
        sample = SimpleNamespace(total=16 << 30, available=3 << 30)
        with patch("machine_status._previous", None), patch("machine_status._sample", None), \
                patch("machine_status._sample_time", 0), patch("network_monitor.snapshot", return_value={}), \
                patch("psutil.virtual_memory", return_value=sample), \
                patch("psutil.cpu_times", side_effect=[cpu(1, 2, 3), cpu(2, 3, 9)]):
            first = machine_status.resources()
            self.assertIsNone(first["cpu_percent"])
            self.assertEqual(first["memory_used"], 13 << 30)
            machine_status._sample_time -= 2
            self.assertEqual(machine_status.resources()["cpu_percent"], 25.0)


class Resources(unittest.TestCase):
    def setUp(self):
        self.probe = Probe()
        self.monitor = ResourceMonitor(1, renderer_pids=[2, 10], executor_pids=[4, 9],
                                       _clock=lambda: self.probe.now, _probe=self.probe)

    def test_reads_only_bound_tree_and_never_exposes_process_metadata(self):
        data = self.monitor.snapshot()
        self.assertEqual(set(self.probe.visits), {1, 2, 3, 4, 5, 6})
        self.assertEqual((data["process_count"], data["tree_mb"], data["private_mb"]), (6, 21, 42))
        self.assertFalse(data["partial"])
        for group, count, size in (("host", 1, 1), ("renderer", 1, 2), ("qt_other", 1, 3),
                                   ("executors", 2, 9), ("other", 1, 6)):
            self.assertEqual(data["groups"][group], {"count": count, "working_set_mb": size,
                                                     "private_mb": size * 2})
        self.assertEqual(set(data), {"process_count", "tree_mb", "private_mb", "groups", "partial",
                                     "sampled_at", "unreadable_count", "pressure", "available_mb",
                                     "total_mb", "used_percent", "profile", "poll_multiplier",
                                     "sample_interval_ms"})

    def test_unbound_qt_is_not_assumed_to_be_a_renderer(self):
        self.monitor.set_renderer_pids([0, None, 4, 10])
        self.monitor.set_executor_pids([])
        self.probe.inventory[1].append((7, "other"))
        groups = self.monitor.snapshot()["groups"]
        self.assertEqual(groups["renderer"]["count"], 0)
        self.assertEqual(groups["qt_other"]["count"], 2)
        self.assertEqual(groups["executors"]["count"], 0)
        self.assertEqual(groups["other"]["count"], 4)

    def test_concurrent_cache_and_result_isolation(self):
        with ThreadPoolExecutor(max_workers=8) as pool:
            samples = list(pool.map(lambda _: self.monitor.snapshot(), range(32)))
        samples[0]["groups"]["host"]["count"] = 99
        self.assertEqual(self.monitor.snapshot()["groups"]["host"]["count"], 1)
        self.assertEqual((self.probe.memory_reads, self.probe.tree_reads), (1, 1))

    def test_only_new_samples_advance_recovery(self):
        def check(t, free, pressure, profile, interval, multiplier):
            self.probe.now, self.probe.free = t, free
            self.assertEqual(self.monitor.policy(), dict(profile=profile, pressure=pressure,
                             sample_interval_ms=interval, poll_multiplier=multiplier))
        check(0, 8192, "normal", "balanced", 3000, 1)
        check(3, 3000, "elevated", "economy", 5000, 2)
        check(8, 1800, "high", "constrained", 10000, 4)
        check(18, 640, "critical", "constrained", 10000, 4)
        check(28, 1100, "critical", "constrained", 10000, 4)
        check(38, 8100, "critical", "constrained", 10000, 4)
        self.assertEqual(self.probe.tree_reads, 0)
        for _ in range(20):
            self.assertEqual(self.monitor.snapshot()["profile"], "constrained")
        check(47, 8100, "critical", "constrained", 10000, 4)
        check(48, 8100, "normal", "balanced", 3000, 1)
        self.assertEqual((self.probe.memory_reads, self.probe.tree_reads), (7, 1))

    def test_small_machine_and_missing_stats(self):
        self.probe.total = 8192
        self.assertEqual(self.monitor.policy()["profile"], "economy")
        self.probe.now, self.probe.free = 5, 768
        self.assertEqual(self.monitor.policy()["profile"], "constrained")
        self.probe.now, self.probe.total = 15, None
        self.probe.inventory = None
        row = self.monitor.snapshot()
        self.assertTrue(row["partial"])
        self.assertEqual((row["pressure"], row["profile"]), ("unknown", "constrained"))
        self.assertIsNone(row["total_mb"])
        self.assertEqual(row["process_count"], 1)

    def test_pid_reuse_exit_and_unreadable_ancestry(self):
        self.probe.versions = {2: 5, 3: 101}
        self.probe.denied.add(4)
        self.probe.inventory[6] = [(1, "other")]
        row = self.monitor.snapshot()
        self.assertTrue(row["partial"])
        self.assertEqual((row["process_count"], row["unreadable_count"]), (2, 3))
        self.assertNotIn(5, self.probe.visits)
        self.probe.now, self.probe.versions[1] = 10, 20
        self.assertEqual(self.monitor.snapshot()["process_count"], 0)

    @unittest.skipUnless(os.name == "nt", "Windows only")
    def test_managed_launcher_is_bound_only_while_live(self):
        from task_process import TaskProcess, live_executor_pids

        command = [sys.executable, "-B", "-I", "-c", "import sys;print('ready',flush=True);sys.stdin.readline()"]
        options = dict(stdin=subprocess.PIPE, stdout=subprocess.PIPE, creationflags=subprocess.CREATE_NO_WINDOW)
        with subprocess.Popen(command, **options) as helper, TaskProcess(command, **options) as cli:
            owner = weakref.ref(cli)
            try:
                self.assertEqual(helper.stdout.readline().strip(), b"ready")
                self.assertEqual(cli.stdout.readline().strip(), b"ready")
                roots = live_executor_pids()
                self.assertIn(cli.pid, roots)
                self.assertNotIn(helper.pid, roots)
                groups = ResourceMonitor(executor_pids=roots).snapshot()["groups"]
                self.assertGreaterEqual(groups["executors"]["count"], 1)
                self.assertGreaterEqual(groups["other"]["count"], 1)
            finally:
                cli.stdin.close()
                helper.stdin.close()
        self.assertNotIn(cli.pid, live_executor_pids())
        cli._reaper.join(5)
        del cli
        gc.collect()
        self.assertIsNone(owner())

    @unittest.skipUnless(os.name == "nt", "Windows only")
    def test_windows_child_accounting(self):
        with subprocess.Popen([sys.executable, "-B", "-I", "-c", "import sys;print('ready',flush=True);sys.stdin.readline()"],
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE, creationflags=subprocess.CREATE_NO_WINDOW) as child:
            try:
                # Wait for the interpreter, not just the Windows venv launcher.
                self.assertEqual(child.stdout.readline().strip(), b"ready")
                data = ResourceMonitor(executor_pids=[child.pid]).snapshot()
            finally:
                child.stdin.close()
        self.assertGreater(data["total_mb"], 0)
        self.assertGreater(data["groups"]["host"]["working_set_mb"], 0)
        self.assertGreaterEqual(data["groups"]["executors"]["count"], 1)
        self.assertGreater(data["groups"]["executors"]["private_mb"], 0)
