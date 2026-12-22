#!/usr/bin/env python3
"""Stress mode of scripts/resumable_nextest.py (make test-stress)."""

import contextlib
import importlib.util
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))


def load(name):
    spec = importlib.util.spec_from_file_location(name, HERE / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


stress = load("nextest_stress")
gate = load("resumable_nextest")

# Captured from cargo-nextest 0.9.143 on a scratch crate (--stress-count 3
# --failure-output immediate), plus a TIMEOUT and progress-only lines.
OUTPUT = """\
 Stress test iteration 1/3 (00:00:00 elapsed so far, 3 iterations remaining)
        PASS [   0.002s] [1/3] (1/2) probe stable
        FAIL [   0.002s] [1/3] (2/2) probe flaky
  stderr ───

    thread 'flaky' (1588021) panicked at src/lib.rs:1:121:
    unlucky 714882060
    thread 'flaky' (1588021) panicked at src/other.rs:9:1:
    second panic is not the location

 Stress test [   0.003s] iteration 1/3: 2 tests run: 1 passed, 1 failed, 0 skipped
 Stress test iteration 2/3 (00:00:00 elapsed so far, 2 iterations remaining)
        SLOW [> 60.000s] [2/3] (1/2) probe stable
        PASS [  61.002s] [2/3] (1/2) probe stable
     TIMEOUT [ 120.000s] [2/3] (2/2) probe flaky
 Stress test iteration 3/3 (00:00:00 elapsed so far, 1 iteration remaining)
        PASS [   0.002s] [3/3] (1/2) probe flaky
        FAIL [   0.002s] [3/3] (2/2) probe stable
  stderr ───
    thread 'stable' (77) panicked at src/lib.rs:1:121:
    boom
     Summary [   0.017s] 3/3 stress run iterations: 0 passed, 3 failed
        FAIL [   0.002s] [1/3] (2/2) probe flaky
     TIMEOUT [ 120.000s] [2/3] (2/2) probe flaky
        FAIL [   0.002s] [3/3] (2/2) probe stable
"""


def listing(**tests):
    """A `cargo nextest list --message-format json` listing of one suite."""
    return json.dumps({"rust-suites": {"probe": {
        "binary-id": "probe", "package-name": "probe", "binary-name": "probe",
        "testcases": tests}}})


MATCHED = {"ignored": False, "filter-match": {"status": "matches"}}
UNMATCHED = {"ignored": False, "filter-match": {"status": "mismatch", "reason": "expression"}}
IGNORED = {"ignored": True, "filter-match": {"status": "mismatch", "reason": "ignored"}}
ONE_TEST = listing(one=MATCHED, other=UNMATCHED)


def stress_tally(text):
    result = stress.StressTally()
    for line in text.splitlines(keepends=True):
        result.feed(line)
    return result


def tally(text):
    return stress_tally(text).counts()


class TallyTests(unittest.TestCase):
    def test_counts_runs_once_and_groups_failures_by_first_panic_location(self):
        counts = tally(OUTPUT)
        self.assertEqual(counts["iterations"], 3)
        self.assertEqual(counts["total_iterations"], 3)
        self.assertEqual(counts["failed_iterations"], 3)
        self.assertEqual(counts["tests"], 2)
        self.assertEqual(counts["passed"], 3)
        self.assertEqual(counts["failed"], 3, "the repeated summary block must not double count")
        self.assertEqual(counts["failures"], {"src/lib.rs:1": 2, "TIMEOUT": 1})

    def test_counts_runs_and_failures_per_test(self):
        # make flake-triage gives a verdict per test from these counts.
        self.assertEqual(tally(OUTPUT)["by_test"], {
            "probe flaky": {"runs": 3, "failed": 2},
            "probe stable": {"runs": 3, "failed": 1},
        })

    def test_summary_line_names_iterations_counts_and_locations(self):
        line = stress.summary_line("test-stress", tally(OUTPUT), "LOAD=1 (4 cpu + fsync)")
        self.assertEqual(
            line,
            "[test-stress] stress: 3/3 iterations (3 failed), 2 tests, LOAD=1 (4 cpu + fsync): "
            "3 passed, 3 failed; failures: src/lib.rs:1 ×2, TIMEOUT ×1")

    def test_clean_run_has_no_failure_clause(self):
        text = "".join(f"        PASS [   0.002s] [{i}/2] (1/1) probe one\n" for i in (1, 2))
        self.assertEqual(stress.summary_line("s", tally(text), "LOAD=0"),
                         "[s] stress: 2/2 iterations (0 failed), 1 test, LOAD=0: 2 passed, 0 failed")

    def test_every_nextest_final_status_is_classified(self):
        statuses = {"PASS": True, "LEAK": True, "TIMEOUT-PASS": True, "TMPASS": True,
                    "FAIL": False, "FAIL + LEAK": False, "LEAK-FAIL": False, "LKFAIL": False,
                    "XFAIL": False, "TIMEOUT": False, "ABORT": False, "SIGSEGV": False}
        text = "".join(f"  {status} [   0.002s] [{i}/{len(statuses)}] (1/1) probe one\n"
                       for i, status in enumerate(statuses, 1))
        text += "        SLOW [> 60.000s] [1/12] (1/1) probe one\n TERMINATING [> 90.000s] [9/12] (1/1) probe one\n"
        counts = tally(text)
        self.assertEqual((counts["iterations"], counts["passed"], counts["failed"]), (12, 4, 8))
        self.assertEqual(sum(counts["failures"].values()), 8)
        self.assertIn("FAIL + LEAK", counts["failures"])

    def test_disagreement_with_nextest_summary_is_flagged(self):
        self.assertEqual(tally(OUTPUT)["nextest_summary"], [3, 3])
        self.assertNotIn("WARNING", stress.summary_line("s", tally(OUTPUT), "LOAD=0"))
        # A status line the parser cannot read (here: a future format) must not
        # silently shrink the counts.
        drifted = tally("        PASS [   0.002s] [1/2] (1/1) probe one\n"
                        "        FAIL <0.002s> {2/2} probe one\n"
                        "     Summary [   0.017s] 2/2 stress run iterations: 1 passed, 1 failed\n")
        self.assertIn("WARNING: nextest reported 2 iterations with 1 failed",
                      stress.summary_line("s", drifted, "LOAD=0"))

    def test_runs_killed_by_an_early_stop_are_not_counted(self):
        result = stress_tally("        FAIL [   0.002s] [1/3] (1/2) probe flaky\n"
                              "        PASS [   0.002s] [1/3] (2/2) probe stable\n")
        self.assertEqual(result.failed, 1)
        result.cut()
        for line in ("  Cancelling due to signal: 3 tests still running\n",
                     "     SIGTERM [   1.092s] [2/3] (1/2) probe flaky\n",
                     "        PASS [   0.400s] [2/3] (2/2) probe stable\n",
                     # A real result read after the cut (buffered, or finished during the drain) still counts.
                     "        FAIL [   0.002s] [3/3] (2/2) probe stable\n",
                     "     SIGKILL [   9.000s] [3/3] (1/2) probe flaky\n",
                     "     Summary [   4.135s] 3/3 stress run iterations: 1 passed; cancelled due to signal\n",
                     "        FAIL [   0.002s] [1/3] (1/2) probe flaky\n",
                     "     SIGTERM [   1.092s] [2/3] (1/2) probe flaky\n"):
            result.feed(line)
        counts = result.counts()
        self.assertEqual((counts["passed"], counts["failed"], counts["iterations"]), (2, 2, 3))
        self.assertEqual(result.cancelled, {(2, "probe", "flaky"), (3, "probe", "flaky")})
        stopped = stress.summary_line("s", counts, "LOAD=0", 0, stopped="MAX_FAILS=1 reached")
        self.assertIn("; stopped early: MAX_FAILS=1 reached", stopped)
        self.assertNotIn("WARNING", stopped, "nextest's own totals include the cancelled iteration")

    def test_unfinished_run_is_flagged(self):
        line = stress.summary_line("s", tally(""), "LOAD=0", None)
        self.assertTrue(line.endswith("; ERROR: the run did not complete (see the error above)"), line)

    def test_default_load_follows_usable_cpus(self):
        with mock.patch.object(stress, "usable_cpus", return_value=8):
            self.assertEqual(stress.default_load_cpus(), 16)
        self.assertLessEqual(stress.usable_cpus(), os.cpu_count())

    def test_confined_load_defaults_to_two_spinners_per_core(self):
        self.assertEqual(stress.default_load_cpus([28, 29, 30, 31]), 8)

    def test_a_failed_run_on_a_busy_host_says_so(self):
        host = {"load1": 112.4, "cpus": 32, "busiest": [{"command": "yes", "processes": 64, "cpu_percent": 6387}]}
        failed = stress.summary_line("s", tally(OUTPUT), "LOAD=0", 100, host)
        self.assertTrue(failed.endswith("; NOTE: host load was 112.4 on 32 CPUs at the start "
                                        "(busiest: yes ×64 (6387% CPU)), so timeouts may be co-tenant load"), failed)
        clean = "".join(f"        PASS [   0.002s] [{i}/2] (1/1) probe one\n" for i in (1, 2))
        self.assertNotIn("NOTE", stress.summary_line("s", tally(clean), "LOAD=0", 0, host))


class LoadCoresTests(unittest.TestCase):
    """LOAD=1 stays on a few CPUs so other workspaces on the host keep the rest."""

    def test_default_is_a_quarter_of_the_usable_cpus_at_least_two(self):
        for allowed, expected in ((32, list(range(24, 32))), (64, list(range(48, 64))),
                                  (8, [6, 7]), (4, [2, 3]), (2, None), (1, None)):
            with self.subTest(allowed=allowed):
                self.assertEqual(stress.choose_load_cores(None, list(range(allowed))), expected)

    def test_explicit_counts_all_and_unpinnable_platforms(self):
        allowed = [0, 2, 4, 6, 8, 10]
        self.assertEqual(stress.choose_load_cores("2", allowed), [8, 10])
        self.assertIsNone(stress.choose_load_cores("6", allowed), "every allowed CPU needs no pin")
        self.assertIsNone(stress.choose_load_cores("99", allowed))
        self.assertIsNone(stress.choose_load_cores("all", allowed))
        with mock.patch.object(stress, "allowed_cpus", return_value=None):
            self.assertIsNone(stress.choose_load_cores("2"), "macOS cannot pin")

    def test_cpu_list_uses_kernel_notation(self):
        self.assertEqual(stress.cpu_list([31, 24, 25, 26, 27, 28, 29, 30]), "24-31")
        self.assertEqual(stress.cpu_list([0, 1, 2, 5, 7, 8]), "0-2,5,7-8")
        self.assertEqual(stress.cpu_list([3]), "3")

    @unittest.skipUnless(hasattr(os, "sched_setaffinity") and len(os.sched_getaffinity(0)) > 1,
                         "needs CPU affinity and two CPUs")
    def test_spinners_and_fsync_writer_stay_on_the_chosen_cores(self):
        core = max(os.sched_getaffinity(0))
        with tempfile.TemporaryDirectory() as scratch, \
                stress.stress_load(3, Path(scratch), cores=[core]) as processes:
            self.assertEqual(len(processes), 4)
            for process in processes:
                self.assertEqual(os.sched_getaffinity(process.pid), {core}, process.args)
                self.assertIsNone(process.poll())
        self.assertGreater(len(os.sched_getaffinity(0)), 1, "the runner itself is never pinned")

    @unittest.skipUnless(hasattr(os, "getpriority"), "needs process priorities")
    def test_load_workers_run_at_the_requested_niceness(self):
        own = os.getpriority(os.PRIO_PROCESS, 0)
        with tempfile.TemporaryDirectory() as scratch, \
                stress.stress_load(2, Path(scratch), nice=7) as processes:
            for process in processes:
                self.assertEqual(os.getpriority(os.PRIO_PROCESS, process.pid), max(own, 7), process.args)
        self.assertEqual(os.getpriority(os.PRIO_PROCESS, 0), own, "the runner itself keeps its priority")

    @unittest.skipUnless(Path("/proc/self/io").is_file(), "reads /proc/<pid>/io")
    def test_the_fsync_writer_stays_under_its_rate(self):
        # One unthrottled writer took 249 MB/s of a shared host's 374 MB/s.
        with tempfile.TemporaryDirectory() as scratch, \
                mock.patch.object(stress, "LOAD_IO_CHUNK_MB", 1), \
                stress.stress_load(0, Path(scratch), io_mbps=2) as processes:
            time.sleep(1.5)
            written = int(next(line.split()[1] for line in Path(f"/proc/{processes[0].pid}/io").read_text()
                               .splitlines() if line.startswith("wchar")))
            self.assertIsNone(processes[0].poll())
        self.assertGreaterEqual(written, 1 << 20, "the writer still writes")
        self.assertLessEqual(written, 5 << 20, "2 MB/s for 1.5 s, plus one chunk of slack")


class CoreClaimTests(unittest.TestCase):
    """Concurrent LOAD=1 runs take disjoint CPUs instead of stacking on one set."""

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.locks = Path(temporary.name) / "cpus"

    def claim(self, count, allowed=tuple(range(8)), owner="run"):
        claim = stress.claim_cores(self.locks, count, list(allowed), owner)
        if claim is not None:
            self.addCleanup(claim.release)
        return claim

    def test_runs_take_disjoint_cores_from_the_top_half_then_none(self):
        first, second = self.claim(2, owner="first"), self.claim(2, owner="second")
        self.assertEqual((first.cores, second.cores), ([6, 7], [4, 5]))
        self.assertIsNone(self.claim(2), "the lower half stays with the rest of the host")
        first.release()
        self.assertEqual(self.claim(2).cores, [6, 7], "a released claim frees its cores")

    def test_a_claim_larger_than_half_the_host_uses_the_top_cores(self):
        self.assertEqual(self.claim(6).cores, [2, 3, 4, 5, 6, 7])
        self.assertIsNone(self.claim(1))

    def test_a_dead_runner_frees_its_cores(self):
        child = subprocess.run([sys.executable, "-c", (
            "import sys; sys.path.insert(0, sys.argv[1]); import nextest_stress as s; "
            "from pathlib import Path; assert s.claim_cores(Path(sys.argv[2]), 4, list(range(8)), 'dead')"),
            str(HERE), str(self.locks)], check=False)
        self.assertEqual(child.returncode, 0)
        self.assertEqual(self.claim(4).cores, [4, 5, 6, 7])

    def test_holders_are_named(self):
        self.claim(4, owner="flake-triage main")
        holders = stress.core_holders(self.locks, list(range(8)))
        self.assertEqual(len(holders), 1)
        self.assertIn(f"pid {os.getpid()}", holders[0])
        self.assertIn("flake-triage main", holders[0])

    def test_waiting_runs_report_the_holders_and_start_once_cores_free_up(self):
        holder = self.claim(4, owner="other workspace")
        messages, sleeps = [], []

        def sleep(seconds):
            sleeps.append(seconds)
            if len(sleeps) == 3:
                holder.release()
        claim = stress.wait_for_cores(self.locks, 4, list(range(8)), "mine", "test-stress",
                                      say=messages.append, sleep=sleep)
        self.addCleanup(claim.release)
        self.assertEqual(claim.cores, [4, 5, 6, 7])
        self.assertEqual(len(sleeps), 3)
        self.assertEqual(len(messages), 2, messages)
        self.assertIn("waiting for 4 free CPUs among 4-7", messages[0])
        self.assertIn("other workspace", messages[0])
        self.assertIn("got CPUs 4-7 after", messages[1])

    def test_colored_single_test_output_from_a_pty_is_parsed(self):
        # Captured from make test-stress under a ws.script PTY (nextest 0.9.143):
        # colors on, and no "(k/M)" column when one test is selected.
        text = ("\x1b[31;1m        FAIL\x1b[0m [   2.350s] [\x1b[1m20\x1b[0m/\x1b[1m20\x1b[0m] "
                "\x1b[35;1mintent-services\x1b[0m \x1b[36mdesktop::tests::workspace_lifecycle\x1b[0m"
                "\x1b[36m::\x1b[0m\x1b[34;1mwatchdog_ends_control_once\x1b[0m\r\n"
                "  thread 'w' (9) panicked at crates/intent-services/src/desktop/tests/"
                "workspace_lifecycle.rs:68:5:\r\n"
                "\x1b[32;1m        PASS\x1b[0m [   2.1s] [\x1b[1m19\x1b[0m/\x1b[1m20\x1b[0m] "
                "\x1b[35;1mintent-services\x1b[0m \x1b[36mdesktop::tests::workspace_lifecycle::"
                "watchdog_ends_control_once\x1b[0m\r\n")
        # Iterations below 10 are space-padded in a 20-iteration run.
        text += ("        PASS [   2.998s] [ 2/20] intent-services desktop::tests::workspace_lifecycle::"
                 "watchdog_ends_control_once\n")
        counts = tally(text)
        self.assertEqual((counts["iterations"], counts["total_iterations"], counts["tests"]), (3, 20, 1))
        self.assertEqual((counts["passed"], counts["failed"]), (2, 1))
        self.assertEqual(counts["failures"],
                         {"crates/intent-services/src/desktop/tests/workspace_lifecycle.rs:68": 1})

    def test_panic_outside_a_failure_block_is_ignored(self):
        text = ("        PASS [   0.002s] [1/1] (1/1) probe one\n"
                "thread 'x' panicked at src/a.rs:3:4:\n")
        self.assertEqual(tally(text)["failures"], {})


def alive(pid):
    """Whether `pid` is a live process; once False it stays False while the pid is not reused.

    kill(0) still succeeds for a zombie (Z) and for a zombie its parent is
    reaping (X), so both count as dead; and when the reap completes between the
    kill(0) and the /proc read, the vanished entry counts as dead too
    (intent-hq/intent#8136).
    """
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    try:
        stat = Path(f"/proc/{pid}/stat").read_text()
    except (FileNotFoundError, ProcessLookupError):
        return not Path("/proc/self/stat").exists()
    except OSError:
        return True
    # The command name in parentheses may contain spaces; the state follows it.
    return stat.rpartition(")")[2].split()[0] not in ("Z", "X")


def wait_until_dead(pids, polls=100, interval=0.05):
    """Poll until every pid is dead; a pid seen dead once is never re-checked (its number may be reused)."""
    remaining = list(pids)
    for _ in range(polls):
        remaining = [pid for pid in remaining if alive(pid)]
        if not remaining:
            break
        time.sleep(interval)
    return remaining


def marked(marker):
    """Live processes whose environment carries `marker`.

    Lists /proc and reads each environ directly: Path.glob stats every match
    first (Python 3.11), and a pid exiting in between raised ESRCH out of the
    scan itself, where the read's suppression cannot catch it.
    """
    found = []
    for name in os.listdir("/proc"):
        if not name.isdigit():
            continue
        with contextlib.suppress(OSError):
            if marker.encode() in Path("/proc", name, "environ").read_bytes().split(b"\0") and alive(int(name)):
                found.append(int(name))
    return found


class AliveTests(unittest.TestCase):
    """The test oracle for "the load died": a dead pid must never read as alive again (#8136)."""

    def test_dying_and_vanishing_processes_count_as_dead(self):
        stat = "4242 (python3 -I) {} 1 4242 4242 0 -1\n"
        cases = [(stat.format("R"), True), (stat.format("S"), True), (stat.format("D"), True),
                 (stat.format("Z"), False), (stat.format("X"), False),
                 (FileNotFoundError(), False), (ProcessLookupError(), False), (PermissionError(), True)]
        for read, expected in cases:
            with self.subTest(read=read), mock.patch.object(os, "kill"), \
                    mock.patch.object(Path, "exists", return_value=True), \
                    mock.patch.object(Path, "read_text", side_effect=[read]):
                self.assertIs(alive(4242), expected)
        with mock.patch.object(os, "kill", side_effect=ProcessLookupError):
            self.assertFalse(alive(4242))

    def test_without_proc_a_signalable_pid_is_alive(self):
        with mock.patch.object(os, "kill"), mock.patch.object(Path, "exists", return_value=False), \
                mock.patch.object(Path, "read_text", side_effect=FileNotFoundError):
            self.assertTrue(alive(4242))

    @unittest.skipUnless(sys.platform.startswith("linux"), "/proc process states are Linux only")
    def test_a_process_being_reaped_never_reads_alive_again(self):
        # Sample alive() from a second thread while the parent reaps the child,
        # which walks it through Z, X and a removed /proc entry.
        # Samples begun after waitpid returns are dropped: by then the pid
        # number may belong to an unrelated new process.
        flips, errors = [], []
        for _ in range(100):
            pid = os.posix_spawn("/bin/true", ["true"], os.environ)
            seen, reaped, done = [], threading.Event(), threading.Event()

            def sample():
                try:
                    while not done.is_set():
                        before_reap = not reaped.is_set()
                        state = alive(pid)
                        if before_reap:
                            seen.append(state)
                        time.sleep(0)
                except Exception as error:  # surfaced below; a dead sampler must not pass
                    errors.append(error)
            sampler = threading.Thread(target=sample)
            sampler.start()
            time.sleep(0.0005)
            os.waitpid(pid, 0)
            reaped.set()
            time.sleep(0.0002)
            done.set()
            sampler.join()
            if False in seen and True in seen[seen.index(False):]:
                flips.append(pid)
        self.assertEqual(errors, [])
        self.assertEqual(flips, [])

    @unittest.skipUnless(sys.platform.startswith("linux"), "/proc process scans are Linux only")
    def test_marked_survives_a_process_exiting_during_the_scan(self):
        # pathlib's glob stats each /proc/<pid>/environ before yielding it, and
        # a pid exiting in between raised ESRCH out of the scan, outside the
        # read's suppression (monorepo merge_group run 42228557946).
        marker = f"INTENT_MARKED_SCAN_{os.getpid()}=1"
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"],
                                 env={**os.environ, marker.split("=")[0]: "1"})
        self.addCleanup(child.wait)
        self.addCleanup(child.kill)
        real_stat = os.stat

        def vanishing(path, *args, **kwargs):
            if str(path).endswith("/environ"):
                raise ProcessLookupError(3, "No such process", str(path))
            return real_stat(path, *args, **kwargs)
        with mock.patch.object(os, "stat", side_effect=vanishing):
            self.assertEqual(marked(marker), [child.pid])

    def test_wait_until_dead_never_rechecks_a_dead_pid(self):
        # A reused pid number must not resurrect a worker already seen dead.
        answers = {1: iter([False, True]), 2: iter([True, False])}
        with mock.patch(f"{__name__}.alive", side_effect=lambda pid: next(answers[pid])), \
                mock.patch.object(time, "sleep"):
            self.assertEqual(wait_until_dead([1, 2]), [])


