"""Stress mode for scripts/resumable_nextest.py (`make test-stress`).

Repeats one nextest filterset COUNT times with retries off, optionally under a
built-in CPU and disk load and/or random stalls (every test process frozen
with SIGSTOP for a fixed pause, then resumed, the way a briefly frozen CI
runner behaves), and prints one summary line: iterations, passes, failures and
the distinct panic locations of the failures.

The load stays inside the run that asked for it: on Linux the spinners, the
fsync writer and the tests under stress are pinned to the same LOAD_CORES CPUs
(default a quarter of the CPUs this process may use, at least two), so other
workspaces on a shared dev host keep the rest. The spinners still outnumber
those cores 2:1, so the tests see the same contention a whole-host load gave
them. LOAD_CORES=all restores the whole-host load. A host already loaded well
past its CPU count is reported before the run (scripts/host_load.py) and again
on the summary line when the run failed.

Concurrent runs share the host instead of stacking (on 2026-12-20 five runs put
80 spinners on the same 8 CPUs of a 32-CPU host, at load 140):
- A pinned run claims its CPUs with one flock per CPU under
  CACHE_DIR/stress-cpus, from the top half of the host, and waits, naming the
  holders, while too few are free. A dead runner's locks drop with it.
- The tests, spinners and fsync writer run at NICE (default 10). They share one
  nice value, so the tests contend with the load as before, but intentd's
  agent CLIs (nice 5) and the daemon now outrank the whole run.
- The fsync writer is held to LOAD_IO_MBPS (default 32 MB/s; 0 = unbounded):
  unbounded, one writer took 249 of the disk's 374 MB/s and stalled every
  fsync on the host.
- The run stops once MAX_FAILS test runs failed (default 10; all = never) or
  after MAX_MINUTES (default 60; 0 = no limit). nextest's --max-fail counts per
  stress iteration, so the runner stops nextest itself (halting STALL=1 first,
  so no test is frozen when the stop arrives). A test that stop kills (SIGTERM,
  or SIGKILL after nextest's grace period) is not counted; every other result,
  failures included, still is. The summary says why the run ended early, and a
  run the time budget cut short without a failure exits INCOMPLETE_EXIT (6),
  not 0: fewer iterations than COUNT are not the evidence COUNT asked for.
- LOAD_CORES=all claims nothing and loads every CPU, so it still stacks on
  other runs: keep it for a quiet host. Claims drop the moment the runner dies,
  even if its tests outlive it for a moment.

It reuses the gate's fixture preparation, caller environment and isolated Cargo
outputs, so fixture tests behave as under `make test-select`. It never reads
or writes the resume journal or completion markers: a stress pass is not
evidence that `RESUME=1 make test` may skip a test.

A filter that selects no runnable test fails before the run (exit 4), naming
the FEATURES knob: a test behind a Cargo feature (the Postgres store tests are
behind intent-store/postgres) compiles to an empty binary without it, and a
stress run of nothing once "passed".

A test nextest kills (TIMEOUT, or a signal) never runs the panic hook that
prints a failed test's kept folder and daemon log, so the run names a record
file in INTENTD_TEST_TEMPDIR_RECORD: every test temp folder (intentd's
test_tempdir helpers, intentd-test-support's record_test_tempdir) adds a line
to it. After the run, each killed iteration's folders are printed with the
tails of their log files (each test's first killed run in full, the rest in
killed.txt), and listed under "killed" in summary.json.

Output and a summary are kept under CACHE_DIR/stress/<id>/ (output.log,
summary.txt, summary.json, tempdirs.tsv, killed.txt); the id directory is
removed after seven days. The kept test folders are not: delete them when done.
summary.json names the tested intentd tree ("intentd": path, head, branch, and
dirty when tracked files differ from head), and
the run prints it next to the summary, so a record ties to a commit.
"""

from __future__ import annotations

import contextlib
try:
    import fcntl
except ImportError:  # Windows: no claims, no pinning either
    fcntl = None
import json
import os
from pathlib import Path
import random
import re
import shlex
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import threading
import time
import uuid

if __package__:
    from . import host_load
    from . import required_features
elif __name__ != "__main__":
    import host_load
    import required_features
# else: the --stall-helper process, which runs this file in isolated mode
# (python -I, so scripts/ is not on sys.path) and never reports host load.

# A status line of nextest's human reporter in stress mode, e.g.
# "        FAIL [   0.002s] [3/6] (2/2) crate::binary module::test". Statuses
# can contain spaces ("FAIL + LEAK").
STATUS_RE = re.compile(
    r"^\s*(?P<status>[A-Z][A-Z0-9 +-]*?)\s+\[[^\]]*\]\s+\[\s*(?P<iteration>\d+)/(?P<total>\d+|∞|inf\w*)\]\s+"
    r"(?:\(\d+/\d+\)\s+)?(?P<binary>\S+)\s+(?P<test>\S.*?)\s*$"
)
# nextest's own iteration totals, cross-checked against the per-run tally.
SUMMARY_RE = re.compile(
    r"^\s*Summary\s+\[[^\]]*\]\s+(?P<done>\d+)/(?P<total>\d+) stress run iterations?: "
    r"(?P<passed>\d+) passed(?:, (?P<failed>\d+) failed)?")
# nextest colors its output on a TTY (saved scripts are PTY-backed).
ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
# nextest 0.9.143 final statuses: PASS, LEAK (passed but leaked handles),
# TIMEOUT-PASS/TMPASS (slow-timeout configured to pass); everything else that
# is not progress (SLOW, START, TERMINATING, ...) is a failure: FAIL, FAIL + LEAK,
# LEAK-FAIL/LKFAIL, XFAIL (could not execute), TIMEOUT, ABORT, SIG*, ABORT SIG <n>.
PASS_STATUSES = {"PASS", "LEAK", "TIMEOUT-PASS", "TMPASS"}
# How nextest reports a test the runner's own SIGTERM stopped (SIGKILL once its grace period ran out).
STOP_STATUSES = {"SIGTERM", "SIGKILL"}
PROGRESS_PREFIXES = ("SLOW", "START", "TERMINATING", "DELAY", "RETRY", "TRY ", "SETUP", "CANCEL", "KILL")
PANIC_RE = re.compile(r"panicked at (?P<file>[^\s:][^:]*):(?P<line>\d+)(?::\d+)?")
LOAD_CHUNK_MB = 64
# A bounded writer's chunk: write, fsync, then sleep to LOAD_IO_MBPS.
LOAD_IO_CHUNK_MB = 16
DEFAULT_IO_MBPS = 32
DEFAULT_NICE = 10
DEFAULT_MAX_FAILS = 10
DEFAULT_MAX_MINUTES = 60
SECONDS_PER_MINUTE = 60
# A waiting run retries its CPU claim this often and repeats who holds them this rarely.
CORE_POLL_SECONDS = 5
CORE_REPORT_SECONDS = 300
MAX_AGE_SECONDS = 7 * 24 * 60 * 60
ID_RE = re.compile(r"^[0-9a-f]{32}$")

