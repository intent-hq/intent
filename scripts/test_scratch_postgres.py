"""Exercise scripts/scratch_postgres.py with fake initdb / pg_ctl binaries.

Failure modes the wrapper must handle:
  1. the command fails: its exit code passes through, and Postgres is still
     stopped and its folder deleted;
  2. the command must see the URL and INTENT_STORE_REQUIRE_PG=1, so no
     INTENT_STORE_TEST_PG_URL test can skip; the server needs a password, so
     other users on a shared host cannot connect as superuser;
  3. initdb fails: the command never runs, the folder is deleted;
  4. the server loses a port race: start retries on another port;
  5. `pg_ctl stop` fails: the postmaster is killed anyway;
  6. the wrapper gets SIGTERM / SIGINT: the command ends, then cleanup runs;
     a terminal Ctrl-C reaches the command once, not twice, and during
     startup it exits 130 rather than reporting a startup failure;
  7. a wrapper killed outright left a folder: the next run sweeps it, but
     never the folder of a run that is still alive;
  8. no Postgres binaries: a clear error naming how to get them.
"""
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import tempfile
import time
import unittest


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts/scratch_postgres.py"

INITDB = """#!/usr/bin/env bash
set -eu
[ -z "${FAKE_INITDB_FAIL:-}" ] || { echo "initdb: boom" >&2; exit 1; }
printf '%s\n' "$@" >"$FAKE_STATE/initdb-args"
if [ -n "${FAKE_INITDB_SLEEP:-}" ]; then touch "$FAKE_STATE/initdb-started"; sleep "$FAKE_INITDB_SLEEP"; fi
while [ $# -gt 0 ]; do
  case "$1" in -D) data="$2"; shift 2;; --pwfile=*) cp "${1#--pwfile=}" "$FAKE_STATE/password"; shift;; *) shift;; esac
done
mkdir -p "$data"
: >"$data/postgresql.conf"
"""
PG_CTL = """#!/usr/bin/env bash
set -eu
action=""
while [ $# -gt 0 ]; do
  case "$1" in -D) data="$2"; shift 2;; -l) log="$2"; shift 2;; start|stop) action="$1"; shift;; *) shift;; esac
done
case "$action" in
start)
  if [ -e "$FAKE_STATE/fail-start-once" ]; then
    rm "$FAKE_STATE/fail-start-once"
    echo "LOG:  could not bind IPv4 address: Address already in use" >>"$log"
    exit 1
  fi
  sleep 300 >/dev/null 2>&1 </dev/null &
  echo "$!" >"$data/postmaster.pid"
  echo "$!" >>"$FAKE_STATE/postmasters"
  grep -o "port = [0-9]*" "$data/postgresql.conf" | tail -n1 >>"$FAKE_STATE/ports"
  ;;
stop)
  [ -z "${FAKE_STOP_FAIL:-}" ] || exit 1
  kill "$(head -n1 "$data/postmaster.pid")"
  ;;
esac
"""


# Counts the SIGINTs it gets and exits 130 shortly after the first.
COUNT_SIGINTS = """import os, signal, sys, time
seen = []
signal.signal(signal.SIGINT, lambda *_: seen.append(1))
open(sys.argv[1], "w").close()
while not seen:
    time.sleep(0.01)
time.sleep(0.5)
open(sys.argv[2], "w").write(str(len(seen)))
sys.exit(130)
"""


def alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    # A killed child of the fake pg_ctl may linger as a zombie until init
    # (Linux) or launchd (macOS) reaps it.
    state = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True).stdout
    return bool(state.strip()) and not state.strip().startswith("Z")


def wait_dead(pid, timeout=10):
    deadline = time.monotonic() + timeout
    while alive(pid):
        if time.monotonic() > deadline:
            return False
        time.sleep(0.05)
    return True