class LoadTests(unittest.TestCase):
    def test_load_processes_stop_on_exit_and_on_error(self):
        for fail in (False, True):
            with self.subTest(fail=fail), tempfile.TemporaryDirectory() as scratch:
                pids = []
                with contextlib.suppress(RuntimeError):
                    with stress.stress_load(2, Path(scratch)) as processes:
                        pids = [process.pid for process in processes]
                        self.assertEqual(len(pids), 3, "two spinners plus the fsync writer")
                        self.assertTrue(all(alive(pid) for pid in pids))
                        if fail:
                            raise RuntimeError("test failure")
                self.assertEqual([pid for pid in pids if alive(pid)], [])

    def test_child_exits_if_the_runner_died_before_registration(self):
        # The startup window: the runner was SIGKILLed after fork but before the
        # child registered its parent-death signal, so the child is reparented.
        calls = []
        for parent, registered, exits in ((4242, 0, False), (1, 0, True), (4242, -1, True)):
            with self.subTest(parent=parent, registered=registered), \
                    mock.patch.object(stress.os, "getppid", return_value=parent), \
                    mock.patch.object(stress.os, "_exit", side_effect=SystemExit) as exit_:
                preexec = stress.die_with_parent(4242, lambda o, s, r=registered: calls.append((o, s)) or r)
                if exits:
                    with self.assertRaises(SystemExit):
                        preexec()
                    exit_.assert_called_once_with(1)
                else:
                    preexec()
                    exit_.assert_not_called()
        self.assertTrue(all(call == (stress.PR_SET_PDEATHSIG, stress.signal.SIGKILL) for call in calls))

    @unittest.skipUnless(sys.platform.startswith("linux"), "parent-death signal is Linux only")
    def test_load_never_survives_a_runner_killed_during_startup(self):
        # Kill the runner while it is still spawning workers, at varied points;
        # every worker inherits a marker so stragglers can be found in /proc.
        code = ("import sys; sys.path.insert(0, sys.argv[1]); import nextest_stress as s, time; "
                "from pathlib import Path\n"
                "with s.stress_load(50, Path(sys.argv[2])) as p:\n    time.sleep(60)\n")
        for delay in (0.02, 0.1, 0.3):
            marker = f"INTENT_STRESS_TEST_MARKER={os.getpid()}-{delay}"
            with self.subTest(delay=delay), tempfile.TemporaryDirectory() as scratch:
                runner = subprocess.Popen([sys.executable, "-c", code, str(HERE), scratch],
                                          env={**os.environ, "INTENT_STRESS_TEST_MARKER": marker.split("=", 1)[1]})
                time.sleep(delay)
                runner.kill()
                runner.wait()
                for _ in range(100):
                    if not marked(marker):
                        break
                    time.sleep(0.05)
                self.assertEqual(marked(marker), [])

    @unittest.skipUnless(sys.platform.startswith("linux"), "parent-death signal is Linux only")
    def test_load_dies_with_a_killed_runner(self):
        code = ("import sys, time; sys.path.insert(0, sys.argv[1]); import nextest_stress as s; "
                "from pathlib import Path\n"
                "with s.stress_load(1, Path(sys.argv[2])) as p:\n"
                "    print(' '.join(str(x.pid) for x in p), flush=True); time.sleep(60)\n")
        with tempfile.TemporaryDirectory() as scratch:
            runner = subprocess.Popen([sys.executable, "-c", code, str(HERE), scratch],
                                      stdout=subprocess.PIPE, text=True)
            pids = [int(pid) for pid in runner.stdout.readline().split()]
            runner.kill()
            runner.wait()
            runner.stdout.close()
            self.assertEqual(wait_until_dead(pids), [])