# The disk half of LOAD=1: write a chunk, fsync, delete, then sleep so the
# average stays under MB_PER_S (0: no sleep).
FSYNC_WRITER = """import os, sys, time
path, chunk, rate = sys.argv[1], int(sys.argv[2]), float(sys.argv[3])
block = b"\\0" * (1024 * 1024)
while True:
    started = time.monotonic()
    with open(path, "wb") as handle:
        for _ in range(chunk):
            handle.write(block)
        handle.flush()
        os.fsync(handle.fileno())
    os.unlink(path)
    if rate > 0:
        time.sleep(max(0.0, chunk / rate - (time.monotonic() - started)))
"""


class StressTally:
    """Accumulates final statuses and panic locations from streamed output."""

    def __init__(self) -> None:
        # (iteration, binary, test) -> status; the final summary block repeats
        # failure lines, so keying by iteration counts each run once.
        self.runs: dict[tuple[int, str, str], str] = {}
        self.locations: dict[tuple[int, str, str], str] = {}
        self.total_iterations: int | None = None
        self.nextest_summary: tuple[int, int] | None = None
        self._current: tuple[int, str, str] | None = None
        self.failed = 0
        # Runs the runner's own stop killed: not evidence either way.
        self.cancelled: set[tuple[int, str, str]] = set()
        self._cut = False

    def cut(self) -> None:
        """The runner is stopping nextest: a run killed by a signal from now on was killed by that stop."""
        self._cut = True

    def feed(self, line: str) -> None:
        line = ANSI_RE.sub("", line).replace("\r", "")
        summary = SUMMARY_RE.match(line)
        if summary:
            self.nextest_summary = (int(summary["done"]), int(summary["failed"] or 0))
            return
        match = STATUS_RE.match(line)
        if match:
            status = match["status"]
            self._current = None
            if status.startswith(PROGRESS_PREFIXES):
                return
            key = (int(match["iteration"]), match["binary"], match["test"])
            if match["total"].isdigit():
                self.total_iterations = int(match["total"])
            if key in self.runs:
                return
            if self._cut and status in STOP_STATUSES:
                self.cancelled.add(key)
                return
            self.runs[key] = status
            if status not in PASS_STATUSES:
                self.failed += 1
                self._current = key
            return
        if self._current is not None and self._current not in self.locations:
            panic = PANIC_RE.search(line)
            if panic:
                self.locations[self._current] = f"{panic['file']}:{panic['line']}"

    def counts(self) -> dict[str, object]:
        failed_keys = [key for key, status in self.runs.items() if status not in PASS_STATUSES]
        iterations = {key[0] for key in self.runs}
        failed_iterations = {key[0] for key in failed_keys}
        reasons: dict[str, int] = {}
        for key in failed_keys:
            reason = self.locations.get(key) or self.runs[key]
            reasons[reason] = reasons.get(reason, 0) + 1
        # "<binary> <test>" -> runs and failures, for make flake-triage's per-test verdicts.
        by_test: dict[str, dict[str, int]] = {}
        for (_, binary, test), status in self.runs.items():
            entry = by_test.setdefault(f"{binary} {test}", {"runs": 0, "failed": 0})
            entry["runs"] += 1
            entry["failed"] += status not in PASS_STATUSES
        return {
            "iterations": len(iterations),
            "total_iterations": self.total_iterations,
            "failed_iterations": len(failed_iterations),
            "tests": len({key[1:] for key in self.runs}),
            "passed": len(self.runs) - len(failed_keys),
            "failed": len(failed_keys),
            "failures": dict(sorted(reasons.items(), key=lambda item: (-item[1], item[0]))),
            "by_test": dict(sorted(by_test.items())),
            # nextest's (iterations, failed iterations), or None if it printed no summary.
            "nextest_summary": list(self.nextest_summary) if self.nextest_summary else None,
        }


TEMPDIR_RECORD_ENV = "INTENTD_TEST_TEMPDIR_RECORD"
# The same tail the panic hook prints for a failed test's daemon.log.
KILLED_LOG_TAIL_LINES = 200
# Read at most this much of a log's end to find its tail.
KILLED_LOG_TAIL_BYTES = 1024 * 1024
# A longer log line (one huge JSON payload) is cut to this many characters.
KILLED_LINE_CHARS = 4096
KILLED_MAX_LOGS = 5
KILLED_LOG_DEPTH = 4
KILLED_SKIP_DIRS = {".git", ".repo-cache", "node_modules", "target"}
# Where intentd's panic hook moves a failed test's folder (RETAINED_DIR_PREFIX):
# a run killed by SIGABRT after a panic was reported that way first.
RETAINED_DIR_PREFIX = "failed-"


def killed_status(status: str) -> bool:
    """Statuses whose test process was killed, so no in-process hook reported its folder."""
    return status in ("TIMEOUT", "ABORT") or status.startswith(("SIG", "ABORT SIG "))


def read_tempdir_record(path: Path) -> dict[tuple[int, str, str], list[dict[str, object]]]:
    """(iteration, binary, test) -> the folders that run recorded, in creation order.

    Lines are `stress index \\t binary id \\t test name \\t pid \\t path`
    (intentd-test-support's tempdir_record); nextest's stress index counts
    from 0, its status lines from 1.
    """
    runs: dict[tuple[int, str, str], list[dict[str, object]]] = {}
    if not path.is_file():
        return runs
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        fields = line.split("\t", 4)
        if len(fields) != 5 or not fields[0].isdigit():
            continue
        index, binary, test, pid, folder = fields
        runs.setdefault((int(index) + 1, binary, test), []).append(
            {"path": folder, "pid": int(pid) if pid.isdigit() else None})
    return runs


def _regular_file(path: Path) -> bool:
    """Not a symlink, FIFO or socket: opening a FIFO named *.log would block the runner."""
    try:
        return stat.S_ISREG(os.lstat(path).st_mode)
    except OSError:
        return False


def find_logs(folder: Path, depth: int = KILLED_LOG_DEPTH, limit: int = KILLED_MAX_LOGS) -> list[Path]:
    """The folder's log files: every daemon.log, then other *.log newest first, at most `limit`."""
    found: list[Path] = []
    for root, dirs, files in os.walk(folder):
        level = len(Path(root).relative_to(folder).parts)
        dirs[:] = sorted(d for d in dirs if d not in KILLED_SKIP_DIRS) if level < depth else []
        found.extend(Path(root) / name for name in files
                     if name.endswith(".log") and _regular_file(Path(root) / name))

    def order(path: Path):
        try:
            mtime = path.stat().st_mtime
        except OSError:
            mtime = 0.0
        return (path.name != "daemon.log", -mtime, str(path))
    return sorted(found, key=order)[:limit]