def wait_for(path, timeout=30):
    deadline = time.monotonic() + timeout
    while not path.exists():
        if time.monotonic() > deadline:
            raise AssertionError(f"{path.name} never appeared")
        time.sleep(0.05)


class ScratchPostgresTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        base = Path(temporary.name)
        self.bin = base / "bin"
        self.bin.mkdir()
        for name, body in (("initdb", INITDB), ("pg_ctl", PG_CTL)):
            (self.bin / name).write_text(body)
            (self.bin / name).chmod(0o755)
        self.state = base / "state"
        self.state.mkdir()
        self.tmp = base / "tmp"
        self.tmp.mkdir()
        self.addCleanup(self.kill_postmasters)

    def postmasters(self):
        path = self.state / "postmasters"
        return [int(line) for line in path.read_text().split()] if path.exists() else []

    def kill_postmasters(self):
        for pid in self.postmasters():
            try:
                os.kill(pid, signal.SIGKILL)
            except ProcessLookupError:
                pass

    def env(self, **extra):
        environment = {k: v for k, v in os.environ.items()
                       if k not in {"INTENT_STORE_TEST_PG_URL", "INTENT_STORE_REQUIRE_PG", "PG_BIN"}}
        environment.update({"TMPDIR": str(self.tmp), "FAKE_STATE": str(self.state), "PG_BIN": str(self.bin), **extra})
        return environment

    def argv(self, *command):
        return [sys.executable, "-I", "-B", str(SCRIPT), "--label", "test-select", "--", *command]

    def run_wrapper(self, *command, **extra):
        return subprocess.run(self.argv(*command), env=self.env(**extra), text=True,
                              capture_output=True, timeout=60)

    def assert_cleaned_up(self):
        self.assertEqual(list(self.tmp.glob("intent-scratch-pg-*")), [], "the data folder must be deleted")
        for pid in self.postmasters():
            self.assertTrue(wait_dead(pid), f"postmaster {pid} is still running")

    def test_command_sees_the_database_and_cannot_skip(self):
        probe = ("import os; print(os.environ['INTENT_STORE_TEST_PG_URL']);"
                 " print(os.environ['INTENT_STORE_REQUIRE_PG'])")
        result = self.run_wrapper(sys.executable, "-c", probe, INTENT_STORE_TEST_PG_URL="postgres://stale")
        self.assertEqual(result.returncode, 0, result.stderr)
        url, require = result.stdout.splitlines()[-2:]
        port = (self.state / "ports").read_text().split()[-1]
        match = re.fullmatch(rf"postgres://postgres:([0-9a-f]{{32}})@127\.0\.0\.1:{port}/postgres", url)
        self.assertIsNotNone(match, url)
        self.assertEqual(require, "1")
        self.assertEqual((self.state / "password").read_text().strip(), match.group(1))
        initdb_args = (self.state / "initdb-args").read_text().split("\n")
        self.assertIn("scram-sha-256", initdb_args, "trust auth would let any local user in as superuser")
        self.assertNotIn(match.group(1), result.stderr, "the password stays out of the log")
        self.assertIn("[test-select] scratch Postgres", result.stderr)
        self.assert_cleaned_up()

    def test_failing_command_keeps_its_exit_code_and_still_cleans_up(self):
        result = self.run_wrapper("sh", "-c", "exit 7")
        self.assertEqual(result.returncode, 7)
        self.assertEqual(len(self.postmasters()), 1)
        self.assert_cleaned_up()

    def test_initdb_failure_never_runs_the_command(self):
        marker = self.state / "ran"
        result = self.run_wrapper("touch", str(marker), FAKE_INITDB_FAIL="1")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("initdb: boom", result.stderr)
        self.assertFalse(marker.exists())
        self.assert_cleaned_up()

    def test_lost_port_race_retries_on_another_port(self):
        (self.state / "fail-start-once").touch()
        result = self.run_wrapper("true")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len(self.postmasters()), 1)
        self.assert_cleaned_up()

    def test_failed_stop_kills_the_postmaster(self):
        result = self.run_wrapper("true", FAKE_STOP_FAIL="1")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assert_cleaned_up()

    def test_signal_ends_the_command_then_cleans_up(self):
        for signum in (signal.SIGTERM, signal.SIGINT):
            with self.subTest(signal=signum):
                ready = self.state / f"ready-{signum}"
                wrapper = subprocess.Popen(
                    self.argv("sh", "-c", f'touch "{ready}"; exec sleep 300'), env=self.env(),
                    stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
                deadline = time.monotonic() + 30
                while not ready.exists():
                    self.assertLess(time.monotonic(), deadline, "the command never started")
                    time.sleep(0.05)
                wrapper.send_signal(signum)
                _, stderr = wrapper.communicate(timeout=30)
                self.assertEqual(wrapper.returncode, 128 + signum, stderr)
                self.assert_cleaned_up()

    def test_terminal_ctrl_c_reaches_the_command_once(self):
        ready, count = self.state / "ready", self.state / "count"
        # Ctrl-C sends SIGINT to the whole foreground process group.
        wrapper = subprocess.Popen(self.argv(sys.executable, "-c", COUNT_SIGINTS, str(ready), str(count)),
                                   env=self.env(), stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                                   text=True, start_new_session=True)
        wait_for(ready)
        os.killpg(wrapper.pid, signal.SIGINT)
        _, stderr = wrapper.communicate(timeout=30)
        self.assertEqual(wrapper.returncode, 130, stderr)
        self.assertEqual(count.read_text(), "1")
        self.assert_cleaned_up()

    def test_ctrl_c_during_startup_exits_130_without_running_the_command(self):
        marker = self.state / "ran"
        wrapper = subprocess.Popen(self.argv("touch", str(marker)), env=self.env(FAKE_INITDB_SLEEP="1"),
                                   stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True,
                                   start_new_session=True)
        wait_for(self.state / "initdb-started")
        os.killpg(wrapper.pid, signal.SIGINT)
        _, stderr = wrapper.communicate(timeout=30)
        self.assertEqual(wrapper.returncode, 130, stderr)
        self.assertNotIn("failed", stderr)
        self.assertFalse(marker.exists())
        self.assert_cleaned_up()

    def test_folder_of_a_killed_wrapper_is_swept_by_the_next_run(self):
        command_pid = self.state / "command.pid"
        wrapper = subprocess.Popen(self.argv("sh", "-c", f'echo $$ >"{command_pid}"; exec sleep 300'),
                                   env=self.env(), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        deadline = time.monotonic() + 30
        while not command_pid.exists() or not command_pid.read_text().strip():
            self.assertLess(time.monotonic(), deadline, "the command never started")
            time.sleep(0.05)
        self.addCleanup(os.kill, int(command_pid.read_text()), signal.SIGKILL)
        wrapper.kill()
        wrapper.wait(timeout=30)
        self.assertEqual(len(list(self.tmp.glob("intent-scratch-pg-*"))), 1)
        self.assertTrue(alive(self.postmasters()[0]), "the orphaned server outlives its wrapper")
        # A run that is still alive (this test process) keeps its folder.
        live = self.tmp / f"intent-scratch-pg-{os.getpid()}-live"
        live.mkdir()
        result = self.run_wrapper("true")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("removed a leftover scratch Postgres", result.stderr)
        self.assertTrue(live.is_dir(), "a live run's folder was swept")
        live.rmdir()
        self.assert_cleaned_up()

    def test_missing_binaries_name_how_to_get_them(self):
        empty = self.state / "empty"
        empty.mkdir()
        result = self.run_wrapper("true", PG_BIN=str(empty))
        self.assertEqual(result.returncode, 2)
        self.assertIn("no initdb in PG_BIN", result.stderr)


if __name__ == "__main__":
    unittest.main()