def state(pid):
    """The /proc state letter of a live pid ("T" while stopped)."""
    return Path(f"/proc/{pid}/stat").read_text().rpartition(")")[2].split()[0]


def wait_for(predicate, polls=200, interval=0.025):
    for _ in range(polls):
        if predicate():
            return True
        time.sleep(interval)
    return predicate()


# A stand-in for the nextest command: a root that runs a "test" child, which
# runs a grandchild of its own. Prints "child grandchild" pids.
TREE = ("import subprocess, sys, time\n"
        "grand = \"import subprocess, sys, time; g = subprocess.Popen([sys.executable, '-c', "
        "'import time; time.sleep(60)']); print(g.pid, flush=True); time.sleep(60)\"\n"
        "child = subprocess.Popen([sys.executable, '-c', grand], stdout=subprocess.PIPE, text=True)\n"
        "print(child.pid, child.stdout.readline().strip(), flush=True)\n"
        "time.sleep(60)\n")


class StallTargetTests(unittest.TestCase):
    def test_parse_stat_reads_fields_after_a_comm_with_spaces_and_parens(self):
        stat = "77 (a) b (c)) S 12 77 77 0 -1 4194560 1 0 0 0 0 0 0 0 20 0 1 0 98765 1 2\n"
        self.assertEqual(stress.parse_stat(stat), (12, "a) b (c)", "S", 98765))
        self.assertIsNone(stress.parse_stat("garbage"))
        self.assertIsNone(stress.parse_stat("1 (x) S 0 1\n"))

    def test_targets_are_everything_below_the_cargo_nextest_chain(self):
        table = {
            100: (1, "cargo", "S", 1),          # root (the Popen'd cargo)
            101: (100, "cargo-nextest", "S", 2),
            102: (101, "cargo-nextest", "S", 3),  # double-spawn, not yet exec'd
            110: (101, "intent_services", "S", 4),
            111: (110, "intentd", "S", 5),       # a test's own child
            112: (110, "cargo", "S", 6),         # a test running cargo is still a test
            113: (112, "rustc", "R", 7),
            120: (101, "intent_store-ab", "Z", 8),
            200: (1, "intent_services", "S", 9),  # not ours
        }
        self.assertEqual(stress.stall_targets(100, table), {110: 4, 111: 5, 112: 6, 113: 7})
        self.assertEqual(stress.stall_targets(999, table), {})

    def test_a_reused_pid_is_never_signaled(self):
        with tempfile.TemporaryDirectory() as proc:
            (Path(proc) / "4242").mkdir()
            (Path(proc) / "4242" / "stat").write_text(
                "4242 (other) S 1 1 1 0 -1 0 0 0 0 0 0 0 0 0 20 0 1 0 555 1 2\n")
            with mock.patch.object(stress.os, "kill") as kill:
                self.assertFalse(stress.signal_same(4242, 554, stress.signal.SIGSTOP, Path(proc)))
                self.assertFalse(stress.signal_same(4243, 555, stress.signal.SIGSTOP, Path(proc)))
                kill.assert_not_called()
                self.assertTrue(stress.signal_same(4242, 555, stress.signal.SIGSTOP, Path(proc)))
                kill.assert_called_once_with(4242, stress.signal.SIGSTOP)

    def test_gaps_stay_between_half_and_one_and_a_half_intervals(self):
        rng = stress.random.Random(7)
        gaps = [stress.stall_gap(2000, rng) for _ in range(2000)]
        self.assertGreaterEqual(min(gaps), 1.0)
        self.assertLessEqual(max(gaps), 3.0)
        self.assertAlmostEqual(sum(gaps) / len(gaps), 2.0, delta=0.1)


@unittest.skipUnless(sys.platform.startswith("linux"), "stalls find processes through /proc")
class StallHaltTests(unittest.TestCase):
    def test_halting_the_stalls_before_an_early_stop_is_not_a_helper_failure(self):
        # An early stop halts the stalls first, so nextest's SIGTERM reaches running tests.
        with tempfile.TemporaryDirectory() as record:
            stall = stress.Stall(50, 100, Path(record))
            root = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
            self.addCleanup(root.kill)
            with stall.attach(root.pid) as helper:
                stall.halt()
                self.assertIsNotNone(helper.poll(), "the helper exited")
                time.sleep(0.2)
            self.assertEqual(stall.failures, [])