def _cut(line: str) -> str:
    if len(line) <= KILLED_LINE_CHARS:
        return line
    return f"{line[:KILLED_LINE_CHARS]}… ({len(line) - KILLED_LINE_CHARS} more characters)"


def log_tail(path: Path, lines: int = KILLED_LOG_TAIL_LINES) -> str:
    """The section the report prints for one log: a header, then its last `lines` lines."""
    try:
        with open(path, "rb") as handle:
            size = handle.seek(0, os.SEEK_END)
            handle.seek(max(0, size - KILLED_LOG_TAIL_BYTES))
            data = handle.read()
    except OSError as error:
        return f"--- {path.name} ({path}) unreadable: {error} ---\n"
    text = data.decode("utf-8", errors="replace").splitlines()
    if size > KILLED_LOG_TAIL_BYTES:
        text = text[1:]  # the first line read is cut
    shown = [_cut(line) for line in text[-lines:]]
    return "\n".join([f"--- {path.name} tail ({path}, last {len(shown)} lines) ---", *shown]) + "\n"


def killed_report(label: str, tally: StressTally, record: Path,
                  full_path: Path) -> tuple[str, str, list[dict[str, object]]]:
    """(what to print, the full report for `full_path`, summary.json entries) for every killed run.

    The printed report shows the log tails of each test's first killed run
    only; later runs of the same test print their folders and point at
    `full_path`, so a 200-iteration run with ten timeouts stays readable.
    """
    recorded = read_tempdir_record(record)
    printed: list[str] = []
    full: list[str] = []
    entries: list[dict[str, object]] = []
    shown_tests: set[tuple[str, str]] = set()
    for key, status in sorted(tally.runs.items()):
        if not killed_status(status):
            continue
        iteration, binary, test = key
        name = f"[{label}] {status} [{iteration}/{tally.total_iterations or '?'}] {binary} {test}"
        with_tails = (binary, test) not in shown_tests
        shown_tests.add((binary, test))
        entry: dict[str, object] = {"iteration": iteration, "binary": binary, "test": test, "status": status,
                                    "folders": []}
        entries.append(entry)
        folders = recorded.get(key, [])
        if not folders:
            line = (f"{name}: no test temp folder was recorded (the test makes none through "
                    "test_tempdir / record_test_tempdir)\n")
            printed.append(line)
            full.append(line)
        for folder in folders:
            path = Path(str(folder["path"]))
            note = ""
            if not path.is_dir():
                retained = path.with_name(RETAINED_DIR_PREFIX + path.name)
                if not retained.is_dir():
                    line = f"{name}: temp folder {path} is gone\n"
                    printed.append(line)
                    full.append(line)
                    entry["folders"].append({**folder, "exists": False, "logs": []})
                    continue
                path, note = retained, " (moved there by the panic hook)"
            logs = find_logs(path)
            entry["folders"].append({**folder, "kept": str(path), "exists": True, "logs": [str(log) for log in logs]})
            line = f"{name}: kept temp folder {path}{note}\n"
            tails = [log_tail(log) for log in logs] or [f"(no *.log in {path})\n"]
            full.extend([line, *tails])
            printed.extend([line, *tails] if with_tails else
                           [line.rstrip("\n") + (f"; log tails in {full_path}\n" if logs else "\n")])
    return "".join(printed), "".join(full), entries


def summary_line(label: str, counts: dict[str, object], conditions: str, status: int | None = 0,
                 host: dict[str, object] | None = None, stopped: str | None = None) -> str:
    total = counts["total_iterations"] or counts["iterations"]
    tests = counts["tests"]
    text = (
        f"[{label}] stress: {counts['iterations']}/{total} iterations "
        f"({counts['failed_iterations']} failed), {tests} test{'' if tests == 1 else 's'}, {conditions}: "
        f"{counts['passed']} passed, {counts['failed']} failed"
    )
    failures = counts["failures"]
    if failures:
        text += "; failures: " + ", ".join(f"{reason} ×{count}" for reason, count in failures.items())
    if stopped:
        text += f"; stopped early: {stopped}"
    reported = counts.get("nextest_summary")
    # A stopped run's nextest totals include the iteration the stop cancelled.
    if reported and not stopped and tuple(reported) != (counts["iterations"], counts["failed_iterations"]):
        text += (f"; WARNING: nextest reported {reported[0]} iterations with {reported[1]} failed, "
                 "so the counts above missed status lines (new nextest output format?)")
    if status is None:
        text += "; ERROR: the run did not complete (see the error above)"
    elif status == UNPARSED_EXIT and not counts["tests"]:
        text += ("; ERROR: nextest exited 0 but no test status line was recognised "
                 "(new nextest output format?), so nothing is counted")
    elif status != 0 and status != INCOMPLETE_EXIT and not failures:
        text += f"; ERROR: exited {status} without a test failure (build, selection or setup; see output above)"
    if host and status != 0:
        text += (f"; NOTE: host load was {host['load1']:g} on {host['cpus']} CPUs at the start "
                 f"(busiest: {host_load.describe_busiest(host['busiest'])}), so timeouts may be co-tenant load")
    return text


# The run's failures and passes are not evidence: the advertised load or
# stalls did not hold.
INVALID_EXIT = 3
# The filter selected no runnable test (nextest's own exit code for an empty run).
NO_TESTS_EXIT = 4
# nextest exited 0 for a selection with tests, but no status line was recognised.
UNPARSED_EXIT = 5
# MAX_MINUTES stopped the run before COUNT iterations, with no failure so far.
INCOMPLETE_EXIT = 6


def selected_tests(listing: str, gate) -> int:
    """Runnable tests (matched, not skipped as ignored) in a `nextest list` JSON listing."""
    members, _ = gate.inventory(listing)
    return sum(1 for meta in members.values() if meta["active"] and not meta["skipped"])
PR_SET_PDEATHSIG = 1


def _libc_prctl():
    """Resolve prctl in the parent: a child between fork and exec must not import."""
    if not sys.platform.startswith("linux"):
        return None
    try:
        import ctypes

        return ctypes.CDLL(None, use_errno=True).prctl
    except (OSError, AttributeError):
        return None


def die_with_parent(parent_pid: int, prctl, death_signal: int = signal.SIGKILL, *,
                    cores: list[int] | None = None, nice: int | None = None):
    """preexec_fn: signal the load process when the runner dies without cleanup (Linux).

    Load workers get SIGKILL; the stall helper gets SIGTERM, which it handles by
    resuming every process it froze before exiting.

    Registering after the runner already died would never fire, so the child
    compares getppid() with the runner's pid after registering and exits if it
    was reparented in that window. A failed registration exits too, rather than
    starting a load process nothing can reap. With `cores`, the process is also
    pinned to them (see pin_to); a failed pin exits rather than load every CPU.
    """
    pin = pin_to(cores, nice)

    def preexec() -> None:
        if pin is not None:
            pin()
        if prctl is None:
            return
        if prctl(PR_SET_PDEATHSIG, death_signal) != 0 or os.getppid() != parent_pid:
            os._exit(1)
    return preexec


def pin_to(cores: list[int] | None, nice: int | None = None):
    """preexec_fn pinning the child (and everything it starts) to `cores` and
    raising its niceness to at least `nice`, or None when there is nothing to do.

    Children inherit both, so pinning nextest pins every test process.
    The cores come from this process's own affinity, so the kernel only refuses
    them if the cpuset shrank meanwhile; the child then exits instead of
    running unconfined (a load worker that exits invalidates the run).
    Niceness is only ever raised: a caller already below the agents stays there.
    """
    if not cores and not nice:
        return None
    cpu_set = frozenset(cores or ())

    def preexec() -> None:
        if nice:
            with contextlib.suppress(OSError):
                os.nice(max(0, nice - os.getpriority(os.PRIO_PROCESS, 0)))
        if cpu_set:
            try:
                os.sched_setaffinity(0, cpu_set)
            except OSError:
                os._exit(1)
    return preexec


def allowed_cpus() -> list[int] | None:
    """The CPU ids this process may run on, or None where affinity cannot be set (macOS)."""
    if not (hasattr(os, "sched_getaffinity") and hasattr(os, "sched_setaffinity")):
        return None
    try:
        return sorted(os.sched_getaffinity(0))
    except OSError:
        return None


def default_load_cores(allowed: int) -> int:
    """A quarter of the usable CPUs, at least two: spinners at 2x these cores plus the
    tests keep the host's own load average under its CPU count."""
    return max(1, min(allowed, max(2, allowed // 4)))


def choose_load_cores(requested: str | None, allowed: list[int] | None = None) -> list[int] | None:
    """The CPUs a LOAD=1 run is confined to, or None for no confinement.

    `requested` is LOAD_CORES: None for the default, "all" to opt out, or a count.
    The highest-numbered CPUs are used: CPU 0 tends to service interrupts, and
    concurrent stress runs in other workspaces then share one set instead of
    each claiming more of the host.
    """
    allowed = allowed_cpus() if allowed is None else allowed
    if not allowed or requested == "all":
        return None
    count = default_load_cores(len(allowed)) if requested is None else int(requested)
    if count >= len(allowed):
        return None
    return allowed[-count:]


class CoreClaim:
    """One flock per claimed CPU; the kernel drops them when the runner dies."""

    def __init__(self, cores: list[int], descriptors: list[int]) -> None:
        self.cores = cores
        self._descriptors = descriptors

    def release(self) -> None:
        for descriptor in self._descriptors:
            with contextlib.suppress(OSError):
                os.close(descriptor)
        self._descriptors = []


def claim_pool(count: int, allowed: list[int]) -> list[int]:
    """The CPUs pinned runs may claim, highest first: the top half of the host, or the top `count`."""
    return list(reversed(allowed[-max(count, len(allowed) // 2):]))


def _lock_path(lock_dir: Path, core: int) -> Path:
    return lock_dir / f"cpu-{core}.lock"


def claim_cores(lock_dir: Path, count: int, allowed: list[int], owner: str) -> CoreClaim | None:
    """Claim `count` free CPUs of the pool without waiting, or None when too few are free."""
    if fcntl is None:
        return CoreClaim(allowed[-count:], [])
    lock_dir.mkdir(parents=True, exist_ok=True)
    stamp = f"pid {os.getpid()} since {time.strftime('%H:%M')}: {owner}\n".encode()
    # One scan at a time: two runs each taking half the free CPUs would both give up.
    with open(lock_dir / "claim.lock", "w") as scan:
        fcntl.flock(scan, fcntl.LOCK_EX)
        claim = CoreClaim([], [])
        try:
            for core in claim_pool(count, allowed):
                descriptor = os.open(_lock_path(lock_dir, core), os.O_RDWR | os.O_CREAT, 0o644)
                try:
                    fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except OSError:
                    os.close(descriptor)
                    continue
                claim._descriptors.append(descriptor)
                os.ftruncate(descriptor, 0)
                os.pwrite(descriptor, stamp, 0)
                claim.cores.append(core)
                if len(claim.cores) == count:
                    claim.cores.sort()
                    return claim
        except BaseException:
            claim.release()
            raise
        claim.release()
        return None


def core_holders(lock_dir: Path, allowed: list[int]) -> list[str]:
    """Who holds the pool's CPUs: one line per run, from the stamps in the held lock files."""
    holders: dict[str, list[int]] = {}
    if fcntl is None:
        return []
    for core in sorted(claim_pool(1, allowed)):
        path = _lock_path(lock_dir, core)
        try:
            descriptor = os.open(path, os.O_RDONLY)
        except OSError:
            continue
        try:
            fcntl.flock(descriptor, fcntl.LOCK_SH | fcntl.LOCK_NB)
            continue  # free
        except OSError:
            stamp = os.pread(descriptor, 512, 0).decode(errors="replace").strip() or "unknown run"
            holders.setdefault(stamp, []).append(core)
        finally:
            os.close(descriptor)
    return [f"CPUs {cpu_list(cores)} by {stamp}" for stamp, cores in holders.items()]


def wait_for_cores(lock_dir: Path, count: int, allowed: list[int], owner: str, label: str,
                   say=print, sleep=time.sleep, clock=time.monotonic) -> CoreClaim:
    """Claim `count` CPUs, waiting while other stress runs hold the pool."""
    began = clock()
    reported = None
    while True:
        claim = claim_cores(lock_dir, count, allowed, owner)
        if claim is not None:
            if reported is not None:
                say(f"[{label}] got CPUs {cpu_list(claim.cores)} after {round(clock() - began)} s")
            return claim
        if reported is None or clock() - reported >= CORE_REPORT_SECONDS:
            reported = clock()
            pool = claim_pool(count, allowed)
            say(f"[{label}] waiting for {count} free CPUs among {cpu_list(pool)} (stress runs share the "
                f"top half of the host); held: {'; '.join(core_holders(lock_dir, allowed)) or 'unknown'}")
        sleep(CORE_POLL_SECONDS)


def cpu_list(cores: list[int]) -> str:
    """Kernel cpulist notation, e.g. [0, 1, 2, 5] -> "0-2,5"."""
    ranges: list[str] = []
    start = previous = None
    for core in sorted(cores):
        if previous is not None and core == previous + 1:
            previous = core
            continue
        if start is not None:
            ranges.append(str(start) if start == previous else f"{start}-{previous}")
        start = previous = core
    if start is not None:
        ranges.append(str(start) if start == previous else f"{start}-{previous}")
    return ",".join(ranges)


def _stop(processes: list[subprocess.Popen]) -> None:
    for process in processes:
        if process.poll() is None:
            process.kill()
    for process in processes:
        with contextlib.suppress(subprocess.TimeoutExpired):
            process.wait(timeout=10)


def exited_early(processes: list[subprocess.Popen]) -> list[str]:
    """Describe load workers that stopped on their own (they never exit while healthy)."""
    return [f"{' '.join(map(str, process.args[:1]))} (pid {process.pid}) exited {process.returncode}"
            for process in processes if process.poll() is not None]


@contextlib.contextmanager
def stress_load(cpus: int, scratch: Path, stderr_path: Path | None = None, cores: list[int] | None = None,
                nice: int | None = None, io_mbps: int = DEFAULT_IO_MBPS):
    """Run `cpus` CPU spinners plus one fsync writer (held to `io_mbps`, 0 = unbounded) for the
    duration, pinned to `cores` and at niceness `nice` if given."""
    processes: list[subprocess.Popen] = []
    preexec = die_with_parent(os.getpid(), _libc_prctl(), cores=cores, nice=nice)
    chunk = LOAD_IO_CHUNK_MB if io_mbps else LOAD_CHUNK_MB
    errors = open(stderr_path, "w", encoding="utf-8") if stderr_path else subprocess.DEVNULL
    try:
        for _ in range(cpus):
            processes.append(subprocess.Popen(
                ["yes"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                stderr=errors, preexec_fn=preexec))
        processes.append(subprocess.Popen(
            [sys.executable, "-I", "-c", FSYNC_WRITER, str(scratch / "load.bin"), str(chunk), str(io_mbps)],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=errors, preexec_fn=preexec))
        yield processes
    finally:
        _stop(processes)
        if stderr_path:
            errors.close()

DEFAULT_STALL_MS = 1000
DEFAULT_STALL_EVERY_MS = 2000
PROC = Path("/proc")
# The processes that run the tests rather than being tests: cargo (or the
# rustup proxy) and cargo-nextest, including its double-spawn intermediate.
# Freezing nextest itself would also stop its timers and job-control handling,
# so only processes below this chain are stalled.
STALL_SPINE = frozenset({"cargo", "cargo-nextest", "rustup"})
# Passes over the process table per stall, so a child forked during one pass
# is frozen by the next; a frozen process forks no more.
STALL_PASSES = 5
# How often the runner checks that the stall helper is still alive.
HELPER_POLL_SECONDS = 0.05


def stall_supported(proc: Path = PROC) -> bool:
    """Stalls find test processes through /proc, so they are Linux only."""
    return (proc / "self" / "stat").is_file()


def parse_stat(text: str) -> tuple[int, str, str, int] | None:
    """(ppid, comm, state, starttime) from /proc/<pid>/stat; comm may contain ")"."""
    head, _, rest = text.rpartition(")")
    fields = rest.split()
    if "(" not in head or len(fields) < 20:
        return None
    try:
        return int(fields[1]), head.partition("(")[2], fields[0], int(fields[19])
    except ValueError:
        return None


def read_processes(proc: Path = PROC) -> dict[int, tuple[int, str, str, int]]:
    table = {}
    for entry in proc.iterdir():
        if not entry.name.isdigit():
            continue
        try:
            parsed = parse_stat((entry / "stat").read_text())
        except OSError:
            continue
        if parsed is not None:
            table[int(entry.name)] = parsed
    return table


def stall_targets(root: int, table: dict[int, tuple[int, str, str, int]]) -> dict[int, int]:
    """pid -> starttime of every live process below the cargo/nextest chain under `root`."""
    children: dict[int, list[int]] = {}
    for pid, (ppid, *_rest) in table.items():
        children.setdefault(ppid, []).append(pid)
    targets = {}
    pending = [(root, True)]
    while pending:
        parent, on_spine = pending.pop()
        for child in children.get(parent, ()):
            _ppid, comm, state, start = table[child]
            child_on_spine = on_spine and comm in STALL_SPINE
            if not child_on_spine and state not in ("Z", "X"):
                targets[child] = start
            pending.append((child, child_on_spine))
    return targets


def signal_same(pid: int, start: int, signum: int, proc: Path = PROC) -> bool:
    """Signal `pid` only while it is still the process that started at `start` (no pid reuse)."""
    try:
        current = parse_stat((proc / str(pid) / "stat").read_text())
    except OSError:
        return False
    if current is None or current[3] != start:
        return False
    try:
        os.kill(pid, signum)
    except OSError:
        return False
    return True


def freeze(root: int, stopped: dict[int, int], proc: Path = PROC) -> None:
    """SIGSTOP every test process under `root`, recording each in `stopped` before signaling it."""
    for _ in range(STALL_PASSES):
        fresh = {pid: start for pid, start in stall_targets(root, read_processes(proc)).items()
                 if pid not in stopped}
        if not fresh:
            return
        for pid, start in fresh.items():
            # Record first: an exit signal landing between the two steps must
            # still find this pid to resume (SIGCONT on a running one is harmless).
            stopped[pid] = start
            if not signal_same(pid, start, signal.SIGSTOP, proc):
                del stopped[pid]


def thaw(stopped: dict[int, int], proc: Path = PROC) -> None:
    for pid, start in list(stopped.items()):
        signal_same(pid, start, signal.SIGCONT, proc)
    stopped.clear()


def resume_all(root: int) -> None:
    """SIGCONT every test process under `root`; harmless for the ones already running."""
    with contextlib.suppress(OSError):
        thaw(stall_targets(root, read_processes()))


def stall_gap(every_ms: int, rng: random.Random) -> float:
    """Seconds until the next stall: uniform in [every/2, 3*every/2], so stalls never merge."""
    return rng.uniform(every_ms / 2, every_ms * 1.5) / 1000


def stall_loop(root: int, pause_ms: int, every_ms: int, log, proc: Path = PROC,
               rng: random.Random | None = None, sleep=time.sleep, clock=time.monotonic) -> None:
    """Freeze the tests under `root` for pause_ms at random intervals until interrupted.

    Logs one JSON line per stall that froze anything; whatever is frozen when
    the loop is interrupted (by SystemExit from a signal) is resumed first.
    """
    rng = rng or random.Random()
    stopped: dict[int, int] = {}
    began = clock()
    try:
        while True:
            sleep(stall_gap(every_ms, rng))
            start = clock()
            freeze(root, stopped, proc)
            frozen = len(stopped)
            if frozen:
                sleep(pause_ms / 1000)
            thaw(stopped, proc)
            if frozen:
                log.write(json.dumps({"at_ms": round((start - began) * 1000), "processes": frozen,
                                      "held_ms": round((clock() - start) * 1000)}) + "\n")
                log.flush()
    finally:
        thaw(stopped, proc)


def stall_main(argv: list[str]) -> int:
    """Entry point of the stall helper process: ROOT_PID PAUSE_MS EVERY_MS LOG."""
    root, pause_ms, every_ms = (int(value) for value in argv[:3])

    def stop(signum, _frame):
        raise SystemExit(0)
    # The runner owns the helper's lifetime: SIGTERM (also the parent-death
    # signal) and SIGHUP resume and exit; a terminal ^C goes to the runner.
    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGHUP, stop)
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    with open(argv[3], "a", encoding="utf-8") as log:
        stall_loop(root, pause_ms, every_ms, log)
    return 0


def read_stalls(log_path: Path) -> list[dict[str, int]]:
    if not log_path.is_file():
        return []
    stalls = []
    for line in log_path.read_text(encoding="utf-8").splitlines():
        with contextlib.suppress(ValueError):
            stalls.append(json.loads(line))
    return stalls


class Stall:
    """STALL=1: a helper process that freezes the run's test processes at random intervals."""

    def __init__(self, pause_ms: int, every_ms: int, record_dir: Path) -> None:
        self.pause_ms = pause_ms
        self.every_ms = every_ms
        self.log_path = record_dir / "stall.log"
        self.err_path = record_dir / "stall.err"
        self.failures: list[str] = []
        self._halted = False
        self._helper: subprocess.Popen | None = None
        self._root: int | None = None

    def halt(self) -> None:
        """Stop stalling for good and resume every test (an early stop is about to SIGTERM nextest)."""
        self._halted = True
        helper, root = self._helper, self._root
        if helper is None or root is None:
            return
        if helper.poll() is None:
            helper.terminate()
            with contextlib.suppress(subprocess.TimeoutExpired):
                helper.wait(timeout=10)
        resume_all(root)

    def settings(self) -> str:
        return f"STALL=1 ({self.pause_ms} ms pauses every ~{self.every_ms} ms)"

    def describe(self) -> str:
        stalls = read_stalls(self.log_path)
        longest = max((stall.get("held_ms", 0) for stall in stalls), default=0)
        text = f"STALL=1 ({self.pause_ms} ms pauses every ~{self.every_ms} ms, {len(stalls)} stall"
        text += "" if len(stalls) == 1 else "s"
        return text + (f", longest {longest} ms)" if stalls else ")")

    def count(self) -> int:
        return len(read_stalls(self.log_path))

    @contextlib.contextmanager
    def attach(self, root: int):
        """Stall the tests under `root` (the nextest command) for the duration."""
        preexec = die_with_parent(os.getpid(), _libc_prctl(), signal.SIGTERM)
        with open(self.err_path, "w", encoding="utf-8") as errors:
            helper = subprocess.Popen(
                [sys.executable, "-I", "-B", str(Path(__file__).resolve()), "--stall-helper",
                 str(root), str(self.pause_ms), str(self.every_ms), str(self.log_path)],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=errors, preexec_fn=preexec)
            self._helper, self._root = helper, root
            # The runner blocks in stream() until nextest exits, so a helper
            # killed mid-stall (e.g. by the OOM killer) is noticed here, not at
            # exit: otherwise its frozen tests would wait for a nextest timeout.
            # Polled, not wait()ed: a blocked wait() would hold Popen's lock.
            stopping = threading.Event()

            def watch() -> None:
                while not stopping.wait(HELPER_POLL_SECONDS):
                    if helper.poll() is not None:
                        if self._halted:
                            return
                        self._helper_died(helper)
                        resume_all(root)
                        return
            watcher = threading.Thread(target=watch, name="stall-helper-watch", daemon=True)
            watcher.start()
            try:
                yield helper
            finally:
                stopping.set()
                watcher.join()
                if helper.poll() is not None:
                    if not self._halted:
                        self._helper_died(helper)
                else:
                    helper.terminate()
                    try:
                        helper.wait(timeout=10)
                    except subprocess.TimeoutExpired:
                        helper.kill()
                        helper.wait()
                # The helper resumes what it froze on SIGTERM; this sweep also
                # covers one killed in the moment before it was stopped.
                resume_all(root)

    def _helper_died(self, helper: subprocess.Popen) -> None:
        failure = f"stall helper (pid {helper.pid}) exited {helper.returncode}"
        if failure not in self.failures:
            self.failures.append(failure)


def prune(stress_dir: Path, now: float | None = None) -> None:
    cutoff = (time.time() if now is None else now) - MAX_AGE_SECONDS
    if not stress_dir.is_dir():
        return
    for entry in stress_dir.iterdir():
        if ID_RE.fullmatch(entry.name) and entry.is_dir() and not entry.is_symlink():
            if entry.stat().st_mtime < cutoff:
                shutil.rmtree(entry, ignore_errors=True)


def usable_cpus() -> int:
    """CPUs this process may run on (affinity-aware), not the whole host's."""
    counter = getattr(os, "process_cpu_count", None)
    if counter is not None:
        return counter() or 1
    with contextlib.suppress(AttributeError, OSError):
        return len(os.sched_getaffinity(0)) or 1
    return os.cpu_count() or 1


def default_load_cpus(cores: list[int] | None = None) -> int:
    """Two spinners per CPU the load may use: the confined cores, else every usable CPU."""
    return 2 * (len(cores) if cores else usable_cpus())


class EarlyStop:
    """Stops nextest once `max_fails` runs failed or `budget` seconds passed; `reason` says which."""

    def __init__(self, max_fails: int | None, max_minutes: int | None) -> None:
        self.max_fails = max_fails
        self.max_minutes = max_minutes
        self.reason: str | None = None
        self._lock = threading.Lock()
        self._finished = False
        # Called before nextest gets SIGTERM: STALL=1 halts, so no test is frozen when it arrives.
        self.before_stop = None

    def describe(self) -> str | None:
        if self.reason == "max_fails":
            return f"MAX_FAILS={self.max_fails} reached"
        if self.reason == "time_budget":
            return f"MAX_MINUTES={self.max_minutes} time budget"
        return None

    def stop(self, reason: str, process: subprocess.Popen, tally: StressTally) -> None:
        with self._lock:
            if self.reason is not None or self._finished or process.poll() is not None:
                return
            self.reason = reason
            tally.cut()
            if self.before_stop is not None:
                with contextlib.suppress(Exception):
                    self.before_stop()
            # nextest cancels on SIGTERM: it signals the running tests and prints its summary.
            with contextlib.suppress(OSError):
                process.terminate()

    @contextlib.contextmanager
    def watch(self, process: subprocess.Popen, tally: StressTally):
        timer = None
        if self.max_minutes:
            timer = threading.Timer(self.max_minutes * SECONDS_PER_MINUTE, self.stop,
                                    ("time_budget", process, tally))
            timer.daemon = True
            timer.start()
        try:
            yield
        finally:
            # nextest's output ended: it finished on its own, so a late timer must not claim the run.
            with self._lock:
                self._finished = True
            if timer is not None:
                timer.cancel()

    def check(self, process: subprocess.Popen, tally: StressTally) -> None:
        if self.max_fails and tally.failed >= self.max_fails:
            self.stop("max_fails", process, tally)


def stream(command: list[str], cwd: Path, env: dict[str, str], log, tally: StressTally,
           during=None, cores: list[int] | None = None, nice: int | None = None,
           early: EarlyStop | None = None) -> int:
    """Run nextest, teeing its output into the tally; `during(pid)` wraps the run (stalls).

    With `cores`, nextest and so every test process it starts is pinned to them;
    with `nice`, they all run at that niceness. `early` may stop the run first.
    """
    process = subprocess.Popen(command, cwd=cwd, env=env, text=True, errors="replace",
                               stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                               preexec_fn=pin_to(cores, nice))
    assert process.stdout is not None
    early = early or EarlyStop(None, None)
    try:
        # Exiting `during` first resumes any frozen test before nextest is told to cancel.
        with during(process.pid) if during else contextlib.nullcontext():
            with early.watch(process, tally):
                for line in process.stdout:
                    log.write(ANSI_RE.sub("", line))
                    sys.stdout.write(line)
                    sys.stdout.flush()
                    tally.feed(line)
                    early.check(process, tally)
            return process.wait()
    except BaseException:
        # Keep draining nextest's output while it cancels: a full pipe would block
        # it before it can clean up the test processes it started.
        process.terminate()
        try:
            rest, _ = process.communicate(timeout=60)
            log.write(rest or "")
            sys.stdout.write(rest or "")
        except subprocess.TimeoutExpired:
            process.kill()
            process.communicate()
        raise


def option(args, name: str, default):
    """A stress knob, or its default when the caller left it unset."""
    value = getattr(args, name, None)
    return default if value is None else value


def tree_dirty(tree: Path) -> bool | None:
    """Whether tracked files differ from HEAD, so the record's head is not all that ran; None if unknown."""
    env = {**os.environ, "GIT_CEILING_DIRECTORIES": str(tree.parent)}
    try:
        result = subprocess.run(["git", "-C", str(tree), "status", "--porcelain", "--untracked-files=no"],
                                env=env, text=True, capture_output=True, timeout=60)
    except (OSError, subprocess.SubprocessError):
        return None
    return bool(result.stdout.strip()) if result.returncode == 0 else None


def run_stress(args, gate) -> int:
    """Run args.filterset args.stress_count times; `gate` is resumable_nextest."""
    label = args.label
    repo_root = Path(args.repo_root).resolve()
    intentd_dir = (repo_root / args.intentd_dir).resolve()
    stress_dir = Path(args.cache_dir).expanduser().resolve() / "stress"
    features = getattr(args, "features", None)
    auto_features, auto_targets = required_features.auto_features_for_filterset(
        intentd_dir, args.filterset, features
    )
    if auto_features:
        features = required_features.merge_features(features, auto_features)
        print(f"[{label}] enabling FEATURES={','.join(auto_features)} "
              f"(required by {', '.join(auto_targets)})", flush=True)
    selection = gate.filterset_selection(args.filterset, features)
    host = host_load.check()
    if host:
        print(host_load.warning(host, label), flush=True)
    env, fixture_identity, _, cargo_config = gate.prepare_test_env(repo_root, intentd_dir, [selection], label)
    tested = {**gate.intentd_identity(intentd_dir), "dirty": tree_dirty(intentd_dir)}
    loaded = args.load == "1"
    load_cores = getattr(args, "load_cores", None)
    allowed = allowed_cpus()
    cores = choose_load_cores(load_cores, allowed) if loaded else None
    cpus = args.load_cpus if args.load_cpus is not None else default_load_cpus(cores)
    nice = option(args, "nice", DEFAULT_NICE)
    nice = max(os.getpriority(os.PRIO_PROCESS, 0), nice) if hasattr(os, "getpriority") else nice
    io_mbps = option(args, "load_io_mbps", DEFAULT_IO_MBPS)
    max_fails = option(args, "max_fails", DEFAULT_MAX_FAILS)
    early = EarlyStop(None if max_fails == "all" else int(max_fails),
                      option(args, "max_minutes", DEFAULT_MAX_MINUTES) or None)
    if not loaded:
        load = "LOAD=0"
    elif cores:
        load = f"LOAD=1 ({cpus} cpu + fsync on {len(cores)} cores)"
    else:
        load = f"LOAD=1 ({cpus} cpu + fsync)"
    prune(stress_dir)
    record_dir = stress_dir / uuid.uuid4().hex
    record_dir.mkdir(parents=True)
    stall = (Stall(args.stall_ms or DEFAULT_STALL_MS, args.stall_every_ms or DEFAULT_STALL_EVERY_MS, record_dir)
             if args.stall == "1" else None)
    tempdir_record = record_dir / "tempdirs.tsv"
    tally = StressTally()
    load_failures: list[str] = []
    status: int | None = None
    gate_lock = None
    claim: CoreClaim | None = None
    with gate.terminate_on_signal():
        try:
            output_args = gate.isolated_output_args(intentd_dir, cargo_config, env)
            gate.apply_storage_policy(output_args, label)
            gate_lock = gate.acquire_gate_lock(output_args)
            print(f"[{label}] {gate.timeout_description(env)}", flush=True)
            # Fail before the build when this nextest cannot stress-test.
            if "--stress-count" not in gate.run(["cargo", "nextest", "run", "--help"], intentd_dir, env):
                raise RuntimeError("this cargo-nextest has no --stress-count; "
                                   "run 'cargo install cargo-nextest --locked' to upgrade")
            # Build (and list) before any load starts, so the load only slows the tests.
            listing = gate.run(["cargo", "nextest", "list", *selection, "--build-jobs", args.build_jobs,
                                "--message-format", "json", *cargo_config, *output_args], intentd_dir, env)
            selected = selected_tests(listing, gate)
            if not selected:
                hint = required_features.missing_features_hint(intentd_dir, selection, env=env) or gate.NO_MATCH_HINT
                print(f"[{label}] ERROR: {shlex.join(selection)} matched no runnable tests, so there is "
                      f"nothing to stress; {hint}", file=sys.stderr, flush=True)
                status = NO_TESTS_EXIT
                return status
            if fixture_identity is None and gate.needs_callback_fixture([selection], [listing]):
                fixture_identity = gate.callback_fixture_identity(intentd_dir)
                gate.apply_callback_fixture_env(env, fixture_identity, label)
            print(f"[{label}] selected {selected} test{'' if selected == 1 else 's'}", flush=True)
            command = [
                "cargo", "nextest", "run", *selection,
                "--retries", "0", "--stress-count", str(args.stress_count), "--no-fail-fast",
                # Never let NEXTEST_NO_TESTS or a profile turn an empty run into a pass.
                "--no-tests", "fail",
                "--failure-output", "immediate", "--success-output", "never",
                # The tally counts one status line per run: never let the
                # environment or a profile hide PASS lines.
                "--status-level", "pass", "--final-status-level", "fail",
                "--build-jobs", args.build_jobs, "--test-threads", args.test_threads,
                *cargo_config, *output_args,
            ]
            (record_dir / "command.json").write_text(json.dumps(command, indent=2) + "\n")
            if cores:
                # Claimed after the build, which the load never slows: only the run holds CPUs.
                claim = wait_for_cores(stress_dir.parent / "stress-cpus", len(cores), allowed,
                                       f"{label} {intentd_dir} {record_dir.name}", label)
                cores = claim.cores
            limits = ", ".join(filter(None, (
                f"nice {nice}" if nice else None,
                f"fsync <= {io_mbps} MB/s" if loaded and io_mbps else None,
                f"stops after {early.max_fails} failed runs" if early.max_fails else None,
                f"or {early.max_minutes} min" if early.max_minutes else None)))
            print(f"[{label}] {load}, {stall.settings() if stall else 'STALL=0'}; "
                  f"running {args.stress_count} iterations with retries off ({limits})", flush=True)
            if cores:
                print(f"[{label}] the load and the tests under stress run on CPUs {cpu_list(cores)} "
                      f"({len(cores)} of {len(allowed)}) so other workspaces keep the rest; "
                      "LOAD_CORES=<n> or LOAD_CORES=all changes that", flush=True)
            elif loaded and allowed is None:
                print(f"[{label}] this platform cannot pin CPUs, so the load spans every CPU", flush=True)
            elif loaded:
                print(f"[{label}] the load spans every CPU (LOAD_CORES={load_cores or len(allowed)}); "
                      "other workspaces on this host will slow down", flush=True)
            run_env = {**env, TEMPDIR_RECORD_ENV: str(tempdir_record)}
            if stall:
                early.before_stop = stall.halt
            with open(record_dir / "output.log", "w", encoding="utf-8") as log, \
                    tempfile.TemporaryDirectory(prefix="load-", dir=stress_dir) as scratch, \
                    (stress_load(cpus, Path(scratch), record_dir / "load.err", cores, nice, io_mbps) if loaded
                     else contextlib.nullcontext([])) as workers:
                status = stream(command, intentd_dir, run_env, log, tally, stall.attach if stall else None, cores,
                                nice, early)
                # A worker that died mid-run means the advertised load did not hold.
                load_failures = exited_early(workers)
        except subprocess.CalledProcessError as error:
            print(f"[{label}] ERROR: {error}", file=sys.stderr, flush=True)
            status = gate.failure_exit_code(error)
        except (KeyboardInterrupt, gate.Terminated) as error:
            print(f"[{label}] ERROR: interrupted: {error}", file=sys.stderr, flush=True)
            status = gate.failure_exit_code(error)
        finally:
            if claim is not None:
                claim.release()
            if gate_lock is not None:
                gate.release_gate_lock(gate_lock)
            counts = tally.counts()
            incomplete = early.reason == "time_budget" and status is not None and not counts["failed"]
            if incomplete:
                status = INCOMPLETE_EXIT  # nextest's exit reports the cancel, not a test failure
            if status == 0 and counts["failed"]:
                status = 1
            if status == 0 and not counts["tests"]:
                # The listing selected tests, yet no status line was recognised.
                status = UNPARSED_EXIT
            killed_path = record_dir / "killed.txt"
            report, full_report, killed = killed_report(label, tally, tempdir_record, killed_path)
            if full_report:
                killed_path.write_text(full_report, encoding="utf-8")
                print(report, end="", flush=True)
            line = summary_line(label, counts, f"{load}, {stall.describe() if stall else 'STALL=0'}", status,
                                host, early.describe())
            if incomplete:
                line += (f"; INCOMPLETE: no failure in {counts['iterations']} of {args.stress_count} iterations "
                         "before the time budget (raise MAX_MINUTES, or MAX_MINUTES=0, for the full COUNT)")
            if killed:
                kept = sum(1 for entry in killed for folder in entry["folders"] if folder["exists"])
                line += (f"; {len(killed)} killed run{'' if len(killed) == 1 else 's'} kept {kept} temp "
                         f"folder{'' if kept == 1 else 's'} (listed above; delete them when done)")
            invalid = False
            if load_failures:
                invalid = True
                print(f"[{label}] ERROR: load worker(s) stopped during the run: {'; '.join(load_failures)} "
                      f"(stderr in {record_dir / 'load.err'})", file=sys.stderr, flush=True)
                line += f"; INVALID: {len(load_failures)} load worker(s) stopped early, so the load did not hold"
            if stall and stall.failures:
                invalid = True
                print(f"[{label}] ERROR: {'; '.join(stall.failures)} during the run "
                      f"(stderr in {stall.err_path})", file=sys.stderr, flush=True)
                line += "; INVALID: the stall helper stopped early, so the stalls did not hold"
            elif stall and counts["iterations"] and not stall.count():
                invalid = True
                line += ("; INVALID: no stall froze a test process "
                         "(raise COUNT or lower STALL_EVERY_MS so stalls overlap the tests)")
            if invalid and status == 0:
                status = INVALID_EXIT
            (record_dir / "summary.txt").write_text(line + "\n", encoding="utf-8")
            (record_dir / "summary.json").write_text(json.dumps({
                **counts, "intentd": tested, "filterset": args.filterset, "stress_count": args.stress_count,
                "load": loaded, "load_cpus": cpus if loaded else 0,
                "load_cores": cores if loaded else None, "host_load": host,
                "load_failures": load_failures, "stall": stall is not None,
                "stall_ms": stall.pause_ms if stall else 0, "stall_every_ms": stall.every_ms if stall else 0,
                "stalls": stall.count() if stall else 0, "stall_failures": stall.failures if stall else [],
                "killed": killed, "nice": nice, "load_io_mbps": io_mbps if loaded else 0,
                "max_fails": early.max_fails, "max_minutes": early.max_minutes, "stopped": early.reason,
                "cancelled": len(tally.cancelled),
                "exit_code": status, "test_timeout_multiplier": env.get(gate.TIMEOUT_MULTIPLIER_ENV),
            }, indent=2) + "\n", encoding="utf-8")
            print(f"[{label}] tested intentd: {tested['path']} "
                  + (f"{tested['branch']}@{tested['head'][:12]}" if tested["head"] else "(HEAD unknown)")
                  + (" (uncommitted changes)" if tested["dirty"] else ""), flush=True)
            print(line, flush=True)
            print(f"[{label}] record: {record_dir}", flush=True)
    return status if status is not None else 1


if __name__ == "__main__":
    if sys.argv[1:2] != ["--stall-helper"] or len(sys.argv) != 6:
        sys.exit("usage: nextest_stress.py --stall-helper ROOT_PID PAUSE_MS EVERY_MS LOG "
                 "(started by make test-stress STALL=1)")
    sys.exit(stall_main(sys.argv[2:]))