@unittest.skipUnless(sys.platform.startswith("linux"), "stalls find processes through /proc")
class StallProcessTests(unittest.TestCase):
    def tree(self):
        root = subprocess.Popen([sys.executable, "-c", TREE], stdout=subprocess.PIPE, text=True)
        child, grandchild = (int(pid) for pid in root.stdout.readline().split())

        def cleanup():
            for pid in (grandchild, child, root.pid):
                with contextlib.suppress(ProcessLookupError):
                    os.kill(pid, 9)
            root.wait()
            root.stdout.close()
        self.addCleanup(cleanup)
        return root.pid, child, grandchild

    def test_freeze_stops_the_tests_but_not_the_root_and_thaw_resumes_them(self):
        root, child, grandchild = self.tree()
        stopped = {}
        stress.freeze(root, stopped)
        self.assertEqual(set(stopped), {child, grandchild})
        self.assertTrue(wait_for(lambda: state(child) == "T" and state(grandchild) == "T"))
        self.assertNotEqual(state(root), "T")
        stress.thaw(stopped)
        self.assertEqual(stopped, {})
        self.assertTrue(wait_for(lambda: "T" not in (state(child), state(grandchild))))

    def test_loop_logs_each_stall_and_resumes_when_interrupted_mid_stall(self):
        root, child, grandchild = self.tree()
        sleeps, states = [], []

        def sleep(seconds):
            sleeps.append(seconds)
            if len(sleeps) % 2 == 0:  # a pause: the tests are frozen right now
                states.append((state(child), state(grandchild)))
            if len(sleeps) == 4:
                raise SystemExit(0)   # SIGTERM arriving during the second stall
        log = io.StringIO()
        with self.assertRaises(SystemExit):
            stress.stall_loop(root, 700, 100, log, rng=stress.random.Random(1), sleep=sleep)
        self.assertEqual(states, [("T", "T"), ("T", "T")])
        self.assertEqual(sleeps[1], 0.7)
        self.assertTrue(0.05 <= sleeps[0] <= 0.15)
        self.assertTrue(wait_for(lambda: "T" not in (state(child), state(grandchild))),
                        "an interrupted stall must resume what it froze")
        stalls = [json.loads(line) for line in log.getvalue().splitlines()]
        self.assertEqual([stall["processes"] for stall in stalls], [2], "only the completed stall is logged")

    def run_attached(self, record, root, body):
        code = ("import sys, time; sys.path.insert(0, sys.argv[1]); import nextest_stress as s\n"
                "from pathlib import Path\n"
                "with s.Stall(30000, 20, Path(sys.argv[2])).attach(int(sys.argv[3])) as helper:\n"
                "    print(helper.pid, flush=True); time.sleep(60)\n")
        runner = subprocess.Popen([sys.executable, "-c", code, str(HERE), record, str(root)],
                                  stdout=subprocess.PIPE, text=True)
        try:
            helper = int(runner.stdout.readline())
            body(runner, helper)
        finally:
            runner.kill()
            runner.wait()
            runner.stdout.close()

    def test_the_helper_resumes_the_tests_when_the_runner_is_killed(self):
        root, child, grandchild = self.tree()
        with tempfile.TemporaryDirectory() as record:
            def body(runner, helper):
                self.assertTrue(wait_for(lambda: state(child) == "T"), "a stall never started")
                runner.kill()
                self.assertEqual(wait_until_dead([helper]), [], "the helper outlived the runner")
                self.assertTrue(wait_for(lambda: "T" not in (state(child), state(grandchild))),
                                "a runner killed mid-stall left the tests frozen")
            self.run_attached(record, root, body)

    def test_a_helper_killed_mid_stall_is_reported_and_its_tests_resumed(self):
        root, child, grandchild = self.tree()
        with tempfile.TemporaryDirectory() as record:
            stall = stress.Stall(30000, 20, Path(record))
            with stall.attach(root) as helper:
                self.assertTrue(wait_for(lambda: state(grandchild) == "T"), "a stall never started")
                helper.kill()
                helper.wait()
            self.assertEqual(stall.failures, [f"stall helper (pid {helper.pid}) exited -9"])
            self.assertTrue(wait_for(lambda: "T" not in (state(child), state(grandchild))))

    def test_a_helper_killed_mid_stall_resumes_the_tests_while_nextest_still_runs(self):
        # Review of #8291: the runner sits in stream() until nextest exits, so
        # recovery must not wait for the attach() exit (or a nextest timeout).
        root, child, grandchild = self.tree()
        with tempfile.TemporaryDirectory() as record:
            stall = stress.Stall(30000, 20, Path(record))
            with stall.attach(root) as helper:
                self.assertTrue(wait_for(lambda: state(grandchild) == "T"), "a stall never started")
                helper.kill()
                # Within 5 s, far short of the 30 s stall the dead helper began.
                self.assertTrue(wait_for(lambda: "T" not in (state(child), state(grandchild))),
                                "tests stayed frozen after the helper died mid-run")
                self.assertTrue(wait_for(lambda: bool(stall.failures)), "the dead helper went unreported")
            self.assertEqual(stall.failures, [f"stall helper (pid {helper.pid}) exited -9"])

    def test_the_helper_stops_on_terminate_and_ignores_a_terminal_interrupt(self):
        root, child, _ = self.tree()
        with tempfile.TemporaryDirectory() as record:
            stall = stress.Stall(30000, 20, Path(record))
            with stall.attach(root) as helper:
                self.assertTrue(wait_for(lambda: state(child) == "T"), "a stall never started")
                os.kill(helper.pid, stress.signal.SIGINT)
                time.sleep(0.2)
                self.assertIsNone(helper.poll(), "^C belongs to the runner, which stops the helper")
            self.assertEqual(stall.failures, [])
            self.assertEqual(helper.returncode, 0)
            self.assertNotEqual(state(child), "T")


FAKE_CARGO = """#!/usr/bin/env python3
import json, os, sys
with open(os.environ["FAKE_CARGO_LOG"], "a") as log:
    log.write(json.dumps({"argv": sys.argv[1:], "fixture": os.environ.get("FIXTURE"),
                          "callback_fixture": os.environ.get("INTENT_ACP_CALLBACK_ADAPTER_FIXTURE"),
                          "affinity": sorted(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity") else None,
                          "nice": os.getpriority(os.PRIO_PROCESS, 0) if hasattr(os, "getpriority") else None}) + "\\n")
if sys.argv[1] == "metadata":
    print(os.environ.get("FAKE_CARGO_METADATA", "{}"))
    sys.exit(0)
if sys.argv[2:4] == ["run", "--help"]:
    print(os.environ.get("FAKE_CARGO_HELP", "--retries <N>\\n--stress-count <COUNT>"))
elif sys.argv[2] == "list":
    print(os.environ["FAKE_CARGO_LISTING"])
elif sys.argv[2] == "run":
    import subprocess, time
    time.sleep(float(os.environ.get("FAKE_CARGO_SLEEP", "0")))
    output = os.environ["FAKE_CARGO_OUTPUT"]
    if os.environ.get("FAKE_CARGO_TEST"):
        # One "test process" below cargo, as nextest runs each test, killed
        # after FAKE_CARGO_TEST_TIMEOUT seconds as nextest's slow-timeout does.
        env = {**os.environ, "NEXTEST_STRESS_CURRENT": "0", "NEXTEST_BINARY_ID": "probe",
               "NEXTEST_TEST_NAME": os.environ.get("FAKE_CARGO_TEST_NAME", "timing")}
        test = subprocess.Popen([sys.executable, "-c", os.environ["FAKE_CARGO_TEST"]], env=env)
        if os.environ.get("FAKE_CARGO_WAIT_FOR_RECORD"):
            # Start the timeout once the test listed its folder, so a slow host
            # never kills it first.
            record = os.environ["INTENTD_TEST_TEMPDIR_RECORD"]
            deadline = time.monotonic() + 60
            while time.monotonic() < deadline and test.poll() is None and not (
                    os.path.exists(record) and os.path.getsize(record)):
                time.sleep(0.02)
        try:
            status = "PASS" if test.wait(timeout=float(os.environ.get("FAKE_CARGO_TEST_TIMEOUT", "600"))) == 0 else "FAIL"
        except subprocess.TimeoutExpired:
            test.kill()
            test.wait()
            status = "TIMEOUT"
        output = output.replace("STATUS", status)
    sys.stderr.write(output)
    if os.environ.get("FAKE_CARGO_ON_TERM"):
        # Keep running until the runner stops it, then report like nextest.
        import signal
        def on_term(*_):
            sys.stderr.write(os.environ["FAKE_CARGO_ON_TERM"])
            sys.stderr.flush()
            os._exit(100)
        signal.signal(signal.SIGTERM, on_term)
        sys.stderr.flush()
        time.sleep(30)
    sys.exit(int(os.environ.get("FAKE_CARGO_EXIT", "0")))
"""


class RunStressTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        (self.root / "packages/intentd").mkdir(parents=True)
        self.cache = self.root / "cache"
        bin_dir = self.root / "bin"
        bin_dir.mkdir()
        cargo = bin_dir / "cargo"
        cargo.write_text(FAKE_CARGO)
        cargo.chmod(0o755)
        self.log = self.root / "cargo.jsonl"
        patcher = mock.patch.dict(os.environ, {
            "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
            "FAKE_CARGO_LOG": str(self.log)})
        patcher.start()
        self.addCleanup(patcher.stop)
        # A quiet host unless a test says otherwise: CI hosts may be busy.
        self.host = None
        host_patch = mock.patch.object(stress.host_load, "check", side_effect=lambda: self.host)
        host_patch.start()
        self.addCleanup(host_patch.stop)

    def fake_gate(self, callback_identity=None):
        def prepare_test_env(_repo, _intentd, plans, _label):
            self.prepared = plans
            return {**os.environ, "FIXTURE": "set"}, None, None, []
        return SimpleNamespace(
            prepare_test_env=prepare_test_env, TIMEOUT_MULTIPLIER_ENV=gate.TIMEOUT_MULTIPLIER_ENV,
            filterset_selection=gate.filterset_selection, inventory=gate.inventory,
            needs_callback_fixture=gate.needs_callback_fixture,
            callback_fixture_identity=(
                callback_identity if callback_identity is not None else gate.callback_fixture_identity
            ),
            apply_callback_fixture_env=gate.apply_callback_fixture_env,
            NO_MATCH_HINT=gate.NO_MATCH_HINT,
            isolated_output_args=lambda *_: ["--target-dir", str(self.root / "target")],
            acquire_gate_lock=lambda _o: None, release_gate_lock=gate.release_gate_lock,
            apply_storage_policy=lambda *_: None, timeout_description=gate.timeout_description,
            run=gate.run, terminate_on_signal=gate.terminate_on_signal,
            failure_exit_code=gate.failure_exit_code, Terminated=gate.Terminated,
            intentd_identity=gate.intentd_identity)

    def run_stress(self, output, exit_code=0, help_text=None, sleep=0, test_code="", listed=ONE_TEST,
                   callback_identity=None, on_term="", **overrides):
        args = SimpleNamespace(label="test-stress", repo_root=str(self.root),
                               intentd_dir="packages/intentd", cache_dir=str(self.cache),
                               filterset="test(/it's $/)", stress_count=3, load="0",
                               load_cpus=None, load_cores=None, stall="0", stall_ms=None, stall_every_ms=None,
                               build_jobs="2", test_threads="5", features=None)
        vars(args).update(overrides)
        stdout = io.StringIO()
        fake = {"FAKE_CARGO_OUTPUT": output, "FAKE_CARGO_EXIT": str(exit_code), "FAKE_CARGO_ON_TERM": on_term,
                "FAKE_CARGO_SLEEP": str(sleep), "FAKE_CARGO_TEST": test_code, "FAKE_CARGO_LISTING": listed}
        if help_text is not None:
            fake["FAKE_CARGO_HELP"] = help_text
        self.stderr = io.StringIO()
        with mock.patch.dict(os.environ, fake), \
                contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(self.stderr):
            status = stress.run_stress(args, self.fake_gate(callback_identity=callback_identity))
        calls = [json.loads(line) for line in self.log.read_text().splitlines()]
        return status, stdout.getvalue(), calls

    def test_builds_first_then_runs_with_retries_off_and_records_a_summary(self):
        status, stdout, calls = self.run_stress(OUTPUT, exit_code=100)
        self.assertEqual(status, 100)
        self.assertEqual([call["argv"][:3] for call in calls],
                         [["nextest", "run", "--help"], ["nextest", "list", "--workspace"],
                          ["nextest", "run", "--workspace"]])
        self.assertEqual(self.prepared, [["--workspace", "-E", "test(/it's $/)"]],
                         "fixtures come from the gate's shared preparation")
        run = calls[2]["argv"]
        self.assertEqual(run[2:5], ["--workspace", "-E", "test(/it's $/)"])
        for flag, value in (("--retries", "0"), ("--stress-count", "3"), ("--failure-output", "immediate"),
                            ("--build-jobs", "2"), ("--test-threads", "5"), ("--status-level", "pass")):
            self.assertEqual(run[run.index(flag) + 1], value, flag)
        self.assertIn("--no-fail-fast", run)
        self.assertEqual(run[run.index("--no-tests") + 1], "fail")
        self.assertEqual(calls[2]["fixture"], "set")
        self.assertIn("[test-stress] stress: 3/3 iterations (3 failed), 2 tests, LOAD=0, STALL=0: "
                      "3 passed, 3 failed; failures: src/lib.rs:1 ×2, TIMEOUT ×1", stdout)
        records = list((self.cache / "stress").iterdir())
        self.assertEqual(len(records), 1)
        summary = json.loads((records[0] / "summary.json").read_text())
        self.assertEqual((summary["failed"], summary["exit_code"], summary["load"], summary["stall"]),
                         (3, 100, False, False))
        self.assertIn("panicked at src/lib.rs", (records[0] / "output.log").read_text())
        self.assertEqual(sorted(p.name for p in self.cache.iterdir()), ["stress"],
                         "stress runs never write resume journals or completion markers")

    def test_record_names_the_tested_intentd_commit(self):
        # Stress evidence had to be matched to intentd commits by timestamp.
        tree = self.root / "packages/intentd"
        git_env = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid",
                   "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.invalid",
                   "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
        for command in (["init", "-q", "-b", "pr-head"], ["commit", "-q", "--allow-empty", "-m", "pr"]):
            subprocess.run(["git", "-C", str(tree), *command], env=git_env, check=True, capture_output=True)
        head = subprocess.run(["git", "-C", str(tree), "rev-parse", "HEAD"], env=git_env, check=True,
                              capture_output=True, text=True).stdout.strip()
        _, stdout, _ = self.run_stress(OUTPUT, exit_code=100)
        record = next((self.cache / "stress").iterdir())
        summary = json.loads((record / "summary.json").read_text())
        self.assertEqual(summary["intentd"], {"path": str(tree.resolve()), "head": head, "branch": "pr-head",
                                              "dirty": False})
        lines = stdout.splitlines()
        self.assertEqual(lines[-1], f"[test-stress] record: {record}", "flake_triage parses the last line")
        self.assertIn(f"[test-stress] tested intentd: {tree.resolve()} pr-head@{head[:12]}", lines)

        # Uncommitted edits mean HEAD alone is not what ran.
        (tree / "lib.rs").write_text("one\n")
        for command in (["add", "lib.rs"], ["commit", "-q", "-m", "file"]):
            subprocess.run(["git", "-C", str(tree), *command], env=git_env, check=True, capture_output=True)
        (tree / "lib.rs").write_text("edited\n")
        shutil.rmtree(self.cache)
        _, stdout, _ = self.run_stress(OUTPUT, exit_code=100)
        summary = json.loads((next((self.cache / "stress").iterdir()) / "summary.json").read_text())
        self.assertIs(summary["intentd"]["dirty"], True)
        self.assertIn(" (uncommitted changes)", next(line for line in stdout.splitlines()
                                                    if line.startswith("[test-stress] tested intentd:")))

    def test_a_filter_selecting_no_runnable_test_fails_before_the_run(self):
        # Regression: the Postgres store tests are behind intent-store/postgres,
        # so without FEATURES their filter matched nothing and the run "passed".
        for name, listed in (("nothing matched", listing(other=UNMATCHED)),
                             ("only ignored tests", listing(skipped=IGNORED, other=UNMATCHED)),
                             ("empty binary", listing())):
            with self.subTest(name):
                self.log.unlink(missing_ok=True)
                status, stdout, calls = self.run_stress("", listed=listed)
                self.assertEqual(status, stress.NO_TESTS_EXIT)
                self.assertEqual([call["argv"][1] for call in calls], ["run", "list"])
                self.assertEqual(calls[-1]["argv"][1:3], ["list", "--workspace"], "nothing ran after the listing")
                self.assertIn("matched no runnable tests, so there is nothing to stress", self.stderr.getvalue())
                self.assertIn("FEATURES=intent-store/postgres", self.stderr.getvalue())
                self.assertIn("0 passed, 0 failed; ERROR: exited 4", stdout)

    def test_features_reach_the_listing_and_the_run(self):
        text = "".join(f"        PASS [   0.002s] [{i}/3] (1/1) probe one\n" for i in (1, 2, 3))
        status, stdout, calls = self.run_stress(text, features="intent-store/postgres")
        self.assertEqual(status, 0, stdout)
        expected = ["--workspace", "--features", "intent-store/postgres", "-E", "test(/it's $/)"]
        self.assertEqual(self.prepared, [expected])
        self.assertEqual(calls[1]["argv"][2:7], expected)
        self.assertEqual(calls[2]["argv"][2:7], expected)
        self.assertIn("[test-stress] selected 1 test\n", stdout)

    def test_required_features_of_a_matched_test_target_are_enabled_automatically(self):
        # Regression (intentd#4637): e2e_wss_gitlab_auth requires repository-test-fixtures;
        # without auto-enabling it, `make test-stress E='test(gitlab_env_token_...)'` built
        # for 6 minutes and exited with no tests.
        intentd = self.root / "packages/intentd"
        (intentd / "Cargo.toml").write_text("[workspace]\n")
        test_file = intentd / "crates/intentd/tests/e2e_wss_gitlab_auth.rs"
        test_file.parent.mkdir(parents=True)
        test_file.write_text(
            "#[tokio::test]\nasync fn gitlab_env_token_is_bound_to_the_configured_host_over_wss() {}\n"
        )
        metadata = json.dumps({
            "workspace_members": ["intentd 0.0.0"],
            "packages": [{
                "id": "intentd 0.0.0",
                "name": "intentd",
                "features": {"default": [], "repository-test-fixtures": []},
                "targets": [{
                    "name": "e2e_wss_gitlab_auth",
                    "kind": ["test"],
                    "src_path": str(test_file),
                    "required-features": ["repository-test-fixtures"],
                    "test": True,
                }],
            }],
        })
        expr = "test(gitlab_env_token_is_bound_to_the_configured_host_over_wss)"
        text = "".join(
            f"        PASS [   0.002s] [{i}/3] (1/1) intentd::e2e_wss_gitlab_auth "
            "gitlab_env_token_is_bound_to_the_configured_host_over_wss\n"
            for i in (1, 2, 3)
        )
        with mock.patch.dict(os.environ, {"FAKE_CARGO_METADATA": metadata}):
            status, stdout, calls = self.run_stress(text, filterset=expr)
        self.assertEqual(status, 0, stdout + self.stderr.getvalue())
        self.assertIn("[test-stress] enabling FEATURES=intentd/repository-test-fixtures "
                      "(required by intentd::e2e_wss_gitlab_auth)", stdout)
        expected = ["--workspace", "--features", "intentd/repository-test-fixtures", "-E", expr]
        self.assertEqual(self.prepared, [expected])
        nextest_calls = [c["argv"] for c in calls if c["argv"][:1] == ["nextest"]]
        self.assertEqual(nextest_calls[1][2:7], expected)
        self.assertEqual(nextest_calls[2][2:7], expected)

    def test_empty_run_for_postgres_required_features_names_exact_features(self):
        intentd = self.root / "packages/intentd"
        (intentd / "Cargo.toml").write_text("[workspace]\n")
        src_file = intentd / "crates/intentd-server/src/main.rs"
        src_file.parent.mkdir(parents=True)
        src_file.write_text("#[test]\nfn server_pg_only() {}\n")
        metadata = json.dumps({
            "workspace_members": ["intentd-server 0.0.0"],
            "packages": [{
                "id": "intentd-server 0.0.0",
                "name": "intentd-server",
                "features": {"default": [], "postgres": []},
                "targets": [{
                    "name": "intentd-server",
                    "kind": ["bin"],
                    "src_path": str(src_file),
                    "required-features": ["postgres"],
                    "test": True,
                }],
            }],
        })
        with mock.patch.dict(os.environ, {"FAKE_CARGO_METADATA": metadata}):
            status, _, calls = self.run_stress("", filterset="test(server_pg_only)", listed=listing())
        self.assertEqual(status, stress.NO_TESTS_EXIT)
        self.assertIn("FEATURES=intentd-server/postgres", self.stderr.getvalue())
        self.assertIn("PG=1 FEATURES=intentd-server/postgres", self.stderr.getvalue())
        nextest_calls = [c["argv"] for c in calls if c["argv"][:1] == ["nextest"]]
        self.assertNotIn("--features", nextest_calls[1], "postgres features are not auto-enabled without PG=1")

    def test_a_clean_exit_without_any_status_line_is_not_a_pass(self):
        # The listing found a test, so this is not an empty selection: the
        # status lines went unrecognised, which gets its own exit code.
        status, stdout, _ = self.run_stress("", exit_code=0)
        self.assertEqual(status, stress.UNPARSED_EXIT, stdout)
        self.assertNotEqual(stress.UNPARSED_EXIT, stress.NO_TESTS_EXIT)
        self.assertIn("ERROR: nextest exited 0 but no test status line was recognised "
                      "(new nextest output format?)", stdout)
        self.assertNotIn("without a test failure", stdout)

    def test_a_parsed_failure_makes_the_exit_non_zero(self):
        status, _, _ = self.run_stress(OUTPUT, exit_code=0)
        self.assertEqual(status, 1)

    def test_clean_run_under_load_exits_zero(self):
        text = "".join(f"        PASS [   0.002s] [{i}/3] (1/1) probe one\n" for i in (1, 2, 3))
        status, stdout, _ = self.run_stress(text, load="1", load_cpus=2, load_cores="all")
        self.assertEqual(status, 0)
        self.assertIn("3/3 iterations (0 failed), 1 test, LOAD=1 (2 cpu + fsync), STALL=0: 3 passed, 0 failed",
                      stdout)
        self.assertIn("the load spans every CPU", stdout)

    @unittest.skipUnless(hasattr(os, "sched_setaffinity") and len(os.sched_getaffinity(0)) > 1,
                         "needs CPU affinity and two CPUs")
    def test_load_pins_the_tests_under_stress_but_not_the_build(self):
        text = "".join(f"        PASS [   0.002s] [{i}/3] (1/1) probe one\n" for i in (1, 2, 3))
        allowed = sorted(os.sched_getaffinity(0))
        status, stdout, calls = self.run_stress(text, load="1", load_cores="1")
        self.assertEqual(status, 0, stdout)
        self.assertEqual(calls[1]["argv"][1], "list")
        self.assertEqual(calls[1]["affinity"], allowed, "the build before the load uses every CPU")
        self.assertEqual(calls[2]["argv"][1], "run")
        self.assertEqual(calls[2]["affinity"], allowed[-1:], "nextest and its tests share the load's cores")
        self.assertIn("LOAD=1 (2 cpu + fsync on 1 cores), STALL=0: 3 passed, 0 failed", stdout)
        self.assertIn(f"run on CPUs {allowed[-1]} (1 of {len(allowed)}) so other workspaces keep the rest", stdout)
        summary = json.loads((next((self.cache / "stress").iterdir()) / "summary.json").read_text())
        self.assertEqual((summary["load_cpus"], summary["load_cores"]), (2, allowed[-1:]))

    @unittest.skipUnless(hasattr(os, "getpriority"), "needs process priorities")
    def test_the_tests_under_stress_run_below_interactive_agents(self):
        # intentd runs agent CLIs at nice 5; the run's tests and load used to outrank them.
        text = "".join(f"        PASS [   0.002s] [{i}/3] (1/1) probe one\n" for i in (1, 2, 3))
        own = os.getpriority(os.PRIO_PROCESS, 0)
        for nice, expected in ((None, max(own, stress.DEFAULT_NICE)), (0, own), (15, max(own, 15))):
            with self.subTest(nice=nice):
                self.log.unlink(missing_ok=True)
                shutil.rmtree(self.cache, ignore_errors=True)
                status, stdout, calls = self.run_stress(text, nice=nice)
                self.assertEqual(status, 0, stdout)
                self.assertEqual(calls[1]["nice"], own, "the build keeps the caller's priority")
                self.assertEqual(calls[2]["nice"], expected)
                summary = json.loads((next((self.cache / "stress").iterdir()) / "summary.json").read_text())
                self.assertEqual(summary["nice"], expected)

    def test_max_fails_stops_the_run_and_ignores_the_tests_the_stop_killed(self):
        output = ("        FAIL [   0.002s] [1/50] (1/2) probe one\n"
                  "        PASS [   0.002s] [1/50] (2/2) probe two\n"
                  "        FAIL [   0.002s] [2/50] (1/2) probe one\n")
        on_term = ("     SIGTERM [   0.300s] [2/50] (2/2) probe two\n"
                   "     Summary [   0.400s] 2/50 stress run iterations: 0 passed, 2 failed; cancelled due to signal\n")
        started = time.monotonic()
        status, stdout, _ = self.run_stress(output, stress_count=50, max_fails="2", on_term=on_term)
        self.assertLess(time.monotonic() - started, 20, "the runner stopped nextest")
        self.assertEqual(status, 100)
        self.assertIn("2/50 iterations (2 failed), 2 tests, LOAD=0, STALL=0: 1 passed, 2 failed", stdout)
        self.assertIn("; stopped early: MAX_FAILS=2 reached", stdout)
        self.assertNotIn("SIGTERM ×", stdout, "the test the stop killed is not a failure")
        summary = json.loads((next((self.cache / "stress").iterdir()) / "summary.json").read_text())
        self.assertEqual((summary["stopped"], summary["max_fails"], summary["failed"]), ("max_fails", 2, 2))

    def test_the_time_budget_stops_a_clean_run_as_incomplete(self):
        # Agents read the exit code: 40/200 clean iterations is not the proof COUNT=200 asked for.
        output = "        PASS [   0.002s] [1/200] (1/1) probe one\n"
        on_term = ("  Cancelling due to signal: 1 test still running\n"
                   "     SIGTERM [   1.092s] [2/200] (1/1) probe one\n")
        with mock.patch.object(stress, "SECONDS_PER_MINUTE", 0.5):
            status, stdout, _ = self.run_stress(output, stress_count=200, max_minutes=1, on_term=on_term)
        self.assertEqual(status, stress.INCOMPLETE_EXIT, stdout)
        self.assertIn("1/200 iterations (0 failed), 1 test, LOAD=0, STALL=0: 1 passed, 0 failed", stdout)
        self.assertIn("; stopped early: MAX_MINUTES=1 time budget", stdout)
        self.assertIn("INCOMPLETE: no failure in 1 of 200 iterations", stdout)
        summary = json.loads((next((self.cache / "stress").iterdir()) / "summary.json").read_text())
        self.assertEqual((summary["stopped"], summary["exit_code"]), ("time_budget", stress.INCOMPLETE_EXIT))

    def test_a_budget_that_fires_before_any_result_is_incomplete_not_unparsed(self):
        on_term = "     SIGTERM [  30.000s] [1/200] (1/1) probe one\n"
        with mock.patch.object(stress, "SECONDS_PER_MINUTE", 0.5):
            status, stdout, _ = self.run_stress("", stress_count=200, max_minutes=1, on_term=on_term)
        self.assertEqual(status, stress.INCOMPLETE_EXIT, stdout)
        self.assertNotIn("no test status line was recognised", stdout)

    def test_a_real_failure_read_after_the_time_budget_fails_the_run(self):
        output = "        PASS [   0.002s] [1/200] (1/1) probe one\n"
        on_term = ("        FAIL [   0.010s] [2/200] (1/1) probe one\n"
                   "  stderr ───\n    thread 'one' panicked at src/lib.rs:4:1:\n    boom\n")
        with mock.patch.object(stress, "SECONDS_PER_MINUTE", 0.5):
            status, stdout, _ = self.run_stress(output, stress_count=200, max_minutes=1, on_term=on_term)
        self.assertEqual(status, 100, stdout)
        self.assertIn("1 passed, 1 failed; failures: src/lib.rs:4 ×1; stopped early: MAX_MINUTES=1", stdout)

    def test_without_load_nothing_is_pinned(self):
        status, _, calls = self.run_stress(OUTPUT, exit_code=100, load_cores="1")
        self.assertEqual(status, 100)
        if hasattr(os, "sched_getaffinity"):
            self.assertEqual(calls[2]["affinity"], sorted(os.sched_getaffinity(0)))

    def test_a_busy_host_is_reported_before_the_run_and_on_a_failed_summary(self):
        self.host = {"load1": 112.4, "cpus": 32,
                     "busiest": [{"command": "yes", "processes": 64, "cpu_percent": 6387}]}
        status, stdout, _ = self.run_stress(OUTPUT, exit_code=100)
        self.assertEqual(status, 100)
        self.assertTrue(stdout.startswith("[test-stress] WARNING: host load is 112.4 on 32 CPUs (3.5x); "
                                          "busiest commands: yes ×64 (6387% CPU)."), stdout)
        self.assertIn("; NOTE: host load was 112.4 on 32 CPUs at the start", stdout)
        summary = json.loads((next((self.cache / "stress").iterdir()) / "summary.json").read_text())
        self.assertEqual(summary["host_load"], self.host)

    def test_nextest_without_stress_support_fails_before_the_build(self):
        with self.assertRaisesRegex(RuntimeError, "no --stress-count"):
            self.run_stress("", help_text="--retries <N>")
        calls = [json.loads(line)["argv"][:2] for line in self.log.read_text().splitlines()]
        self.assertEqual(calls, [["nextest", "run"]], "nothing is built when stress mode is unsupported")

    def test_callback_fixture_is_required_only_when_listed_tests_use_it(self):
        non_callback = json.dumps({"rust-suites": {"intent-services": {
            "package-name": "intent-services", "binary-name": "intent_services",
            "binary-id": "intent-services",
            "testcases": {
                "claude_account_models::tests::mtime": {
                    "ignored": False, "filter-match": {"status": "matches"},
                },
                "agent_manager::repository_origin::callback_delivery::tests::delivery": {
                    "ignored": False, "filter-match": {"status": "mismatch", "reason": "expression"},
                },
            },
        }}})
        text = "        PASS [   0.002s] [1/1] (1/1) intent-services claude_account_models::tests::mtime\n"
        status, _, calls = self.run_stress(
            text, stress_count=1, listed=non_callback,
            filterset="test(claude_account_models::tests::)",
            callback_identity=mock.Mock(side_effect=AssertionError("must not require callback fixture")),
        )
        self.assertEqual(status, 0)
        self.assertEqual([c["argv"][:2] for c in calls],
                         [["nextest", "run"], ["nextest", "list"], ["nextest", "run"]])

        callback_listed = json.dumps({"rust-suites": {"intent-acp": {
            "package-name": "intent-acp", "binary-name": "intent_acp",
            "binary-id": "intent-acp",
            "testcases": {
                "callback_registration::tests::registers": {
                    "ignored": False, "filter-match": {"status": "matches"},
                },
            },
        }}})
        # Missing fixture fails fast before running stress iterations.
        self.log.unlink()
        with mock.patch.dict(os.environ, {"INTENT_ACP_CALLBACK_ADAPTER_FIXTURE": "",
                                          "HOME": str(self.root / "home")}):
            with self.assertRaisesRegex(RuntimeError, "INTENT_ACP_CALLBACK_ADAPTER_FIXTURE"):
                self.run_stress("", stress_count=1, listed=callback_listed,
                                filterset="test(callback_registration::tests::)")
        calls = [json.loads(line)["argv"][:3] for line in self.log.read_text().splitlines()]
        self.assertEqual(calls, [["nextest", "run", "--help"], ["nextest", "list", "--workspace"]])

        # Valid fixture is exported into the stress run environment.
        self.log.unlink()
        fixture_root = str(self.root / "verified-callback")
        text = "        PASS [   0.002s] [1/1] (1/1) intent-acp callback_registration::tests::registers\n"
        status, _, calls = self.run_stress(
            text, stress_count=1, listed=callback_listed,
            filterset="test(callback_registration::tests::)",
            callback_identity=lambda _dir: {"root": fixture_root, "manifest": "ok"},
        )
        self.assertEqual(status, 0)
        self.assertEqual(calls[2]["callback_fixture"], fixture_root)

    def test_exit_without_a_test_failure_is_not_reported_as_clean(self):
        status, stdout, _ = self.run_stress("error: no tests to run\n", exit_code=4)
        self.assertEqual(status, 4)
        self.assertIn("0 passed, 0 failed; ERROR: exited 4 without a test failure", stdout)

    def test_a_load_worker_that_dies_mid_run_invalidates_the_run(self):
        # e.g. the fsync writer hitting ENOSPC while nextest is still running.
        text = "".join(f"        PASS [   0.002s] [{i}/3] (1/1) probe one\n" for i in (1, 2, 3))
        failing_writer = "import sys; sys.stderr.write('No space left on device'); sys.exit(28)"
        with mock.patch.object(stress, "FSYNC_WRITER", failing_writer):
            status, stdout, _ = self.run_stress(text, load="1", load_cpus=1, sleep=1)
        self.assertEqual(status, stress.INVALID_EXIT)
        self.assertIn("3 passed, 0 failed; INVALID: 1 load worker(s) stopped early", stdout)
        record = next((self.cache / "stress").iterdir())
        self.assertIn("No space left on device", (record / "load.err").read_text())
        summary = json.loads((record / "summary.json").read_text())
        self.assertEqual(summary["exit_code"], stress.INVALID_EXIT)
        self.assertEqual(len(summary["load_failures"]), 1)
        self.assertIn("exited 28", summary["load_failures"][0])

    # A timing test that, like intentd#2917's reclaim test, fails when one gap
    # between two steps exceeds its margin. Its loop (1 s) outlasts the longest
    # gap between stalls (1.5 x 300 ms), so a stall always lands inside it; the
    # 1 s margin leaves a loaded CI host room in the control run.
    TIMING_TEST = ("import time\n"
                   "last = time.monotonic()\n"
                   "for _ in range(20):\n"
                   "    time.sleep(0.05); now = time.monotonic()\n"
                   "    if now - last > {margin}: raise SystemExit('gap %.2fs' % (now - last))\n"
                   "    last = now\n")
    TIMING_OUTPUT = "        STATUS [   0.600s] [1/1] (1/1) probe timing\n"

    @unittest.skipUnless(sys.platform.startswith("linux"), "stalls find processes through /proc")
    def test_stalls_reproduce_a_timing_flake_that_a_wider_margin_survives(self):
        for margin, expected in ((1.0, 1), (4.0, 0)):
            with self.subTest(margin=margin):
                status, stdout, _ = self.run_stress(
                    self.TIMING_OUTPUT, test_code=self.TIMING_TEST.format(margin=margin),
                    stall="1", stall_ms=1500, stall_every_ms=300)
                self.assertEqual(status, expected, stdout)
                line = next(line for line in stdout.splitlines() if "] stress:" in line)
                self.assertRegex(line, r"LOAD=0, STALL=1 \(1500 ms pauses every ~300 ms, \d+ stalls?, "
                                       r"longest \d+ ms\): " + ("0 passed, 1 failed" if expected else
                                                                "1 passed, 0 failed$"))
                self.assertIn("LOAD=0, STALL=1 (1500 ms pauses every ~300 ms); running", stdout)
                record = max((self.cache / "stress").iterdir(), key=lambda path: path.stat().st_mtime)
                summary = json.loads((record / "summary.json").read_text())
                self.assertEqual((summary["stall"], summary["stall_ms"], summary["stall_every_ms"],
                                  summary["stall_failures"]), (True, 1500, 300, []))
                self.assertGreaterEqual(summary["stalls"], 1)
                stalls = stress.read_stalls(record / "stall.log")
                self.assertEqual(len(stalls), summary["stalls"])
                self.assertTrue(all(stall["held_ms"] >= 1500 for stall in stalls), stalls)

    def test_the_same_timing_test_passes_without_stalls(self):
        status, stdout, _ = self.run_stress(self.TIMING_OUTPUT, test_code=self.TIMING_TEST.format(margin=1.0))
        self.assertEqual(status, 0, stdout)
        self.assertIn("LOAD=0, STALL=0: 1 passed, 0 failed", stdout)

    @unittest.skipUnless(sys.platform.startswith("linux"), "stalls find processes through /proc")
    def test_a_stall_run_in_which_no_stall_froze_a_test_is_invalid(self):
        text = "".join(f"        PASS [   0.002s] [{i}/3] (1/1) probe one\n" for i in (1, 2, 3))
        status, stdout, _ = self.run_stress(text, stall="1", stall_every_ms=600000)
        self.assertEqual(status, stress.INVALID_EXIT)
        self.assertIn("STALL=1 (1000 ms pauses every ~600000 ms, 0 stalls): 3 passed, 0 failed; "
                      "INVALID: no stall froze a test process", stdout)
        summary = json.loads((next((self.cache / "stress").iterdir()) / "summary.json").read_text())
        self.assertEqual((summary["exit_code"], summary["stalls"]), (stress.INVALID_EXIT, 0))

    # A test that, like the E2B lifecycle test of intentd#3860, hangs until
    # nextest kills it, after writing its folder to the record the way
    # record_test_tempdir does (packages/intentd/crates/intentd-test-support/
    # src/tempdir_record.rs, whose unit test pins the same line format).
    HANGING_TEST = (
        "import os, pathlib, time\n"
        "folder = pathlib.Path(os.environ['FAKE_TEST_ROOT']) / 'itd-hang-x'\n"
        "(folder / 'head').mkdir(parents=True)\n"
        "(folder / '.git').mkdir()\n"
        "(folder / 'daemon.log').write_text(''.join(f'daemon line {n}\\n' for n in range(1, 301)))\n"
        "(folder / 'head' / 'head.log').write_text('head started\\nwaiting on git helper\\n')\n"
        "(folder / '.git' / 'skipped.log').write_text('not a test log\\n')\n"
        "fields = [os.environ[name] for name in ('NEXTEST_STRESS_CURRENT', 'NEXTEST_BINARY_ID', 'NEXTEST_TEST_NAME')]\n"
        "with open(os.environ['INTENTD_TEST_TEMPDIR_RECORD'], 'a') as record:\n"
        "    record.write('\\t'.join([*fields, str(os.getpid()), str(folder)]) + '\\n')\n"
        "time.sleep(600)\n")

    def test_a_timed_out_run_prints_its_kept_folder_and_log_tails(self):
        kept = self.root / "kept"
        kept.mkdir()
        with mock.patch.dict(os.environ, {"FAKE_TEST_ROOT": str(kept), "FAKE_CARGO_TEST_TIMEOUT": "0.5",
                                          "FAKE_CARGO_WAIT_FOR_RECORD": "1", "FAKE_CARGO_TEST_NAME": "hang"}):
            status, stdout, _ = self.run_stress("        STATUS [   1.000s] [1/1] (1/1) probe hang\n",
                                                test_code=self.HANGING_TEST, stress_count=1)
        self.assertEqual(status, 1, stdout)
        folder = kept / "itd-hang-x"
        self.assertIn(f"[test-stress] TIMEOUT [1/1] probe hang: kept temp folder {folder}\n"
                      f"--- daemon.log tail ({folder / 'daemon.log'}, last 200 lines) ---\n"
                      "daemon line 101\n", stdout)
        self.assertIn("daemon line 300\n", stdout)
        self.assertNotIn("daemon line 100\n", stdout)
        self.assertIn(f"--- head.log tail ({folder / 'head' / 'head.log'}, last 2 lines) ---\n"
                      "head started\nwaiting on git helper\n", stdout)
        self.assertNotIn("skipped.log", stdout)
        self.assertIn("0 passed, 1 failed; failures: TIMEOUT ×1; 1 killed run kept 1 temp folder", stdout)
        self.assertLess(stdout.index("kept temp folder"), stdout.index("] stress:"),
                        "the evidence comes before the summary line")
        record = next((self.cache / "stress").iterdir())
        self.assertIn("daemon line 300\n", (record / "killed.txt").read_text())
        summary = json.loads((record / "summary.json").read_text())
        self.assertEqual(len(summary["killed"]), 1)
        killed = summary["killed"][0]
        self.assertEqual((killed["iteration"], killed["binary"], killed["test"], killed["status"]),
                         (1, "probe", "hang", "TIMEOUT"))
        self.assertEqual([(f["path"], f["kept"], f["exists"], f["logs"]) for f in killed["folders"]],
                         [(str(folder), str(folder), True,
                           [str(folder / "daemon.log"), str(folder / "head" / "head.log")])])

    def killed(self, output, record_text):
        record = self.root / "tempdirs.tsv"
        record.write_text(record_text)
        return stress.killed_report("test-stress", stress_tally(output), record, self.root / "killed.txt")

    def test_only_the_first_killed_run_of_a_test_prints_its_log_tails(self):
        first, second = self.root / "itd-1", self.root / "itd-2"
        for folder in (first, second):
            folder.mkdir()
            (folder / "daemon.log").write_text(f"{folder.name} stuck\n")
        output = ("     TIMEOUT [  9.000s] [1/3] (1/1) probe hang\n"
                  "        PASS [  0.100s] [2/3] (1/1) probe hang\n"
                  "     TIMEOUT [  9.000s] [3/3] (1/1) probe hang\n")
        printed, full, killed = self.killed(output, f"0\tprobe\thang\t1\t{first}\n2\tprobe\thang\t3\t{second}\n")
        self.assertEqual(printed, f"[test-stress] TIMEOUT [1/3] probe hang: kept temp folder {first}\n"
                                  f"--- daemon.log tail ({first / 'daemon.log'}, last 1 lines) ---\nitd-1 stuck\n"
                                  f"[test-stress] TIMEOUT [3/3] probe hang: kept temp folder {second}; "
                                  f"log tails in {self.root / 'killed.txt'}\n")
        self.assertIn("itd-2 stuck\n", full)
        self.assertEqual([entry["iteration"] for entry in killed], [1, 3])

    def test_a_folder_the_panic_hook_moved_is_found_and_odd_logs_are_safe(self):
        # SIGABRT after a panic (a double panic, panic=abort): the hook ran
        # first and renamed the folder to failed-<name>.
        original = self.root / "itd-abort"
        moved = self.root / "failed-itd-abort"
        moved.mkdir()
        (moved / "daemon.log").write_text("x" * (stress.KILLED_LINE_CHARS + 5) + "\n")
        os.mkfifo(moved / "blocked.log")  # opening it would block the runner
        printed, _, killed = self.killed("    SIGABRT [  0.100s] [1/1] (1/1) probe boom\n",
                                         f"0\tprobe\tboom\t1\t{original}\n")
        self.assertEqual(printed, f"[test-stress] SIGABRT [1/1] probe boom: kept temp folder {moved} "
                                  "(moved there by the panic hook)\n"
                                  f"--- daemon.log tail ({moved / 'daemon.log'}, last 1 lines) ---\n"
                                  f"{'x' * stress.KILLED_LINE_CHARS}… (5 more characters)\n")
        self.assertEqual(killed[0]["folders"][0]["logs"], [str(moved / "daemon.log")])

    def test_a_run_killed_by_a_signal_nextest_has_no_name_for_is_reported(self):
        # nextest names twelve signals; any other (SIGBUS is 7) prints as "ABORT SIG <number>".
        gone = self.root / "itd-gone"
        report, _, _ = self.killed("ABORT SIG 10 [  0.004s] [1/1] (1/1) probe bus\n", f"0\tprobe\tbus\t1\t{gone}\n")
        self.assertEqual(report, f"[test-stress] ABORT SIG 10 [1/1] probe bus: temp folder {gone} is gone\n")

    def test_only_killed_runs_are_reported_and_missing_folders_say_so(self):
        gone = self.root / "itd-gone"
        failed = self.root / "itd-failed"
        failed.mkdir()
        report, _, killed = self.killed(OUTPUT, f"1\tprobe\tflaky\t7\t{gone}\n"   # [2/3] TIMEOUT, folder deleted
                                                f"0\tprobe\tflaky\t8\t{failed}\n"  # [1/3] FAIL: the panic hook reports it
                                                "not\ta record line\n")
        self.assertEqual(report, f"[test-stress] TIMEOUT [2/3] probe flaky: temp folder {gone} is gone\n")
        self.assertEqual(killed, [{"iteration": 2, "binary": "probe", "test": "flaky", "status": "TIMEOUT",
                                   "folders": [{"path": str(gone), "pid": 7, "exists": False, "logs": []}]}])
        report, _, _ = self.killed(OUTPUT, "")
        self.assertEqual(report, "[test-stress] TIMEOUT [2/3] probe flaky: no test temp folder was recorded "
                                 "(the test makes none through test_tempdir / record_test_tempdir)\n")

    def test_a_log_larger_than_the_read_window_drops_its_cut_first_line(self):
        log = self.root / "daemon.log"
        line = "x" * 99 + "\n"
        log.write_text(line * (stress.KILLED_LOG_TAIL_BYTES // len(line) + 10) + "last\n")
        tail = stress.log_tail(log, lines=3)
        self.assertEqual(tail, f"--- daemon.log tail ({log}, last 3 lines) ---\n{line}{line}last\n")
        whole = (stress.KILLED_LOG_TAIL_BYTES - len("last\n")) // len(line) + 1
        self.assertEqual(len(stress.log_tail(log, lines=10**6).splitlines()) - 1, whole,
                         "only whole lines from the window")

    def test_real_gate_provides_every_helper_stress_mode_uses(self):
        for name in vars(self.fake_gate()):
            self.assertTrue(hasattr(gate, name), name)


class ArgumentTests(unittest.TestCase):
    def main(self, *argv):
        base = ["resumable_nextest.py", "--repo-root", ".", "--intentd-dir", "x", "--cache-dir", "c",
                "--build-jobs", "1", "--test-threads", "1"]
        with mock.patch.object(sys, "argv", base + list(argv)), \
                mock.patch("nextest_stress.run_stress", return_value=7) as run_stress, \
                contextlib.redirect_stderr(io.StringIO()) as stderr:
            try:
                status = gate.main()
            except SystemExit as error:
                status = error.code
        return status, run_stress, stderr.getvalue()

    def test_stress_dispatches_with_parsed_options(self):
        status, run_stress, _ = self.main("--filterset", "test(/a/)", "--stress-count", "20",
                                          "--load", "1", "--load-cpus", "8", "--load-cores", "4")
        self.assertEqual(status, 7)
        args = run_stress.call_args.args[0]
        self.assertEqual((args.stress_count, args.load, args.load_cpus, args.load_cores, args.filterset),
                         (20, "1", 8, "4", "test(/a/)"))
        self.assertEqual((args.stall, args.stall_ms, args.stall_every_ms), ("0", None, None))
        self.assertIsNone(args.features)
        _, run_stress, _ = self.main("--filterset", "test(/a/)", "--stress-count", "2",
                                     "--features", "intent-store/postgres")
        self.assertEqual(run_stress.call_args.args[0].features, "intent-store/postgres")
        _, run_stress, _ = self.main("--filterset", "test(/a/)", "--stress-count", "2", "--load-cores", "all")
        self.assertEqual(run_stress.call_args.args[0].load_cores, "all")
        _, run_stress, _ = self.main("--filterset", "test(/a/)", "--stress-count", "2")
        args = run_stress.call_args.args[0]
        self.assertIsNone(args.load_cores)
        self.assertEqual((args.max_fails, args.max_minutes, args.nice, args.load_io_mbps), (None,) * 4,
                         "the runner owns the defaults")
        _, run_stress, _ = self.main("--filterset", "test(/a/)", "--stress-count", "2", "--max-fails", "all",
                                     "--max-minutes", "0", "--nice", "19", "--load", "1", "--load-io-mbps", "0")
        args = run_stress.call_args.args[0]
        self.assertEqual((args.max_fails, args.max_minutes, args.nice, args.load_io_mbps), ("all", 0, 19, 0))

    def test_stall_options_dispatch_and_need_linux(self):
        argv = ("--filterset", "test(/a/)", "--stress-count", "2", "--stall", "1",
                "--stall-ms", "1100", "--stall-every-ms", "300")
        with mock.patch("nextest_stress.stall_supported", return_value=True):
            status, run_stress, _ = self.main(*argv)
        self.assertEqual(status, 7)
        args = run_stress.call_args.args[0]
        self.assertEqual((args.stall, args.stall_ms, args.stall_every_ms), ("1", 1100, 300))
        with mock.patch("nextest_stress.stall_supported", return_value=False):
            status, run_stress, stderr = self.main(*argv)
        self.assertEqual(status, 2)
        self.assertIn("needs Linux", stderr)
        run_stress.assert_not_called()

    def test_bad_stress_arguments_are_refused(self):
        for argv, message in ((("--stress-count", "5"), "needs --filterset"),
                              (("--filterset", "test(/a/)", "--stress-count", "0"), "positive integer"),
                              (("--filterset", "test(/a/)", "--stress-count", "x"), "positive integer"),
                              (("--filterset", "test(/a/)", "--load", "1"), "need --stress-count"),
                              (("--filterset", "test(/a/)", "--load-cores", "2"), "need --stress-count"),
                              (("--filterset", "test(/a/)", "--stress-count", "2", "--load-cores", "0"),
                               "positive integer"),
                              (("--filterset", "test(/a/)", "--stress-count", "2", "--load-cores", "half"),
                               "positive integer"),
                              (("--filterset", "test(/a/)", "--stall", "1"), "need --stress-count"),
                              (("--filterset", "test(/a/)", "--stall-ms", "5"), "need --stress-count"),
                              (("--filterset", "test(/a/)", "--stress-count", "2", "--stall", "2"),
                               "invalid choice"),
                              (("--filterset", "test(/a/)", "--stress-count", "2", "--stall-every-ms", "0"),
                               "positive integer"),
                              (("--filterset", " ", "--stress-count", "2"), "filterset expression"),
                              (("--filterset", "test(/a/)", "--max-fails", "3"), "need --stress-count"),
                              (("--filterset", "test(/a/)", "--stress-count", "2", "--max-fails", "0"),
                               "positive integer"),
                              (("--filterset", "test(/a/)", "--stress-count", "2", "--max-minutes", "-1"),
                               "integer from 0"),
                              (("--filterset", "test(/a/)", "--stress-count", "2", "--nice", "20"),
                               "integer from 0 to 19"),
                              (("--filterset", "test(/a/)", "--stress-count", "2", "--load-io-mbps", "x"),
                               "integer from 0")):
            with self.subTest(argv=argv):
                status, run_stress, stderr = self.main(*argv)
                self.assertEqual(status, 2)
                self.assertIn(message, stderr)
                run_stress.assert_not_called()


if __name__ == "__main__":
    unittest.main()
