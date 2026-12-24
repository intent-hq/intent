#!/usr/bin/env python3

import contextlib
import hashlib
import importlib.util
import io
from itertools import product
import json
import os
import platform
import shutil
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest import mock

SCRIPT = Path(__file__).with_name("resumable_nextest.py")
SPEC = importlib.util.spec_from_file_location("resumable_nextest", SCRIPT)
gate = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
SPEC.loader.exec_module(gate)
_scripts_dir = str(SCRIPT.resolve().parent)
if _scripts_dir not in sys.path:
    sys.path.insert(0, _scripts_dir)
if __package__:
    from ._vendor import tomli  # noqa: E402
else:
    from _vendor import tomli  # noqa: E402
from intentd_checkout import skip_unless_intentd  # noqa: E402


def setUpModule():
    # Summary lines and receipts name the caller's test time-limit multiplier;
    # run every case without the host's value so exact expectations hold.
    saved = os.environ.pop(gate.TIMEOUT_MULTIPLIER_ENV, None)
    if saved is not None:
        unittest.addModuleCleanup(os.environ.__setitem__, gate.TIMEOUT_MULTIPLIER_ENV, saved)

KEY = "a" * 64
LISTING = json.dumps(
    {
        "rust-suites": {
            "alpha::one": {
                "package-name": "alpha",
                "binary-name": "one",
                "binary-id": "alpha::one",
                "testcases": {"passes": {}, "fails": {}, "skipped": {}},
            }
        }
    }
)


def event(kind, name, **extra):
    return json.dumps({"type": "test", "event": kind, "name": name, **extra}) + "\n"


def suite_event(kind="ok", crate="alpha", binary="one", **counts):
    return json.dumps({
        "type": "suite", "event": kind,
        "nextest": {"crate": crate, "test_binary": binary, "kind": "test"},
        **counts,
    }) + "\n"


def make_args(root, **overrides):
    values = dict(
        repo_root=root,
        intentd_dir="intentd",
        cache_dir=root / "cache",
        resume="0",
        force="0",
        no_fail_fast="0",
        build_jobs="2",
        test_threads="1",
        label="test-changed",
        plan=["-p alpha --test one"],
        base="origin/main",
    )
    values.update(overrides)
    return SimpleNamespace(**values)


class FakeProcess:
    def __init__(self, lines, status):
        self.stdout = iter(lines)
        self.status = status
        self.terminated = False

    def wait(self):
        return self.status

    def terminate(self):
        self.terminated = True


class PlannedRunHarness:
    """Mocks `tree_key`, `run` and `subprocess.Popen` around `run_nextest`."""

    def __init__(self, root, runs):
        (root / "intentd").mkdir(exist_ok=True)
        self.root = root
        self.runs = list(runs)
        self.listing = None
        self.ignored_listing = None
        self.selection_index = 0
        self.list_commands = []
        self.ignored_list_commands = []
        self.relist_pending = False
        self.run_commands = []
        self.run_environments = []
        self.stdout = io.StringIO()

    def fake_run(self, command, cwd, env=None):
        if command[:2] == ["cargo", "metadata"]:
            return json.dumps({"target_directory": str(self.root / "target")})
        assert command[:3] == ["cargo", "nextest", "list"], command
        if self.relist_pending:
            # The --run-ignored all re-listing; by default the filter matched
            # every test the selection listing skipped as ignored.
            self.relist_pending = False
            self.ignored_list_commands.append(command)
            if self.ignored_listing is not None:
                return self.ignored_listing
            data = json.loads(self.listing)
            for suite in data["rust-suites"].values():
                for metadata in suite["testcases"].values():
                    if metadata.get("filter-match", {}).get("reason") == "ignored":
                        metadata["filter-match"] = {"status": "matches"}
            return json.dumps(data)
        self.list_commands.append(command)
        if self.listing is not None:
            self.relist_pending = gate.ignored_filter_pending(self.listing)
            return self.listing
        # These transport/policy tests use tiny canned children. Give each one
        # its actual inventory; coverage tests supply independent explicit lists.
        rows = self.runs[self.selection_index][0] if self.selection_index < len(self.runs) else None
        self.selection_index += 1
        if not isinstance(rows, list):
            return LISTING
        suites = {}
        for line in rows:
            if not line.startswith("{"):
                continue
            item = json.loads(line)
            if item.get("type") == "test":
                alias, _, name = item["name"].partition("$")
                name = gate.RETRY_SUFFIX_RE.sub("", name)
                package, _, binary = alias.partition("::")
                suite = suites.setdefault(alias, {"package-name": package, "binary-name": binary,
                                                 "binary-id": alias, "testcases": {}})
                suite["testcases"][name] = {"ignored": item["event"] == "ignored" or name == "skipped"}
            elif item.get("type") == "suite" and item.get("ignored"):
                alias = item['nextest']['crate'] + '::' + item['nextest']['test_binary']
                suite = suites.setdefault(alias, {"package-name": item['nextest']['crate'],
                    "binary-name": item['nextest']['test_binary'], "binary-id": alias, "testcases": {}})
                suite['testcases'].setdefault('skipped', {'ignored': True})
        for binary, name in gate.load_passed(self.root / 'cache' / KEY / 'passed.jsonl'):
            if binary == 'alpha::one':
                suite = suites.setdefault(binary, {'package-name': 'alpha', 'binary-name': 'one',
                    'binary-id': binary, 'testcases': {}})
                suite['testcases'].setdefault(name, {})
        return json.dumps({'rust-suites': suites})

    def fake_popen(self, command, **kwargs):
        self.selection_index = 0
        self.run_commands.append(command)
        self.run_environments.append(kwargs.get("env"))
        lines, status = self.runs.pop(0)
        return FakeProcess(lines, status)

    def execute(self, args):
        self.selection_index = 0
        # The storage policy logs (and may sweep) when the machine running the
        # tests has little free disk, leaking host state into exact stdout
        # expectations (a CI runner with 86 GiB free did); test_gate_storage covers it.
        with mock.patch.object(gate, "apply_storage_policy"), mock.patch.object(
            gate, "tree_key", return_value=KEY), mock.patch.object(
            gate, "run", side_effect=self.fake_run
        ), mock.patch.object(
            gate.subprocess, "Popen", side_effect=self.fake_popen
        ), contextlib.redirect_stdout(self.stdout):
            return gate.run_nextest(args)

    @property
    def output_lines(self):
        return self.stdout.getvalue().splitlines()


GIT_ENV = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid",
           "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.invalid",
           "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}


class IntentdIdentityTests(unittest.TestCase):
    """Records name the tested intentd checkout by path, HEAD and branch, read without git."""

    def git(self, path, *args):
        return subprocess.run(["git", "-C", str(path), *args], env={**os.environ, **GIT_ENV}, text=True,
                              capture_output=True, check=True).stdout.strip()

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(os.path.realpath(temporary.name))
        self.repo = self.root / "intentd"
        self.repo.mkdir()
        self.git(self.repo, "init", "-q", "-b", "main")
        self.git(self.repo, "commit", "-q", "--allow-empty", "-m", "one")
        self.head = self.git(self.repo, "rev-parse", "HEAD")

    def test_loose_and_packed_branch_heads(self):
        self.assertEqual(gate.intentd_identity(self.repo),
                         {"path": str(self.repo), "head": self.head, "branch": "main"})
        self.git(self.repo, "pack-refs", "--all", "--prune")
        self.assertFalse((self.repo / ".git/refs/heads/main").exists())
        self.assertEqual(gate.intentd_identity(self.repo)["head"], self.head)

    def test_linked_worktree_on_its_own_branch(self):
        worktree = self.root / "pr head"
        self.git(self.repo, "worktree", "add", "-q", "-b", "pr", str(worktree))
        self.git(worktree, "commit", "-q", "--allow-empty", "-m", "pr work")
        head = self.git(worktree, "rev-parse", "HEAD")
        self.assertNotEqual(head, self.head)
        self.assertEqual(gate.intentd_identity(worktree), {"path": str(worktree), "head": head, "branch": "pr"})
        self.git(self.repo, "pack-refs", "--all", "--prune")
        self.assertEqual(gate.intentd_identity(worktree)["head"], head)

    def test_submodule_style_relative_gitdir(self):
        # packages/intentd is a submodule: its .git file says gitdir: ../../.git/modules/...
        checkout = self.root / "mono" / "packages" / "intentd"
        checkout.parent.mkdir(parents=True)
        modules = self.root / "mono" / ".git" / "modules" / "packages" / "intentd"
        modules.parent.mkdir(parents=True)
        self.git(self.root, "clone", "-q", "--separate-git-dir", str(modules), str(self.repo), str(checkout))
        (checkout / ".git").write_text("gitdir: ../../.git/modules/packages/intentd\n")
        self.git(checkout, "checkout", "-q", "--detach")
        self.assertEqual(gate.intentd_identity(checkout),
                         {"path": str(checkout), "head": self.head, "branch": "(detached)"})

    def test_detached_head_and_unknown_trees(self):
        self.git(self.repo, "checkout", "-q", "--detach")
        self.assertEqual(gate.intentd_identity(self.repo)["branch"], "(detached)")
        self.assertEqual(gate.intentd_identity(self.repo)["head"], self.head)
        plain = self.root / "plain"
        plain.mkdir()
        self.assertEqual(gate.intentd_identity(plain), {"path": str(plain), "head": None, "branch": None})
        (plain / ".git").write_text("not a pointer\n")
        self.assertEqual(gate.intentd_identity(plain)["head"], None)
        (self.repo / ".git/HEAD").write_text("garbage\n")
        self.assertEqual(gate.intentd_identity(self.repo)["head"], None)


class AttemptReceiptTests(unittest.TestCase):
    def setUp(self):
        for name in ("callback_fixture_identity", "transfer_fixture_identity"):
            patch = mock.patch.object(gate, name, return_value=None)
            patch.start()
            self.addCleanup(patch.stop)

    @staticmethod
    def scope(root, plans):
        tree = root / "cache" / KEY
        return tree / "changed" / gate.plan_key(gate.split_plans(plans)) if plans else tree

    @staticmethod
    def snapshot(directory):
        return {str(p.relative_to(directory)): (p.stat().st_ino, p.read_bytes())
                for p in directory.rglob("*") if p.is_file()}

    def test_latest_attempt_does_not_depend_on_filesystem_timestamp_resolution(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            args = make_args(root, resume="1")
            harness = PlannedRunHarness(root, [([event("ok", "alpha::one$passes")], 0)])
            self.assertEqual(harness.execute(args), 0)
            self.assertEqual(harness.execute(args), 0)
            scope = self.scope(root, args.plan)
            attempts = list((scope / "attempts").iterdir())
            for attempt in attempts:
                os.utime(attempt, ns=(1_000_000_000, 1_000_000_000))
            expected = Path(harness.output_lines[-1].split("record: ", 1)[1])
            # Reverse directory order to make a timestamp tie pick the wrong receipt.
            ordered = [attempt for attempt in attempts if attempt != expected] + [expected]
            with mock.patch.object(Path, "iterdir", return_value=iter(ordered)):
                self.assertEqual(latest_attempt(scope), expected)

    def test_repeated_and_completed_resume_invocations_preserve_all_artifacts(self):
        for plans in ([], ["-p alpha --test one"]):
            with self.subTest(plans=plans), tempfile.TemporaryDirectory() as temp:
                root = Path(temp)
                harness = PlannedRunHarness(root, [
                    ([event("ok", "alpha::one$passes"), event("failed", "alpha::one$fails")], 101),
                    ([event("ok", "alpha::one$fails")], 0),
                    ([event("ok", "alpha::one$passes"), event("ok", "alpha::one$fails")], 0),
                ])
                original_popen = harness.fake_popen

                def popen(command, **kwargs):
                    config = Path(command[command.index("--tool-config-file") + 1].split(":", 1)[1])
                    data = tomli.loads(config.read_text())
                    profile = command[command.index("--profile") + 1]
                    junit = Path(data["store"]["dir"]) / profile / data["profile"][profile]["junit"]["path"]
                    outcomes = {}
                    for line in harness.runs[0][0]:
                        item = json.loads(line)
                        outcomes[item['name'].partition('$')[2]] = item['event']
                    cases = ''.join(f'<testcase name="{name}">' + ('<failure/>' if outcome == 'failed' else '') + '</testcase>'
                                    for name, outcome in outcomes.items())
                    junit.write_text('<testsuites><testsuite name="alpha::one">' + cases + '</testsuite></testsuites>')
                    return original_popen(command, **kwargs)

                harness.fake_popen = popen
                scope = self.scope(root, plans)
                frozen = {}
                for index, (status, force) in enumerate(((101, "0"), (0, "0"), (0, "0"), (0, "1")), 1):
                    self.assertEqual(harness.execute(make_args(root, plan=plans, resume="1", force=force)), status)
                    attempts = list((scope / "attempts").iterdir()) if (scope / "attempts").exists() else []
                    self.assertEqual(len(attempts), index, "each invocation needs its own attempt")
                    for attempt, snapshot in frozen.items():
                        self.assertEqual(self.snapshot(attempt), snapshot)
                    new = next(p for p in attempts if p not in frozen)
                    receipt = json.loads((new / "run.json").read_text())
                    self.assertEqual(receipt["attempt_id"], new.name)
                    self.assertEqual(receipt["receipt_schema"], 3)
                    self.assertEqual(receipt["exit_code"], status)
                    self.assertIsNotNone(receipt["finished_at"])
                    self.assertEqual(receipt["kind"], "completed-resume" if index == 3 else "execution")
                    if index == 3:
                        self.assertEqual(receipt["results"], [])
                        self.assertIn(receipt["resume_source_attempt"], {p.name for p in frozen})
                    else:
                        result = receipt["results"][0]
                        self.assertEqual(result["exit_code"], status)
                        self.assertEqual(result["native_exit_code"], status)
                        self.assertIsNotNone(result["finished_at"])
                        self.assertTrue((new / result["junit"]).is_file())
                        self.assertIn('"type": "test"', (new / result["events"]).read_text())
                        self.assertEqual(len(receipt["selection_membership"][0]), 2)
                    frozen[new] = self.snapshot(new)
                self.assertFalse((scope / "run.json").exists(), "no overwriting compatibility alias")
                self.assertEqual(len(harness.run_commands), 3)

    def test_abrupt_process_loss_remains_unknown_after_resume(self):
        for plans in ([], ["-p alpha --test one"]):
            with self.subTest(plans=plans), tempfile.TemporaryDirectory() as temp:
                root = Path(temp)
                code = f'''import os, signal
from pathlib import Path
from unittest import mock
from scripts.test_resumable_nextest import gate, PlannedRunHarness, make_args, event
root = Path({str(root)!r})
def lines():
    yield event("ok", "alpha::one$passes")
    os.kill(os.getpid(), signal.SIGKILL)
harness = PlannedRunHarness(root, [(lines(), 0)])
with mock.patch.object(gate, "callback_fixture_identity", return_value=None), mock.patch.object(gate, "transfer_fixture_identity", return_value=None):
    harness.execute(make_args(root, plan={plans!r}))
'''
                child = subprocess.run([sys.executable, "-S", "-B", "-c", code], capture_output=True, text=True, timeout=20)
                self.assertEqual(child.returncode, -gate.signal.SIGKILL, child.stderr)
                scope = self.scope(root, plans)
                attempts = list(scope.glob("attempts/*"))
                self.assertEqual(len(attempts), 1, "an unfinished receipt must exist before child execution")
                attempt = attempts[0]
                receipt = json.loads((attempt / "run.json").read_text())
                self.assertIsNone(receipt["finished_at"])
                self.assertIsNone(receipt["exit_code"])
                self.assertIsNone(receipt["results"][0]["exit_code"])
                self.assertIn("passes", (attempt / receipt["results"][0]["events"]).read_text())
                before = self.snapshot(attempt)
                harness = PlannedRunHarness(root, [([event("ok", "alpha::one$fails"), event("ignored", "alpha::one$skipped")], 0)])
                self.assertEqual(harness.execute(make_args(root, plan=plans, resume="1")), 0)
                self.assertEqual(self.snapshot(attempt), before)
                self.assertEqual(len(list(scope.glob("attempts/*"))), 2)

    def test_listing_failure_still_has_an_attempt(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            harness = PlannedRunHarness(root, [])
            with mock.patch.object(gate, "isolated_output_args", return_value=[]), mock.patch.object(
                gate, "run", side_effect=subprocess.CalledProcessError(101, ["cargo", "nextest", "list"])
            ), mock.patch.object(gate, "tree_key", return_value=KEY), contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(gate.run_nextest(make_args(root)), 101)
            attempts = list(self.scope(root, make_args(root).plan).glob("attempts/*"))
            self.assertEqual(len(attempts), 1)
            receipt = json.loads((attempts[0] / "run.json").read_text())
            self.assertEqual(receipt["exit_code"], 101)
            self.assertIsNotNone(receipt["finished_at"])
            self.assertEqual(receipt["results"], [])

    def test_legacy_shortcut_does_not_fabricate_attempt_history(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            harness = PlannedRunHarness(root, [([event("ok", "alpha::one$passes")], 0)])
            args = make_args(root, resume="1")
            scope = self.scope(root, args.plan)
            scope.mkdir(parents=True)
            legacy = scope / "run.json"
            legacy.write_text(json.dumps({"passed": 2, "skipped_resumed": 0}))
            (scope / "complete").write_text("complete\n")
            before = (legacy.stat().st_ino, legacy.read_bytes())
            self.assertEqual(harness.execute(args), 0)
            attempts = list(scope.glob("attempts/*"))
            self.assertEqual(len(attempts), 1)
            receipt = json.loads((attempts[0] / "run.json").read_text())
            self.assertEqual(receipt["kind"], "execution")
            self.assertIsNone(receipt["resume_source_attempt"])
            self.assertEqual((legacy.stat().st_ino, legacy.read_bytes()), before)


REPORTED_ATTEMPTS = {}


def track_record_output(*args, **kwargs):
    """Observe the real receipt identity while preserving the runner's output."""
    if len(args) == 1 and isinstance(args[0], str) and args[0].startswith("[") and "] record: " in args[0]:
        attempt = Path(args[0].split("] record: ", 1)[1])
        REPORTED_ATTEMPTS[attempt.parent.parent] = attempt
    print(*args, **kwargs)


gate.print = track_record_output


def latest_attempt(scope):
    # Directory mtimes can tie on fast runners. Use the reported identity.
    if scope in REPORTED_ATTEMPTS:
        return REPORTED_ATTEMPTS[scope]
    attempts = list((scope / "attempts").iterdir())
    if len(attempts) != 1:
        raise AssertionError("multiple attempts require the runner's reported receipt path")
    return attempts[0]


def attempt_from_output(stdout, scope):
    record = next(line for line in reversed(stdout.splitlines()) if "] record: " in line)
    attempt = Path(record.split("] record: ", 1)[1])
    if attempt.parent != scope / "attempts":
        raise AssertionError(f"receipt is outside expected scope: {attempt}")
    return attempt


class RealChildReceiptTests(unittest.TestCase):
    """Exercise pipes, signals and reap status without requiring cargo/nextest.

    The child replays the verifier's actual cancellation stream/JUnit. Resume
    honors the generated filter and writes JUnit using nextest's store/profile
    routing, so mocks cannot accidentally supply the expected destination.
    """

    scope = staticmethod(AttemptReceiptTests.scope)
    snapshot = staticmethod(AttemptReceiptTests.snapshot)

    CHILD = r"""
import json, signal, sys, time
from pathlib import Path
payload = json.loads(sys.argv[1])
sys.path.insert(0, payload['scripts_dir'])
from _vendor import tomli
command = payload['command']
config = Path(command[command.index('--tool-config-file') + 1].split(':', 1)[1])
profile = command[command.index('--profile') + 1]
data = tomli.loads(config.read_text())
settings = data['profile'][profile]
junit = Path(data['store']['dir']) / profile / settings['junit']['path']
def cancel(signum, frame):
    junit.write_text(payload['fixture']['junit'])
    sys.exit(100)
signal.signal(signal.SIGTERM, cancel)
if payload['mode'] != 'resume':
    print(payload['fixture']['events'], end='', flush=True)
    while True:
        time.sleep(.05)
assert 'default-filter' not in settings, settings
assert command[command.index('-E') + 1] == 'not group(=@tool:intent-gate:resumed)', command
assert settings['overrides'][0]['filter'] == r'not (not ((binary_id(/^coverage\-probe$/) and (test(/^a_pass$/)))))', settings
name = 'coverage-probe::coverage_probe$b_wait'
print(json.dumps({'type': 'test', 'event': 'started', 'name': name}), flush=True)
print(json.dumps({'type': 'test', 'event': 'ok', 'name': name}), flush=True)
junit.write_text('<testsuites><testsuite name="coverage-probe">'
                 '<testcase name="b_wait"/></testsuite></testsuites>')
"""

    def spawn(self, root, plans, mode):
        code = f"""
import json, sys
from pathlib import Path
from unittest import mock
from scripts.test_resumable_nextest import (
    gate, PlannedRunHarness, RealChildReceiptTests, CAPTURED_NEXTEST, make_args, KEY, SCRIPT,
)
root = Path({str(root)!r})
mode = {mode!r}
fixture = CAPTURED_NEXTEST['interrupted']
harness = PlannedRunHarness(root, [])
harness.listing = fixture['listing']
popen = gate.subprocess.Popen
parse = gate.test_outcome
def child(command, **kwargs):
    payload = dict(command=command, fixture=fixture, mode=mode, scripts_dir=str(SCRIPT.resolve().parent))
    return popen([sys.executable, '-S', '-B', '-c', RealChildReceiptTests.CHILD,
                  json.dumps(payload)], **kwargs)
def parse_line(line):
    if mode == 'parse-error' and 'b_wait' in line:
        raise RuntimeError('controlled parser failure after durable pass')
    return parse(line)
with mock.patch.object(gate, 'tree_key', return_value=KEY), \\
     mock.patch.object(gate, 'callback_fixture_identity', return_value=None), \\
     mock.patch.object(gate, 'transfer_fixture_identity', return_value=None), \\
     mock.patch.object(gate, 'run', side_effect=harness.fake_run), \\
     mock.patch.object(gate.subprocess, 'Popen', side_effect=child), \\
     mock.patch.object(gate, 'test_outcome', side_effect=parse_line):
    try:
        status = gate.run_nextest(make_args(root, plan={plans!r}, resume='1'))
    except RuntimeError as error:
        status = gate.failure_exit_code(error)
    raise SystemExit(status)
"""
        return subprocess.Popen([sys.executable, '-S', '-B', '-c', code],
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                text=True, start_new_session=True)

    def finish(self, child):
        try:
            return child.communicate(timeout=15)
        finally:
            # Also clean up the real grandchild if an assertion/timeout fires.
            try:
                os.killpg(child.pid, gate.signal.SIGKILL)
            except ProcessLookupError:
                pass
            child.wait(timeout=5)
            child.stdout.close()
            child.stderr.close()

    def wait_for_pass(self, root, child):
        deadline = time.monotonic() + 10
        journal = root / 'cache' / KEY / 'passed.jsonl'
        while time.monotonic() < deadline:
            if journal.exists():
                rows = [json.loads(line) for line in journal.read_text().splitlines()]
                if rows:
                    self.assertEqual([(r['test'], r.get('outcome', 'ok')) for r in rows], [('a_pass', 'ok')])
                    row = rows[0]
                    source = journal.parent / row['attempt']
                    events = source / f"events-{row['selection_index']}.jsonl"
                    if 'b_wait' in events.read_text():
                        return
            self.assertIsNone(child.poll(), 'runner exited before durable pass and waiting test')
            time.sleep(.01)
        self.fail('runner did not journal the known pass before the deadline')

    def test_interrupt_resume_and_shortcut_preserve_real_child_receipts(self):
        for plans, mode in product(([], ['-p coverage-probe --lib']), ('term', 'kill', 'parse-error')):
            with self.subTest(plans=plans, mode=mode), tempfile.TemporaryDirectory() as temp:
                root = Path(temp)
                scope = self.scope(root, plans)
                child = self.spawn(root, plans, mode)
                try:
                    if mode != 'parse-error':
                        self.wait_for_pass(root, child)
                        if mode == 'kill':
                            os.killpg(child.pid, gate.signal.SIGKILL)
                        else:
                            child.send_signal(gate.signal.SIGTERM)
                except BaseException:
                    os.killpg(child.pid, gate.signal.SIGKILL)
                    self.finish(child)
                    raise
                stdout, stderr = self.finish(child)
                expected = {'term': 143, 'kill': -gate.signal.SIGKILL, 'parse-error': 2}[mode]
                self.assertEqual(child.returncode, expected, stderr)
                source = latest_attempt(scope)
                receipt = json.loads((source / 'run.json').read_text())
                result = receipt['results'][0]
                junit = source / result['junit']
                self.assertEqual(junit.name, 'junit-1.xml' if plans else 'junit.xml')
                self.assertIsNone(result['exit_code'])
                self.assertFalse((scope / 'complete').exists())
                if mode == 'kill':
                    self.assertIsNone(receipt['exit_code'])
                    self.assertIsNone(receipt['finished_at'])
                    self.assertIsNone(result['native_exit_code'])
                    self.assertIsNone(result['finished_at'])
                    self.assertFalse(junit.exists())
                    self.assertFalse((source / 'coverage.json').exists())
                else:
                    self.assertEqual(receipt['exit_code'], expected)
                    self.assertEqual(result['native_exit_code'], 100)
                    self.assertIsNotNone(receipt['finished_at'])
                    self.assertIsNotNone(result['finished_at'])
                    self.assertEqual(junit.read_text(), CAPTURED_NEXTEST['interrupted']['junit'])
                    proof = json.loads((source / 'coverage.json').read_text())
                    self.assertFalse(proof['complete'])
                    self.assertEqual(proof['categories']['executed-passed'], [['coverage-probe', 'a_pass']])
                    self.assertEqual(proof['categories']['failed'], [['coverage-probe', 'b_wait']])
                    self.assertEqual(proof['selections'][0]['junit'], 'validated-partial')
                    self.assertTrue(stdout.rstrip().endswith(f'record: {source}'))
                frozen = {source: self.snapshot(source)}
                for shortcut in (False, True):
                    resumed = self.spawn(root, plans, 'resume')
                    stdout, stderr = self.finish(resumed)
                    self.assertEqual(resumed.returncode, 0, stderr)
                    current = attempt_from_output(stdout, scope)
                    self.assertNotIn(current, frozen)
                    for directory, snapshot in frozen.items():
                        self.assertEqual(self.snapshot(directory), snapshot)
                    receipt = json.loads((current / 'run.json').read_text())
                    proof = json.loads((current / 'coverage.json').read_text())
                    self.assertTrue(proof['complete'], proof['errors'])
                    self.assertEqual(proof['categories']['failed'], [])
                    self.assertEqual(proof['categories']['unfinished'], [])
                    self.assertTrue(stdout.rstrip().endswith(f'record: {current}'))
                    if shortcut:
                        self.assertEqual(receipt['kind'], 'completed-resume')
                        self.assertEqual(receipt['results'], [])
                        self.assertEqual(proof['categories']['executed-passed'], [])
                        self.assertEqual(proof['categories']['resumed-passed'],
                                         [['coverage-probe', 'a_pass'], ['coverage-probe', 'b_wait']])
                    else:
                        self.assertEqual(proof['categories']['resumed-passed'], [['coverage-probe', 'a_pass']])
                        self.assertEqual(proof['categories']['executed-passed'], [['coverage-probe', 'b_wait']])
                        self.assertEqual(proof['resume_sources'][0]['attempt'],
                                         str(source.relative_to(root / 'cache' / KEY)))
                        result = receipt['results'][0]
                        self.assertEqual(result['native_exit_code'], 0)
                        self.assertEqual(result['exit_code'], 0)
                        self.assertNotIn('$a_pass', (current / result['events']).read_text())
                        xml = gate.ET.parse(current / result['junit']).getroot()
                        self.assertEqual([case.attrib['name'] for case in xml.iter('testcase')], ['b_wait'])
                        self.assertEqual(proof['selections'][0]['junit'], 'validated')
                    frozen[current] = self.snapshot(current)
                self.assertEqual(len(list(scope.glob('attempts/*'))), 3)


class CallbackPreflightTests(unittest.TestCase):
    def test_missing_fixture_fails_before_cargo_or_resume_credit(self):
        for plans in (None, ["-p intent-acp"], ["-p intent-services --lib --bins --tests"],
                      ["-p alpha --test one", "-p intent-acp --lib"]):
            with self.subTest(plans=plans), tempfile.TemporaryDirectory() as temp:
                root = Path(temp)
                record = root / "cache" / KEY
                record.mkdir(parents=True)
                (record / "complete").write_text("complete\n")
                (record / "passed.jsonl").write_text(gate.record_line("alpha::one", "passes", "ok"))
                # A temporary HOME has no verified cache; its source build fails offline here.
                failed = subprocess.CompletedProcess([], 1, "", None)
                with mock.patch.dict(os.environ, {"INTENT_ACP_CALLBACK_ADAPTER_FIXTURE": "",
                                                  "HOME": str(root / "home")}), mock.patch.object(
                    gate, "isolated_output_args", return_value=[]
                ) as cargo, mock.patch.object(gate, "tree_key", return_value=KEY) as key, mock.patch.object(
                    gate.subprocess, "run", return_value=failed
                ), contextlib.redirect_stderr(io.StringIO()):
                    with self.assertRaisesRegex(RuntimeError, "INTENT_ACP_CALLBACK_ADAPTER_FIXTURE") as refused:
                        gate.run_nextest(make_args(root, plan=plans, resume="1"))
                    self.assertIn("CONTRIBUTING.md#linux-x64-callback-gates", str(refused.exception))
                    self.assertIn("existing authorized Linux x64 host", str(refused.exception))
                    cargo.assert_not_called()
                    key.assert_not_called()

    def test_selection_is_conservative_but_skips_unrelated_targets(self):
        affected = [[], [["--workspace"]], [["-p", "intent-acp"]],
                    [["-p", "intent-services", "--tests"]], [["--package=intent-acp", "--lib"]],
                    [["-p", "intent-*", "--lib"]], [["-E", "test(callback)"]],
                    [["-p", "alpha", "--unknown-selector"]]]
        unrelated = [[["-p", "alpha", "--lib", "--bins", "--tests"]],
                     [["-p", "intent-acp", "--test", "wire_contract"]],
                     [["-p", "intent-services", "--bins"]],
                     [["-p", "intent-services", "--bin", "helper"]],
                     # make test-changed FEATURES=... puts the features in the plan.
                     [["-p", "intentd-server", "--test", "two_tenants",
                       "--features", "intentd-server/postgres"]],
                     [["-p", "alpha", "--lib", "--features=alpha/x", "-F", "alpha/y"]]]
        affected += [[["-p", "intent-acp", "--features", "intent-acp/x"]]]
        for plans in affected:
            with self.subTest(plans=plans):
                self.assertTrue(gate.needs_callback_fixture(plans))
        for plans in unrelated:
            with self.subTest(plans=plans):
                self.assertFalse(gate.needs_callback_fixture(plans))

    def test_callback_fixture_mode_distinguishes_static_and_filterset_plans(self):
        always = [[], [["--workspace"]], [["-p", "intent-acp"]],
                  [["-p", "intent-services", "--tests"]], [["--package=intent-acp", "--lib"]],
                  [["-p", "intent-*", "--lib"]], [["-p", "alpha", "--unknown-selector"]],
                  [["-p", "intent-acp", "--lib"], ["--workspace", "-E", "test(foo)"]],
                  [["--workspace", "-E"]]]
        listing = [[["--workspace", "-E", "test(claude_account_models::tests::)"]],
                   [["--workspace", "--features", "intent-store/postgres", "-E", "all()"]],
                   [["-E", "test(callback)"]],
                   [["-p", "intent-services", "-E", "test(claude_account_models::tests::)"]],
                   [["-p", "intent-services", "--lib", "--filterset=test(foo)"]],
                   [["--workspace", "--filter-expr", "test(foo)", "--run-ignored", "all"]],
                   [["-p", "alpha", "--lib"], ["--workspace", "-E", "test(foo)"]]]
        none = [[["-p", "alpha", "--lib", "--bins", "--tests"]],
                [["-p", "alpha", "-E", "test(foo)"]],
                [["-p", "intent-acp", "--test", "wire_contract", "-E", "test(foo)"]],
                [["-p", "intent-acp", "--test=wire_contract", "-E", "test(foo)"]],
                [["-p", "intent-services", "--bins", "-E", "test(foo)"]]]
        for plans in always:
            with self.subTest(mode="always", plans=plans):
                self.assertEqual(gate.callback_fixture_mode(plans), "always")
        for plans in listing:
            with self.subTest(mode="listing", plans=plans):
                self.assertEqual(gate.callback_fixture_mode(plans), "listing")
        for plans in none:
            with self.subTest(mode="none", plans=plans):
                self.assertEqual(gate.callback_fixture_mode(plans), "none")

    def test_listing_scoping_requires_fixture_only_for_matched_callback_suites(self):
        plan = [["--workspace", "-E", "test(claude_account_models::tests::)"]]
        non_callback = json.dumps({"rust-suites": {"intent-services": {
            "package-name": "intent-services", "binary-name": "intent_services",
            "binary-id": "intent-services",
            "testcases": {
                "claude_account_models::tests::config_lock_mtime": {
                    "ignored": False, "filter-match": {"status": "matches"},
                },
                "agent_manager::repository_origin::callback_delivery::tests::live_context": {
                    "ignored": False, "filter-match": {"status": "mismatch", "reason": "expression"},
                },
            },
        }}})
        self.assertFalse(gate.listing_needs_callback_fixture(non_callback))
        self.assertFalse(gate.needs_callback_fixture(plan, [non_callback]))

        integration_non_lib = json.dumps({"rust-suites": {"intent-acp::wire_contract": {
            "package-name": "intent-acp", "binary-name": "wire_contract",
            "binary-id": "intent-acp::wire_contract",
            "testcases": {
                "callback_registration::tests::unrelated": {
                    "ignored": False, "filter-match": {"status": "matches"},
                },
            },
        }}})
        self.assertFalse(gate.listing_needs_callback_fixture(integration_non_lib))

        ignored_callback = json.dumps({"rust-suites": {"intent-acp": {
            "package-name": "intent-acp", "binary-name": "intent_acp",
            "binary-id": "intent-acp",
            "testcases": {
                "callback_registration::tests::skipped": {
                    "ignored": True, "filter-match": {"status": "mismatch", "reason": "ignored"},
                },
            },
        }}})
        self.assertFalse(gate.listing_needs_callback_fixture(ignored_callback))

        for binary, test_name in (
            ("intent-acp", "callback_registration::tests::registers_callback"),
            ("intent-services", "agent_manager::repository_origin::callback_delivery::tests::confirmed_aliases::foo"),
        ):
            with self.subTest(binary=binary, test_name=test_name):
                matched = json.dumps({"rust-suites": {binary: {
                    "package-name": binary, "binary-name": binary.replace("-", "_"),
                    "binary-id": binary,
                    "testcases": {test_name: {"ignored": False, "filter-match": {"status": "matches"}}},
                }}})
                self.assertTrue(gate.listing_needs_callback_fixture(matched))
                self.assertTrue(gate.needs_callback_fixture(plan, [matched]))

        # When --run-ignored all evaluates an ignored callback test as matching, require the fixture.
        run_ignored_callback = json.dumps({"rust-suites": {"intent-acp": {
            "package-name": "intent-acp", "binary-name": "intent_acp",
            "binary-id": "intent-acp",
            "testcases": {
                "callback_registration::tests::ignored_now_run": {
                    "ignored": True, "filter-match": {"status": "matches"},
                },
            },
        }}})
        self.assertTrue(gate.listing_needs_callback_fixture(run_ignored_callback))

    @skip_unless_intentd("crates/intent-acp/src/lib.rs", "initialize intentd to verify callback fixture suites")
    def test_callback_fixture_suites_cover_every_intentd_source_reference(self):
        crates = INTENTD / "crates"
        referenced = []
        for path in sorted(crates.rglob("*.rs")):
            if gate.CALLBACK_FIXTURE_ENV not in path.read_text(encoding="utf-8", errors="replace"):
                continue
            rel = path.relative_to(crates)
            crate = rel.parts[0]
            if rel.parts[1] == "src":
                module_parts = list(rel.parts[2:])
                module_parts[-1] = module_parts[-1].removesuffix(".rs")
                if module_parts[-1] == "mod":
                    module_parts.pop()
                binary_id = crate
                prefix = "::".join(module_parts) + "::"
            elif rel.parts[1] == "tests":
                binary_id = f"{crate}::{rel.stem}"
                prefix = ""
            else:
                self.fail(f"unexpected {gate.CALLBACK_FIXTURE_ENV} location: {rel}")
            referenced.append((binary_id, prefix, str(rel)))
        self.assertTrue(referenced, "expected at least one intentd source reference")
        for binary_id, prefix, rel in referenced:
            self.assertTrue(
                gate.test_needs_callback_fixture(binary_id, f"{prefix}probe"),
                f"{rel} references {gate.CALLBACK_FIXTURE_ENV} but is missing from CALLBACK_FIXTURE_SUITES",
            )


INTENTD = SCRIPT.parents[1] / "packages/intentd"


def callback_fixture_manifest():
    # Loaded on use: test_default_bytecode_preflight_preserves_changed_plan_and_resume
    # runs a copy of this module from a directory without its siblings.
    path = SCRIPT.with_name("callback_fixture_manifest.py")
    spec = importlib.util.spec_from_file_location("callback_fixture_manifest", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def copy_callback_scripts(component, entrypoints):
    for relative in callback_fixture_manifest().component_files(INTENTD, entrypoints):
        target = component / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(INTENTD / relative, target)


class CallbackFixtureManifestTests(unittest.TestCase):
    """The intentd files the callback fixture tests copy are derived, not hand-kept.

    intentd#3103 made prepare-acp-callback-fixture.py load a sibling
    download_retry.py; the hand-kept copy list missed it, so four tests here
    failed on every Linux x64 checkout with intentd while CI (no submodules)
    skipped them.
    """

    def setUp(self):
        self.manifest = callback_fixture_manifest()
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.component = Path(temp.name) / "intentd"
        self.files({
            "scripts/prepare-acp-callback-fixture.py": (
                '_spec = importlib.util.spec_from_file_location(\n'
                '    "download_retry", Path(__file__).with_name("download_retry.py"))\n'
                '# Path(__file__).with_name("commented.py") is prose, not a load.\n'),
            "scripts/download_retry.py": "DATA = Path(__file__).with_name( 'retry-data.json' )\n",
            "scripts/retry-data.json": "{}\n",
            "scripts/changed-tests.sh": 'policy=("$BASH" "$repo_root/scripts/with-test-policy.sh")\n',
            "scripts/with-test-policy.sh": 'exec "$@"\n',
            "scripts/test-prepare-acp-callback-fixture.py": (
                'SPEC = Path(__file__).with_name("prepare-acp-callback-fixture.py")\n'
                'HELPER = Path(__file__).with_name("test-only.py")\n'),
            "scripts/test-only.py": "",
            "scripts/commented.py": "",
            "scripts/unrelated.py": "",
        })

    def files(self, files):
        for relative, content in files.items():
            path = self.component / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content)

    def test_copies_python_siblings_transitively(self):
        self.assertEqual(self.manifest.component_files(self.component, self.manifest.PREPARE), [
            "scripts/download_retry.py", "scripts/prepare-acp-callback-fixture.py",
            "scripts/retry-data.json"])
        self.assertEqual(self.manifest.component_files(self.component), [
            "scripts/changed-tests.sh", "scripts/download_retry.py",
            "scripts/prepare-acp-callback-fixture.py", "scripts/retry-data.json",
            "scripts/with-test-policy.sh"])

    def test_watch_list_adds_the_in_place_fixture_builder(self):
        watched = self.manifest.watched_files(self.component)
        for relative in ("scripts/test-prepare-acp-callback-fixture.py", "scripts/test-only.py",
                         "scripts/download_retry.py", "scripts/changed-tests.sh"):
            self.assertIn(relative, watched)
        self.assertNotIn("scripts/commented.py", watched)
        self.assertNotIn("scripts/unrelated.py", watched)

    def test_deleted_but_loaded_sibling_stays_watched(self):
        (self.component / "scripts/download_retry.py").unlink()
        self.assertNotIn("scripts/download_retry.py", self.manifest.component_files(self.component))
        self.assertIn("scripts/download_retry.py", self.manifest.watched_files(self.component))

    def test_new_sibling_load_is_copied_and_watched(self):
        self.files({"scripts/prepare-acp-callback-fixture.py":
                    'X = Path(__file__).with_name("new_helper.py")\n',
                    "scripts/new_helper.py": ""})
        self.assertIn("scripts/new_helper.py", self.manifest.component_files(self.component))
        self.assertIn("scripts/new_helper.py", self.manifest.watched_files(self.component))

    def test_cli_prints_one_path_per_line(self):
        script = str(SCRIPT.with_name("callback_fixture_manifest.py"))
        for flag, expected in (((), self.manifest.component_files),
                               (("--watched",), self.manifest.watched_files)):
            with self.subTest(flag=flag):
                result = subprocess.run([sys.executable, "-I", "-B", script,
                                         "--component", str(self.component), *flag],
                                        capture_output=True, text=True, timeout=20)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout.splitlines(), expected(self.component))
        result = subprocess.run([sys.executable, "-I", "-B", script,
                                 "--component", str(self.component / "missing")],
                                capture_output=True, text=True, timeout=20)
        self.assertEqual(result.returncode, 1)
        self.assertIn("is not a directory", result.stderr)

    @skip_unless_intentd("scripts/test-prepare-acp-callback-fixture.py", "initialize intentd to read its pinned helpers")
    @unittest.skipUnless((INTENTD / "scripts/download_retry.py").is_file(),
                         "the pinned intentd predates intentd#3103")
    def test_pinned_component_copies_the_download_retry_sibling(self):
        self.assertIn("scripts/download_retry.py",
                      self.manifest.component_files(INTENTD, self.manifest.PREPARE))


@unittest.skipUnless(sys.platform == "linux", "canonical fixture integration needs Linux")
@skip_unless_intentd("scripts/test-prepare-acp-callback-fixture.py", "canonical fixture integration needs intentd")
class CallbackValidatorTests(unittest.TestCase):
    """Exercise the component verifier with its own synthetic fixture builder."""

    def setUp(self):
        path = SCRIPT.parents[1] / "packages/intentd/scripts/test-prepare-acp-callback-fixture.py"
        spec = importlib.util.spec_from_file_location("fixture_tests", path)
        fixture_tests = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(fixture_tests)
        self.validator = fixture_tests.PREP
        self.host_machine = platform.machine().lower()
        # Synthetic payloads and mocked Node do not execute architecture-specific
        # code. Keep the real check, with controlled input for these tests.
        self.patch(mock.patch.object(self.validator.platform, "machine", return_value="x86_64"))
        self.temp = tempfile.TemporaryDirectory(prefix="callback gate's ")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.fixture = fixture_tests.Fixture(self.root)
        self.node = self.root / "node"
        self.node.write_text("synthetic node identity")
        self.component = self.root / "intentd"
        self.component.mkdir()
        # Keep callback inventory tests independent of transfer fixtures.
        # Real combined launch coverage lives in RustTransferFixtureTests.
        self.patch(mock.patch.object(gate, "transfer_fixture_identity", return_value=None))
        self.patch(mock.patch.object(gate, "load_callback_validator", return_value=self.validator))
        self.patch(mock.patch.object(self.validator, "DEFAULT_DESCRIPTOR", self.fixture.descriptor_path))
        self.node_patch = mock.patch.object(self.validator, "node_tool", return_value=self.node)
        self.patch(self.node_patch)
        self.patch(mock.patch.dict(os.environ, {
            gate.CALLBACK_FIXTURE_ENV: str(self.fixture.payload), "NODE_OPTIONS": "", "COMPACT": "0",
            "NVM_DIR": str(self.root / "no-nvm"),
        }))
        self.patch(mock.patch.object(self.validator.urllib.request, "urlopen",
                                     side_effect=AssertionError("preflight attempted network")))
        self.patch(mock.patch.object(self.validator, "prepare",
                                     side_effect=AssertionError("preflight attempted provisioning")))

    def patch(self, patch):
        result = patch.start()
        self.addCleanup(patch.stop)
        return result

    def identity(self):
        return gate.callback_fixture_identity(self.component)

    def test_offline_valid_fixture_and_relative_quoted_path(self):
        absolute = self.identity()
        os.environ[gate.CALLBACK_FIXTURE_ENV] = "../original"
        self.assertEqual(self.identity(), absolute)
        self.assertEqual(absolute["manifest"], self.fixture.descriptor["manifest"]["sha256"])
        self.assertEqual(absolute["root"], str(self.fixture.payload))
        self.assertEqual(absolute["node-sha256"], self.validator.digest(self.node))

    def test_host_node_options_are_cleared_only_for_validation(self):
        injected = "--require /opt/datadog-packages/dd-trace/init.js"
        os.environ["NODE_OPTIONS"] = injected
        seen = []
        check = self.validator.platform_check
        with mock.patch.object(self.validator, "platform_check",
                               side_effect=lambda: (seen.append(os.environ.get("NODE_OPTIONS")), check())[1]):
            self.assertEqual(self.identity()["root"], str(self.fixture.payload))
        self.assertTrue(seen)
        self.assertEqual(set(seen), {None})
        self.assertEqual(os.environ["NODE_OPTIONS"], injected)

    def test_fixture_runs_drop_host_node_options(self):
        os.environ["NODE_OPTIONS"] = "--require /opt/datadog-packages/dd-trace/init.js"
        harness = PlannedRunHarness(self.root, [([event("ok", "alpha::one$passes")], 0)])
        self.assertEqual(harness.execute(make_args(self.root, plan=["-p intent-acp --lib"])), 0)
        self.assertNotIn("NODE_OPTIONS", harness.run_environments[0])
        self.assertIn("NODE_OPTIONS", os.environ)

    def test_ready_prefix_matches_component_prepare(self):
        source = (SCRIPT.parents[1] / "packages/intentd/scripts/prepare-acp-callback-fixture.py").read_text()
        self.assertIn(f'key = "{gate.CALLBACK_READY_PREFIX}" + descriptor["manifest"]["sha256"]', source,
                      "prepare() renamed its ready entry; update CALLBACK_READY_PREFIX")

    def test_cli_loads_canonical_verifier_and_checks_real_node_version_offline(self):
        # The child interpreter does not inherit the in-process platform mock.
        if self.host_machine not in ("x86_64", "amd64"):
            self.skipTest("canonical fixture CLI needs a Linux x64 host")
        copy_callback_scripts(self.component, callback_fixture_manifest().PREPARE)
        config = self.component / "crates/intent-acp/tests/fixtures"
        config.mkdir(parents=True)
        shutil.copy(self.fixture.descriptor_path, config / "claude-callback-adapter.json")
        for name in ("delta.patch", "files.json"):
            shutil.copy(self.root / name, config)
        # The verifier sanitizes loader paths; the version stub needs no Python runtime.
        self.node.write_text("#!/bin/sh\nprintf '%s\\n' 'v24.21.0'\n")
        self.node.chmod(0o755)
        env = {**os.environ, "PATH": str(self.root) + os.pathsep + "/usr/bin:/bin",
               "NVM_DIR": str(self.root / "no-nvm")}
        command = [sys.executable, "-S", "-B", str(SCRIPT),
                   "--check-callback-fixture", str(self.component)]
        valid = subprocess.run(command, env=env, capture_output=True, text=True, timeout=10)
        self.assertEqual(valid.returncode, 0, valid.stderr)
        self.assertIn('"event": "node-tool"', valid.stderr)
        self.node.write_text("#!/bin/sh\nprintf '%s\\n' 'v0.0.0'\n")
        invalid = subprocess.run(command, env=env, capture_output=True, text=True, timeout=10)
        self.assertEqual(invalid.returncode, 2, invalid.stderr)
        self.assertIn("Node version mismatch", invalid.stderr)
        self.assertIn("no installed Node v24.21.0 was found", invalid.stderr)

    def test_relative_fixture_reaches_test_children_as_absolute_path(self):
        os.environ[gate.CALLBACK_FIXTURE_ENV] = "../original"
        harness = PlannedRunHarness(self.root, [([event("ok", "alpha::one$passes")], 0)])
        self.assertEqual(harness.execute(make_args(self.root, plan=["-p intent-acp --lib"])), 0)
        self.assertEqual(harness.run_environments[0][gate.CALLBACK_FIXTURE_ENV],
                         str(self.fixture.payload))
        self.assertEqual(os.environ[gate.CALLBACK_FIXTURE_ENV], "../original")

    def test_default_bytecode_preflight_preserves_changed_plan_and_resume(self):
        if self.host_machine not in ("x86_64", "amd64"):
            self.skipTest("canonical fixture CLI needs a Linux x64 host")
        scripts = self.component / "scripts"
        copy_callback_scripts(self.component, callback_fixture_manifest().ENTRYPOINTS)
        config = self.component / "crates/intent-acp/tests/fixtures"
        config.mkdir(parents=True)
        shutil.copy(self.fixture.descriptor_path, config / "claude-callback-adapter.json")
        for name in ("delta.patch", "files.json"):
            shutil.copy(self.root / name, config)
        source = self.component / "crates/intent-services/src/lib.rs"
        source.parent.mkdir(parents=True)
        source.write_text("// baseline\n")
        (self.component / "Cargo.toml").write_text("[workspace]\n")
        self.node.write_text("#!/bin/sh\nprintf '%s\\n' 'v24.21.0'\n")
        self.node.chmod(0o755)
        env = {**os.environ, "PATH": str(self.root) + os.pathsep + os.environ["PATH"],
               "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1",
               "GIT_AUTHOR_NAME": "Test", "GIT_AUTHOR_EMAIL": "test@example.invalid",
               "GIT_COMMITTER_NAME": "Test", "GIT_COMMITTER_EMAIL": "test@example.invalid"}
        # The parent suite normally runs with -B. Neither that flag nor an
        # inherited environment setting may hide writes by the actual loader.
        env.pop("PYTHONDONTWRITEBYTECODE", None)
        env.pop("PYTHONPYCACHEPREFIX", None)
        env.pop("NEXTEST_RUNNER", None)

        def process(command):
            return subprocess.run(command, cwd=self.component, env=env,
                                  capture_output=True, text=True, timeout=20)

        def git(*args):
            result = process(["git", *args])
            self.assertEqual(result.returncode, 0, result.stderr)
            return result.stdout

        git("init", "-q")
        git("add", "-A")
        git("commit", "-qm", "base")
        git("update-ref", "refs/remotes/origin/main", "HEAD")
        source.write_text("// selected services change\n")
        git("add", "-A")
        git("commit", "-qm", "selected change")

        def plan():
            result = process(["bash", str(scripts / "changed-tests.sh"),
                              "--dry-run", "--base", "origin/main"])
            return result.returncode, result.stdout, result.stderr

        before = plan()
        self.assertEqual(before[0], 0, before)
        self.assertIn("-p intent-services --lib --bins --tests", before[1])
        self.assertEqual(git("status", "--porcelain"), "")
        # Keep imports by the child harness outside both source worktrees.
        runner = self.root / "runner"
        runner.mkdir()
        for name in ("resumable_nextest.py", "gate_storage.py", "intentd_checkout.py", "test_resumable_nextest.py"):
            shutil.copy(SCRIPT.parent / name, runner)
        shutil.copytree(SCRIPT.parent / "_vendor", runner / "_vendor",
                        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        command = [sys.executable, "-S", str(runner / SCRIPT.name),
                   "--check-callback-fixture", str(self.component)]
        for attempt in range(2):
            with self.subTest(preflight=attempt):
                result = process(command)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(plan(), before)
                self.assertEqual(git("status", "--porcelain"), "")
                self.assertEqual(list(self.component.rglob("*.pyc")), [])

        # Use the existing fake-Cargo recorder, but leave the actual validator
        # loader and validation intact in a fresh, default-bytecode process.
        child = f'''
import runpy, sys
from pathlib import Path
from unittest import mock
assert not sys.dont_write_bytecode
namespace = runpy.run_path({str(runner / 'test_resumable_nextest.py')!r})
gate = namespace['gate']
root = Path({str(self.root)!r})
harness = namespace['PlannedRunHarness'](root, [([namespace['event']('ok', 'alpha::one$passes')], 0)])
real_popen = gate.subprocess.Popen
fake_cargo = harness.fake_popen
harness.fake_popen = lambda command, **kwargs: (fake_cargo(command, **kwargs)
    if command[0] == 'cargo' else real_popen(command, **kwargs))
args = namespace['make_args'](root, plan=['-p intent-services --lib'], resume='1')
with mock.patch.object(gate, 'transfer_fixture_identity', return_value=None):
    assert harness.execute(args) == 0
    assert harness.execute(args) == 0
    assert 'resumed: skipped 1 tests already passed for this tree' in harness.output_lines
    assert len(harness.run_commands) == 1
    target = Path({str(self.fixture.payload / 'dist/index.js')!r})
    for invalid in ('corrupt', 'missing'):
        if invalid == 'corrupt':
            target.write_text('tampered')
        else:
            target.unlink()
        with mock.patch.object(gate, 'isolated_output_args', side_effect=AssertionError('Cargo reached')) as cargo:
            try:
                harness.execute(args)
            except RuntimeError as error:
                assert 'callback fixture:' in str(error), str(error)
            else:
                raise AssertionError('invalid fixture received resume credit')
            cargo.assert_not_called()
'''
        result = process([sys.executable, "-S", "-c", child])
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(plan(), before)
        self.assertEqual(git("status", "--porcelain"), "")
        self.assertEqual(list(self.component.rglob("*.pyc")), [])
        for name in ("scripts/new-check.py", "Cargo.toml"):
            with self.subTest(build_wide=name):
                path = self.component / name
                original = path.read_bytes() if path.exists() else None
                path.write_text("# genuine build-wide change\n")
                fallback = plan()
                self.assertEqual(fallback[0], 3, fallback)
                self.assertIn(name, fallback[2])
                if original is None:
                    path.unlink()
                else:
                    path.write_bytes(original)

    def test_corrupt_missing_linked_extra_and_wrong_manifest_are_rejected(self):
        target = self.fixture.payload / "dist/index.js"
        original = target.read_bytes()
        target.write_bytes(b"bad fixture")
        with self.assertRaisesRegex(RuntimeError, "mismatch"):
            self.identity()
        target.write_bytes(original)
        target.unlink()
        with self.assertRaisesRegex(RuntimeError, "missing payload"):
            self.identity()
        target.symlink_to(self.node)
        with self.assertRaisesRegex(RuntimeError, "not a regular file"):
            self.identity()
        target.unlink()
        target.write_bytes(original)
        target.chmod(0o755)
        extra = self.fixture.payload / "extra"
        extra.write_text("extra")
        with self.assertRaisesRegex(RuntimeError, "extra payload"):
            self.identity()
        extra.unlink()
        (self.fixture.payload / "FIXTURE-MANIFEST.json").write_text("{}")
        with self.assertRaisesRegex(RuntimeError, "mismatch"):
            self.identity()

    def test_descriptor_lock_and_runtime_identity_use_canonical_checks(self):
        self.fixture.descriptor["lock_sha256"] = "0" * 64
        self.fixture.descriptor_path.write_text(json.dumps(self.fixture.descriptor))
        with self.assertRaisesRegex(RuntimeError, "manifest lock mismatch"):
            self.identity()
        self.fixture.descriptor["lock_sha256"] = self.fixture.manifest["lock_sha256"]
        self.fixture.manifest["runtime_dependencies"] = {"unexpected": {}}
        self.fixture.descriptor["expected_runtime_packages"] = 1
        self.fixture.seal()
        with self.assertRaisesRegex(RuntimeError, "installed package set mismatch"):
            self.identity()

    def test_platform_node_options_and_node_version_constraints(self):
        with mock.patch.object(self.validator.platform, "machine", return_value="aarch64"):
            with self.assertRaisesRegex(RuntimeError, "Linux x64"):
                self.identity()
        # Host NODE_OPTIONS are hidden from validation rather than refused:
        # see test_host_node_options_are_cleared_only_for_validation.
        self.node_patch.stop()
        with mock.patch.object(self.validator.shutil, "which", return_value=str(self.node)), mock.patch.object(
            self.validator, "command", return_value="v0.0.0"
        ):
            with self.assertRaisesRegex(RuntimeError, "Node version mismatch"):
                self.identity()

    def fake_node(self, directory, version):
        directory.mkdir(parents=True, exist_ok=True)
        node = directory / "node"
        node.write_text(f"#!/bin/sh\nprintf '%s\\n' '{version}'\n")
        node.chmod(0o755)
        return node

    def child_env(self):
        env, _identity, _transfer, _config = gate.prepare_test_env(
            self.root, self.component, [["-p", "intent-acp", "--lib"]], "test")
        return env

    def test_installed_pinned_node_goes_first_on_path_for_checks_and_test_runs(self):
        self.node_patch.stop()
        required = self.fixture.descriptor["tools"]["node"]
        wrong = self.fake_node(self.root / "active", "v24.19.0")
        pinned = self.fake_node(self.root / "nvm/versions/node" / required / "bin", required)
        path = f"{wrong.parent}{os.pathsep}/usr/bin:/bin"
        os.environ.update({"PATH": path, "NVM_DIR": str(self.root / "nvm")})
        with tempfile.TemporaryFile("w+") as stderr, contextlib.redirect_stderr(stderr):
            env = self.child_env()
            identity = self.identity()
            stderr.seek(0)
            output = stderr.read()
        self.assertEqual(env["PATH"].split(os.pathsep)[0], str(pinned.parent))
        self.assertEqual(shutil.which("node", path=env["PATH"]), str(pinned))
        self.assertIn(f"using Node {required} from {pinned.parent}", output)
        self.assertEqual(os.environ["PATH"], path)
        self.assertEqual(identity["node"], str(pinned.resolve()))

    def test_active_pinned_node_leaves_path_unchanged(self):
        self.node_patch.stop()
        required = self.fixture.descriptor["tools"]["node"]
        active = self.fake_node(self.root / "active", required)
        self.fake_node(self.root / "nvm/versions/node" / required / "bin", required)
        path = f"{active.parent}{os.pathsep}/usr/bin:/bin"
        os.environ.update({"PATH": path, "NVM_DIR": str(self.root / "nvm")})
        with tempfile.TemporaryFile("w+") as stderr, contextlib.redirect_stderr(stderr):
            self.assertEqual(self.child_env()["PATH"], path)
            self.assertEqual(self.identity()["node"], str(active.resolve()))

    def test_pinned_node_is_used_when_no_node_is_on_path(self):
        self.node_patch.stop()
        required = self.fixture.descriptor["tools"]["node"]
        pinned = self.fake_node(self.root / "nvm/versions/node" / required / "bin", required)
        empty = self.root / "empty-bin"
        empty.mkdir()
        os.environ.update({"PATH": str(empty), "NVM_DIR": str(self.root / "nvm")})
        with tempfile.TemporaryFile("w+") as stderr, contextlib.redirect_stderr(stderr):
            identity = self.identity()
        self.assertEqual(identity["node"], str(pinned.resolve()))
        self.assertEqual(os.environ["PATH"], str(empty))

    def test_without_installed_pinned_node_the_mismatch_still_refuses(self):
        self.node_patch.stop()
        wrong = self.fake_node(self.root / "active", "v24.19.0")
        os.environ.update({"PATH": f"{wrong.parent}{os.pathsep}/usr/bin:/bin",
                           "NVM_DIR": str(self.root / "no-nvm")})
        with self.assertRaisesRegex(RuntimeError, "Node version mismatch.*no installed Node"):
            self.identity()

    def missing_cache_home(self):
        (self.component / "scripts").mkdir(exist_ok=True)
        (self.component / "scripts/prepare-acp-callback-fixture.py").write_text("")
        os.environ.update({gate.CALLBACK_FIXTURE_ENV: "", "HOME": str(self.root / "home")})
        return self.root / "home/.cache/intent/acp-callback-fixture"

    def test_missing_cache_is_built_from_verified_source_once(self):
        cache = self.missing_cache_home()
        calls = []

        def build(command, **kwargs):
            calls.append((command, kwargs))
            return subprocess.CompletedProcess(command, 0, f"{self.fixture.payload}\n", "")

        stderr = io.StringIO()
        with mock.patch.object(gate, "run_callback_build", side_effect=build), \
                contextlib.redirect_stderr(stderr):
            identity = self.identity()
        self.assertEqual(identity["root"], str(self.fixture.payload))
        self.assertEqual(len(calls), 1)
        command, kwargs = calls[0]
        self.assertEqual(command[-3:], ["--build-from-source", "--cache-dir", str(cache)])
        self.assertNotIn("NODE_OPTIONS", kwargs["env"])
        self.assertIn("building it from verified source", stderr.getvalue())

    def test_failed_source_build_is_one_refusal_naming_its_log(self):
        cache = self.missing_cache_home()

        def build(command, **kwargs):
            kwargs["stderr"].write("{\"event\": \"command-start\"}\ncallback fixture: download failed\n")
            kwargs["stderr"].flush()
            return subprocess.CompletedProcess(command, 1, "", None)

        with mock.patch.object(gate, "run_callback_build", side_effect=build), \
                mock.patch.object(gate, "isolated_output_args") as cargo, \
                contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaisesRegex(RuntimeError, "could not be built from source: download failed") as refused:
                gate.run_nextest(make_args(self.root, plan=["-p intent-acp --lib"]))
            cargo.assert_not_called()
        logs = list(cache.parent.glob("acp-callback-fixture-build-*.log"))
        self.assertEqual(len(logs), 1)
        self.assertIn(str(logs[0]), str(refused.exception))
        self.assertIn("download failed", logs[0].read_text())

    def test_fixture_env_mode_prints_fixture_and_node_directory(self):
        stdout = io.StringIO()
        with mock.patch.object(sys, "argv", [str(SCRIPT), "--callback-fixture-env", str(self.component)]), \
                contextlib.redirect_stdout(stdout):
            self.assertEqual(gate.main(), 0)
        self.assertEqual(stdout.getvalue().splitlines(),
                         [str(self.fixture.payload), str(self.node.parent)])
        self.node.write_text("#!/bin/sh\n")
        self.node.chmod(0o755)
        stdout = io.StringIO()
        with mock.patch.dict(os.environ, {"PATH": f"{self.node.parent}{os.pathsep}/usr/bin:/bin"}), \
                mock.patch.object(sys, "argv", [str(SCRIPT), "--callback-fixture-env", str(self.component)]), \
                contextlib.redirect_stdout(stdout):
            self.assertEqual(gate.main(), 0)
        # The active Node is already the verified one: PATH stays as it is.
        self.assertEqual(stdout.getvalue().split("\n"), [str(self.fixture.payload), "", ""])
        stdout = io.StringIO()
        with mock.patch.object(self.validator.sys, "platform", "darwin"), \
                mock.patch.object(sys, "argv", [str(SCRIPT), "--callback-fixture-env", str(self.component)]), \
                contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(io.StringIO()) as stderr:
            self.assertEqual(gate.main(), 0)
        self.assertEqual(stdout.getvalue(), "")
        self.assertIn("callback fixture tests will fail", stderr.getvalue())

    def test_unsupported_host_points_to_linux_recipe_before_cargo_or_resume(self):
        # Diagnostic coverage through the real launcher/platform check, not a
        # native macOS runtime test. Synthetic payloads never reach Node.
        record = self.root / "cache" / KEY
        record.mkdir(parents=True)
        (record / "complete").write_text("complete\n")
        passed = gate.record_line("alpha::one", "passes", "ok")
        (record / "passed.jsonl").write_text(passed)
        with mock.patch.object(self.validator.sys, "platform", "darwin"), mock.patch.object(
            self.validator.platform, "machine", return_value="arm64"
        ), mock.patch.object(gate, "isolated_output_args") as cargo, mock.patch.object(
            gate, "tree_key", return_value=KEY
        ) as key:
            with self.assertRaisesRegex(RuntimeError, "Linux x64") as refused:
                gate.run_nextest(make_args(self.root, plan=["-p intent-acp --lib"], resume="1"))
            self.assertIn("CONTRIBUTING.md#linux-x64-callback-gates", str(refused.exception))
            self.assertIn("existing authorized Linux x64 host", str(refused.exception))
            self.assertIn("macOS is not supported", str(refused.exception))
            cargo.assert_not_called()
            key.assert_not_called()
            self.validator.prepare.assert_not_called()
            self.validator.urllib.request.urlopen.assert_not_called()
            self.validator.node_tool.assert_not_called()
        self.assertEqual((record / "passed.jsonl").read_text(), passed)
        self.assertEqual(list(record.glob("attempts/*")), [])

    def test_corruption_after_success_cannot_get_complete_resume_credit(self):
        harness = PlannedRunHarness(self.root, [([event("ok", "alpha::one$passes")], 0)])
        for plans in (None, ["-p intent-acp --lib"]):
            with self.subTest(plans=plans):
                harness.runs = [([event("ok", "alpha::one$passes")], 0)]
                args = make_args(self.root, plan=plans)
                self.assertEqual(harness.execute(args), 0)
                self.assertEqual(harness.execute(make_args(self.root, plan=plans, resume="1")), 0)
                target = self.fixture.payload / "dist/index.js"
                original = target.read_bytes()
                target.write_bytes(b"tampered")
                with mock.patch.object(gate, "isolated_output_args") as cargo:
                    with self.assertRaisesRegex(RuntimeError, "mismatch"):
                        harness.execute(make_args(self.root, plan=plans, resume="1"))
                    cargo.assert_not_called()
                target.write_bytes(original)

    def test_verified_identity_changes_resume_key_without_weakening_other_inputs(self):
        with mock.patch.object(gate, "worktree_tree", return_value="tree"), mock.patch.object(
            gate, "submodule_heads", return_value=[]
        ), mock.patch.object(gate, "required_hash", return_value="hash"), mock.patch.object(
            gate, "run", return_value="version"
        ):
            identity = self.identity()
            key = gate.tree_key(self.root, self.component, [], identity)
            self.assertNotEqual(key, gate.tree_key(self.root, self.component, [], None))
            for field in ("root", "descriptor", "manifest", "node", "node-sha256"):
                changed = {**identity, field: "changed"}
                self.assertNotEqual(key, gate.tree_key(self.root, self.component, [], changed), field)
            self.node.write_text("replacement node, same path")
            self.assertNotEqual(identity, self.identity())
            self.assertNotEqual(key, gate.tree_key(self.root, self.component, [], self.identity()))

    def test_replacing_verified_node_cannot_resume_previous_passes(self):
        harness = PlannedRunHarness(self.root, [([event("ok", "alpha::one$passes")], 0)] * 2)
        original_key = gate.tree_key

        def key(*args, **kwargs):
            with mock.patch.object(gate, "worktree_tree", return_value="tree"), mock.patch.object(
                gate, "submodule_heads", return_value=[]
            ), mock.patch.object(gate, "required_hash", return_value="hash"), mock.patch.object(
                gate, "run", return_value="version"
            ):
                return original_key(*args, **kwargs)

        with mock.patch.object(gate, "tree_key", side_effect=key), mock.patch.object(
            gate, "run", side_effect=harness.fake_run
        ), mock.patch.object(gate.subprocess, "Popen", side_effect=harness.fake_popen), contextlib.redirect_stdout(
            harness.stdout
        ):
            args = make_args(self.root, plan=["-p intent-services --lib"], resume="1")
            self.assertEqual(gate.run_nextest(args), 0)
            self.assertEqual(gate.run_nextest(args), 0)
            self.assertEqual(len(harness.run_commands), 1)
            self.node.write_text("different verified Node bytes")
            self.assertEqual(gate.run_nextest(args), 0)
        self.assertEqual(len(harness.run_commands), 2)
        self.assertNotIn("--no-tests", harness.run_commands[1], "stale passes were credited")
        self.assertEqual(len(list((self.root / "cache").iterdir())), 2)

    def test_setup_commands_quote_paths_and_preserve_provisioner_failure(self):
        component = self.root / "repo's component"
        script = component / "scripts/prepare-acp-callback-fixture.py"
        script.parent.mkdir(parents=True)
        log = self.root / "argv.json"
        script.write_text("import json, sys\n"
                          f"open({str(log)!r}, 'w').write(json.dumps(sys.argv[1:]))\n"
                          "sys.exit(7)\n")
        with mock.patch.dict(os.environ, {"HOME": str(self.root / "user's home")}):
            commands = [line.strip() for line in gate.callback_setup_help(component).splitlines()
                        if line.startswith("    ")]
        self.assertEqual(len(commands), 3)
        for command, route in zip(commands, ("--offline", "--bundle", "--build-from-source")):
            result = subprocess.run(["sh", "-c", command], capture_output=True, text=True)
            self.assertEqual(result.returncode, 7, result.stderr)
            argv = json.loads(log.read_text())
            self.assertEqual(argv[:2], ["--cache-dir", str(self.root / "user's home/.cache/intent/acp-callback-fixture")])
            self.assertEqual(argv[2], route)


    def test_setup_help_names_injected_node_options_only_when_set(self):
        component = self.root / "component"
        blocker = "NODE_OPTIONS is set in this shell"
        with mock.patch.dict(os.environ, {"NODE_OPTIONS": "--require /opt/dd-trace/init.js"}):
            help_text = gate.callback_setup_help(component)
        first = help_text.splitlines()[0]
        self.assertIn(blocker, first)
        self.assertIn("env -u NODE_OPTIONS", first)
        self.assertNotIn("dd-trace", help_text, "the preload value is never echoed")
        for value in (None, ""):
            env = {k: v for k, v in os.environ.items() if k != "NODE_OPTIONS"}
            if value is not None:
                env["NODE_OPTIONS"] = value
            with mock.patch.dict(os.environ, env, clear=True):
                unchanged = gate.callback_setup_help(component)
            self.assertNotIn(blocker, unchanged)
            self.assertEqual(unchanged, "\n".join(help_text.splitlines()[1:]))

@unittest.skipUnless(sys.platform == "linux", "canonical fixture integration needs Linux")
@skip_unless_intentd("scripts/test-prepare-acp-callback-fixture.py", "canonical fixture integration needs intentd")
class CallbackValidatorPortabilityTests(unittest.TestCase):
    def test_synthetic_suite_on_arm64_keeps_checks_and_skips_only_native_cli(self):
        suite = unittest.defaultTestLoader.loadTestsFromTestCase(CallbackValidatorTests)
        expected_count = suite.countTestCases()
        result = unittest.TestResult()
        with mock.patch.object(platform, "machine", return_value="aarch64"):
            suite.run(result)
        self.assertTrue(result.wasSuccessful(), result.errors + result.failures)
        self.assertEqual(result.testsRun, expected_count)
        self.assertEqual(
            [(test._testMethodName, reason) for test, reason in result.skipped],
            [("test_cli_loads_canonical_verifier_and_checks_real_node_version_offline",
              "canonical fixture CLI needs a Linux x64 host"),
             ("test_default_bytecode_preflight_preserves_changed_plan_and_resume",
              "canonical fixture CLI needs a Linux x64 host")],
        )


class ResumableNextestTests(unittest.TestCase):
    def setUp(self):
        # These synthetic suites isolate recording/output policy. The real
        # fixture boundary is exercised in test_rust_test_policy.py.
        fixture = mock.patch.object(gate, "transfer_fixture_identity", return_value=None)
        fixture.start()
        self.addCleanup(fixture.stop)
        # These tests isolate journaling/selection; canonical fixture coverage
        # lives in CallbackPreflightTests and CallbackValidatorTests.
        patch = mock.patch.object(gate, "callback_fixture_identity", return_value=None)
        patch.start()
        self.addCleanup(patch.stop)

    def test_pass_events_and_exact_filter(self):
        binary_ids = {
            ("intentd::e2e", "module::passes"): "intentd::e2e",
            ("intent-core::intent_core", "module::unit"): "intent-core",
        }
        event = json.dumps(
            {"type": "test", "event": "ok", "name": "intentd::e2e$module::passes"}
        )
        self.assertEqual(
            gate.parse_recorded_event(event, binary_ids),
            ("intentd::e2e", "module::passes", "ok"),
        )
        unit_event = json.dumps(
            {"type": "test", "event": "ok", "name": "intent-core::intent_core$module::unit"}
        )
        self.assertEqual(
            gate.parse_recorded_event(unit_event, binary_ids),
            ("intent-core", "module::unit", "ok"),
        )
        failed_event = json.dumps(
            {"type": "test", "event": "failed", "name": "intentd::e2e$module::passes"}
        )
        self.assertEqual(
            gate.parse_recorded_event(failed_event, binary_ids),
            ("intentd::e2e", "module::passes", "failed"),
        )
        expression = gate.remaining_filter(
            {("intentd::e2e", "module::passes"), ("intentd::e2e", "module::passes_two")}
        )
        self.assertEqual(
            expression,
            "not ((binary_id(/^intentd::e2e$/) and (test(/^module::passes$/) | "
            "test(/^module::passes_two$/))))",
        )
        for skipped in (
            '{"type":"test","event":"ignored","name":"intentd::e2e$module::passes"}',
            '{"type":"test","event":"started","name":"intentd::e2e$module::passes"}',
            '{"type":"suite","event":"failed"}',
            "not json",
        ):
            self.assertIsNone(gate.parse_recorded_event(skipped, binary_ids))
        self.assertEqual(
            gate.record_line("intentd::e2e", "module::passes", "ok"),
            '{"binary_id": "intentd::e2e", "test": "module::passes"}\n',
        )
        self.assertEqual(
            gate.record_line("intentd::e2e", "module::passes", "failed"),
            '{"binary_id": "intentd::e2e", "test": "module::passes", "outcome": "failed"}\n',
        )

    def test_pass_event_strips_retry_suffix(self):
        binary_ids = {("intentd::e2e", "module::passes"): "intentd::e2e"}
        retried = json.dumps(
            {"type": "test", "event": "ok", "name": "intentd::e2e$module::passes#2"}
        )
        self.assertEqual(
            gate.parse_recorded_event(retried, binary_ids),
            ("intentd::e2e", "module::passes", "ok"),
        )
        unlisted = json.dumps(
            {"type": "test", "event": "ok", "name": "intentd::e2e$module::missing#2"}
        )
        with self.assertRaisesRegex(RuntimeError, "was not listed"):
            gate.parse_recorded_event(unlisted, binary_ids)
        not_a_suffix = json.dumps(
            {"type": "test", "event": "ok", "name": "intentd::e2e$module::passes#2x"}
        )
        with self.assertRaisesRegex(RuntimeError, "was not listed"):
            gate.parse_recorded_event(not_a_suffix, binary_ids)

    def test_list_metadata_maps_target_kinds_to_canonical_binary_ids(self):
        listing = json.dumps(
            {
                "rust-suites": {
                    "intent-core": {
                        "package-name": "intent-core",
                        "binary-name": "intent_core",
                        "binary-id": "intent-core",
                        "testcases": {"unit": {}},
                    },
                    "intentd::bin/intentd": {
                        "package-name": "intentd",
                        "binary-name": "intentd",
                        "binary-id": "intentd::bin/intentd",
                        "testcases": {"binary": {}},
                    },
                }
            }
        )
        self.assertEqual(
            gate.test_binary_ids(listing),
            {
                ("intent-core::intent_core", "unit"): "intent-core",
                ("intentd::intentd", "binary"): "intentd::bin/intentd",
            },
        )

    def test_record_load_merges_and_ignores_partial_line(self):
        with tempfile.TemporaryDirectory() as temporary:
            record = Path(temporary) / "passed.jsonl"
            record.write_text(
                '{"binary_id":"one","test":"a"}\n'
                '{"binary_id":"one","test":"a"}\n'
                '{"binary_id":"two","test":"b"}\n'
                '{"binary_id":',
                encoding="utf-8",
            )
            self.assertEqual(gate.load_passed(record), {("one", "a"), ("two", "b")})

    def test_record_load_lets_a_later_failure_supersede_an_earlier_pass(self):
        with tempfile.TemporaryDirectory() as temporary:
            record = Path(temporary) / "passed.jsonl"
            record.write_text(
                '{"binary_id":"one","test":"a"}\n'
                '{"binary_id":"one","test":"b"}\n'
                '{"binary_id":"two","test":"c","outcome":"ok"}\n'
                '{"binary_id":"one","test":"a","outcome":"failed"}\n'
                '{"binary_id":"one","test":"never","outcome":"failed"}\n'
                '{"binary_id":"two","test":"c","outcome":"failed"}\n'
                '{"binary_id":"two","test":"c"}\n'
                "[]\n",
                encoding="utf-8",
            )
            self.assertEqual(gate.load_passed(record), {("one", "b"), ("two", "c")})

    def test_rust_flags_include_all_cargo_sources(self):
        values = {
            "RUSTFLAGS": "--cfg local",
            "CARGO_ENCODED_RUSTFLAGS": "--cfg\x1fencoded",
            "CARGO_BUILD_RUSTFLAGS": "--cfg build",
            "CARGO_TARGET_X86_64_UNKNOWN_LINUX_GNU_RUSTFLAGS": "--cfg target",
            "UNRELATED": "ignored",
        }
        with mock.patch.dict(os.environ, values, clear=True):
            self.assertEqual(
                gate.rust_flags(),
                {name: value for name, value in values.items() if name != "UNRELATED"},
            )

    def test_nextest_env_hides_progress_bar_unless_caller_overrides(self):
        with mock.patch.dict(os.environ, {"PATH": "/bin"}, clear=True):
            env = gate.nextest_env()
            self.assertEqual(env["NEXTEST_HIDE_PROGRESS_BAR"], "1")
            self.assertEqual(env["NEXTEST_EXPERIMENTAL_LIBTEST_JSON"], "1")
            self.assertEqual(env["PATH"], "/bin")
        with mock.patch.dict(os.environ, {"NEXTEST_HIDE_PROGRESS_BAR": "0"}, clear=True):
            self.assertEqual(gate.nextest_env()["NEXTEST_HIDE_PROGRESS_BAR"], "0")

    def test_prune_removes_only_old_key_directories(self):
        with tempfile.TemporaryDirectory() as temporary:
            cache = Path(temporary)
            old = cache / ("a" * 64)
            recent = cache / ("b" * 64)
            unrelated = cache / "keep-me"
            for path in (old, recent, unrelated):
                path.mkdir()
            old_time = time.time() - gate.MAX_AGE_SECONDS - 10
            old.touch()
            Path(old).chmod(0o700)
            os.utime(old, (old_time, old_time))
            gate.prune(cache)
            self.assertFalse(old.exists())
            self.assertTrue(recent.exists())
            self.assertTrue(unrelated.exists())

    def test_worktree_tree_includes_untracked_files_without_touching_index(self):
        with tempfile.TemporaryDirectory() as temporary:
            repo = Path(temporary)
            subprocess.run(["git", "init", "-q", "-b", "main"], cwd=repo, check=True)
            subprocess.run(
                ["git", "config", "user.email", "test@example.com"], cwd=repo, check=True
            )
            subprocess.run(["git", "config", "user.name", "Test"], cwd=repo, check=True)
            (repo / "tracked.rs").write_text("fn one() {}\n", encoding="utf-8")
            subprocess.run(["git", "add", "tracked.rs"], cwd=repo, check=True)
            subprocess.run(["git", "commit", "-qm", "base"], cwd=repo, check=True)
            clean = gate.worktree_tree(repo)
            (repo / "untracked.rs").write_text("fn two() {}\n", encoding="utf-8")
            changed = gate.worktree_tree(repo)
            self.assertNotEqual(clean, changed)
            staged = subprocess.run(
                ["git", "diff", "--cached", "--quiet"], cwd=repo
            )
            self.assertEqual(staged.returncode, 0)

    def test_tool_config_inherits_default_filter_and_writes_junit(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            config = root / "tree" / "nextest.toml"
            config.parent.mkdir()
            gate.write_tool_config(config, root, "a" * 64)
            parsed = tomli.loads(config.read_text(encoding="utf-8"))
            profile = parsed["profile"]["a" * 64]
            self.assertEqual(profile["inherits"], "default")
            self.assertNotIn("default-filter", profile)
            self.assertEqual(profile["junit"]["path"], "junit.xml")

    def test_complete_marker_fast_path_does_not_invoke_nextest(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            args = make_args(root, resume="1", label=gate.DEFAULT_LABEL, plan=None, base=None)
            first = PlannedRunHarness(root, [([event("ok", "alpha::one$passes")], 0)])
            self.assertEqual(first.execute(args), 0)
            second = PlannedRunHarness(root, [])
            self.assertEqual(second.execute(args), 0)
            self.assertEqual(second.list_commands, [])
            self.assertEqual(second.run_commands, [])
            self.assertIn("resumed: skipped 1 tests already passed", second.stdout.getvalue())

    def test_plans_are_split_with_shlex_and_keyed_in_order(self):
        plans = gate.split_plans(["-p alpha --test one --test two", "-p 'beta' -p gamma --tests "])
        self.assertEqual(
            plans,
            [["-p", "alpha", "--test", "one", "--test", "two"], ["-p", "beta", "-p", "gamma", "--tests"]],
        )
        self.assertEqual(gate.split_plans(None), [])
        forward = gate.plan_key(plans)
        self.assertRegex(forward, r"^[0-9a-f]{64}$")
        self.assertEqual(forward, gate.plan_key(gate.split_plans(["-p alpha  --test one --test two", "-p beta -p gamma --tests"])))
        self.assertNotEqual(forward, gate.plan_key(list(reversed(plans))))

    def test_outcome_events_count_final_attempt_only(self):
        self.assertEqual(
            gate.test_outcome(event("failed", "alpha::one$fails#1")), ("alpha::one$fails", "failed")
        )
        self.assertIsNone(gate.test_outcome(event("started", "alpha::one$fails")))
        self.assertIsNone(gate.test_outcome('{"type":"suite","event":"ok"}'))
        self.assertIsNone(gate.test_outcome("not json"))
        outcomes = {}
        for line in (
            event("failed", "alpha::one$flaky#1"),
            event("ok", "alpha::one$flaky#2"),
            event("ignored", "alpha::one$skipped"),
            event("failed", "alpha::one$fails"),
        ):
            name, outcome = gate.test_outcome(line)
            outcomes[name] = outcome
        self.assertEqual(gate.tally(outcomes), {"passed": 1, "failed": 1, "ignored": 1})

    def test_planned_run_writes_sub_record_and_never_tree_complete(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            plans = ["-p alpha --test one", "-p beta"]
            harness = PlannedRunHarness(
                root,
                [
                    ([event("ok", "alpha::one$passes"), event("ignored", "alpha::one$skipped")], 0),
                    ([event("ok", "alpha::one$fails")], 0),
                ],
            )
            with mock.patch.dict(os.environ):
                os.environ.pop(gate.POSTGRES_URL_ENV, None)
                self.assertEqual(harness.execute(make_args(root, plan=plans)), 0)

            run_dir = root / "cache" / KEY
            record_dir = run_dir / "changed" / gate.plan_key(gate.split_plans(plans))
            self.assertFalse((run_dir / "complete").exists())
            self.assertTrue((record_dir / "complete").is_file())
            self.assertEqual(
                [command[3:6] for command in harness.list_commands],
                [["-p", "alpha", "--test"], ["-p", "beta", "--build-jobs"]],
            )
            self.assertEqual(harness.run_commands[0][3:7], ["-p", "alpha", "--test", "one"])
            self.assertEqual(harness.run_commands[1][3:5], ["-p", "beta"])
            self.assertNotIn("--workspace", harness.run_commands[0])
            self.assertNotIn("--no-tests", harness.run_commands[0])

            for index in (1, 2):
                config = tomli.loads((latest_attempt(record_dir) / f"nextest-{index}.toml").read_text())
                self.assertEqual(config["store"]["dir"], str(record_dir / "attempts"))
                profile = config["profile"][latest_attempt(record_dir).name]
                self.assertEqual(profile["junit"]["path"], f"junit-{index}.xml")
                self.assertNotIn("default-filter", profile)
                self.assertIn(
                    f"--tool-config-file", harness.run_commands[index - 1]
                )
                self.assertIn(f"intent-gate:{latest_attempt(record_dir) / f'nextest-{index}.toml'}", harness.run_commands[index - 1])
                self.assertIn(latest_attempt(record_dir).name, harness.run_commands[index - 1])

            run_record = json.loads((latest_attempt(record_dir) / "run.json").read_text())
            self.assertEqual(run_record["label"], "test-changed")
            self.assertEqual(run_record["intentd"], {"path": str((root / "intentd").resolve()),
                                                     "head": None, "branch": None},
                             "a non-git tree is named with an unknown head, never a guess")
            self.assertEqual(run_record["base"], "origin/main")
            self.assertEqual(run_record["plans"], plans)
            self.assertEqual(run_record["tree_key"], KEY)
            self.assertEqual(run_record["plan_key"], record_dir.name)
            self.assertEqual(run_record["exit_code"], 0)
            self.assertEqual(run_record["skipped_resumed"], 0)
            self.assertEqual((run_record["passed"], run_record["failed"], run_record["ignored"]), (2, 0, 1))
            self.assertRegex(run_record["started_at"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")
            self.assertRegex(run_record["finished_at"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")
            self.assertEqual(
                [{key: result[key] for key in ("plan", "passed", "failed", "ignored", "exit_code")}
                 for result in run_record["results"]],
                [
                    {"plan": plans[0], "passed": 1, "failed": 0, "ignored": 1, "exit_code": 0},
                    {"plan": plans[1], "passed": 1, "failed": 0, "ignored": 0, "exit_code": 0},
                ],
            )

            summary = (
                "[test-changed] summary: 2 passed, 0 failed, 1 skipped/ignored, 0 resumed "
                "(tests already passed for this tree); "
                "test time limits x1 (INTENTD_TEST_TIMEOUT_MULTIPLIER unset)"
            )
            self.assertEqual((latest_attempt(record_dir) / "summary.txt").read_text(), summary + "\n")
            self.assertEqual(
                harness.output_lines[-3:], ["[test-changed] postgres: off (0 tests need it, 0 ran)",
                                            summary, f"[test-changed] record: {latest_attempt(record_dir)}"]
            )
            self.assertEqual(run_record["postgres"], {"on": False, "need": 0, "ran": 0})
            self.assertEqual(
                gate.load_passed(run_dir / "passed.jsonl"),
                {("alpha::one", "passes"), ("alpha::one", "fails")},
            )

    def test_suite_ignored_totals_with_missing_terminal_events(self):
        for planned, resume, individual, failed in product(
            (False, True), ("0", "1"), (False, True), (False, True)
        ):
            with self.subTest(planned=planned, resume=resume,
                              individual=individual, failed=failed), \
                    tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                args = make_args(root, resume=resume)
                if not planned:
                    args.plan = None
                run_dir = root / "cache" / KEY
                run_dir.mkdir(parents=True)
                journal = run_dir / "passed.jsonl"
                if resume == "1":
                    seed = PlannedRunHarness(root, [([event("ok", "alpha::one$passes")], 101)])
                    self.assertEqual(seed.execute(args), 101)
                lines = [event("started", "alpha::one$skipped")]
                if individual:
                    lines.append(event("ignored", "alpha::one$skipped"))
                if resume == "0":
                    lines.append(event("ok", "alpha::one$passes"))
                if failed:
                    lines.append(event("failed", "alpha::one$fails"))
                passed = int(resume == "0")
                status = 100 if failed else 0
                lines.append(suite_event(
                    "failed" if failed else "ok", passed=passed,
                    failed=int(failed), ignored=1, filtered_out=17,
                ))
                harness = PlannedRunHarness(root, [(lines, status)])
                self.assertEqual(harness.execute(args), status)
                record_dir = run_dir
                if planned:
                    record_dir = run_dir / "changed" / gate.plan_key(gate.split_plans(args.plan))
                    result = json.loads((latest_attempt(record_dir) / "run.json").read_text())
                    self.assertEqual(
                        (result["passed"], result["failed"], result["ignored"], result["skipped_resumed"]),
                        (passed, int(failed), 1, int(resume)),
                    )
                expected = gate.summary_line(
                    args.label, {"passed": passed, "failed": int(failed), "ignored": 1}, int(resume)
                )
                self.assertEqual((latest_attempt(record_dir) / "summary.txt").read_text(), expected + "\n")
                self.assertEqual(harness.output_lines[-2], expected)
                self.assertEqual(gate.load_passed(journal), {("alpha::one", "passes")})
                self.assertNotIn("skipped", journal.read_text())
                self.assertEqual((record_dir / "complete").exists(), not failed)

    def test_suite_ignored_totals_are_reconciled_per_suite_and_plan(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            args = make_args(root, plan=["-p alpha", "-p beta"])
            summary = suite_event(ignored=1, passed=0, failed=0)
            lines = [
                event("ignored", "beta::two$skipped"),
                event("started", "alpha::one$skipped"),
                summary,
            ]
            harness = PlannedRunHarness(root, [(lines, 0), ([summary], 0)])
            self.assertEqual(harness.execute(args), 0)
            record_dir = root / "cache" / KEY / "changed" / gate.plan_key(gate.split_plans(args.plan))
            result = json.loads((latest_attempt(record_dir) / "run.json").read_text())
            self.assertEqual(result["ignored"], 3)
            self.assertEqual([row["ignored"] for row in result["results"]], [2, 1])
            self.assertEqual((result["passed"], result["failed"]), (0, 0))

    def test_suite_ignored_count_requires_valid_terminal_summary(self):
        for kind in ("ok", "failed"):
            self.assertEqual(gate.suite_ignored_count(suite_event(kind, ignored=2)), ("alpha::one", 2))
        for line in (
            "not json", "[]", event("ignored", "alpha::one$skipped"),
            suite_event("started", ignored=1), suite_event(),
            suite_event(ignored=-1), suite_event(ignored=True),
            suite_event(ignored="1"), suite_event(ignored=1.5),
            suite_event(crate=None, ignored=1), suite_event(binary="", ignored=1),
            '{"type":"suite","event":"ok","ignored":1}',
            '{"type":"suite","event":"ok","ignored":1,"nextest":[]}',
        ):
            with self.subTest(line=line):
                self.assertIsNone(gate.suite_ignored_count(line))

    def test_suite_ignored_reconciliation_preserves_partial_and_interrupted_results(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)

            def lines():
                yield event("ignored", "alpha::one$skipped")
                yield event("started", "alpha::one$missing")
                yield suite_event(ignored=2, passed=0, failed=0)
                yield event("ignored", "beta::two$skipped")
                raise KeyboardInterrupt

            args = make_args(root)
            harness = PlannedRunHarness(root, [(lines(), 0)])
            with contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(harness.execute(args), 130)
            record_dir = root / "cache" / KEY / "changed" / gate.plan_key(gate.split_plans(args.plan))
            result = json.loads((latest_attempt(record_dir) / "run.json").read_text())
            self.assertEqual((result["passed"], result["failed"], result["ignored"]), (0, 0, 3))
            self.assertFalse((record_dir / "complete").exists())

    def test_planned_run_appends_to_shared_record_and_resumes_in_plan_tests(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            run_dir = root / "cache" / KEY
            run_dir.mkdir(parents=True)
            seed = PlannedRunHarness(root, [([event("ok", "alpha::one$passes")], 101)])
            self.assertEqual(seed.execute(make_args(root)), 101)
            with (run_dir / "passed.jsonl").open('a') as journal:
                journal.write(gate.record_line('other', 'elsewhere', 'ok'))
            harness = PlannedRunHarness(root, [([event("ok", "alpha::one$fails")], 0)])
            self.assertEqual(harness.execute(make_args(root, resume="1")), 0)
            self.assertEqual(harness.run_commands[0][-2:], ["--no-tests", "pass"])
            record_dir = run_dir / "changed" / gate.plan_key(gate.split_plans(["-p alpha --test one"]))
            profile = tomli.loads((latest_attempt(record_dir) / "nextest-1.toml").read_text())["profile"][latest_attempt(record_dir).name]
            self.assertNotIn("default-filter", profile)
            self.assertEqual(
                harness.run_commands[0][harness.run_commands[0].index("-E") + 1],
                gate.RESUME_GROUP_FILTER,
            )
            self.assertEqual(json.loads((latest_attempt(record_dir) / "run.json").read_text())["skipped_resumed"], 1)
            self.assertIn("1 resumed", harness.output_lines[-2])
            self.assertIn("resumed: skipped 1 tests already passed for this tree", harness.output_lines)
            self.assertEqual(
                gate.load_passed(run_dir / "passed.jsonl"),
                {("alpha::one", "passes"), ("alpha::one", "fails"), ("other", "elsewhere")},
            )

    @staticmethod
    def _filtered_listing(testcases):
        return json.dumps({"rust-suites": {"alpha::one": {
            "package-name": "alpha", "binary-name": "one", "binary-id": "alpha::one",
            "testcases": testcases}}})

    def test_fresh_skipped_only_selection_passes_with_warning(self):
        # Regression: a branch changing only an all-#[ignore] test file failed a
        # fresh run with nextest's exit 4 ("no tests to run") while CI passed it.
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            # Mirrors cargo-nextest 0.9.143 for an ignored-only selection: the
            # binary still runs, reporting the skipped test in its suite summary.
            lines = [
                suite_event("started", test_count=1),
                event("started", "alpha::one$skipped"),
                suite_event("ok", passed=0, failed=0, ignored=1, measured=0, filtered_out=0),
            ]
            harness = PlannedRunHarness(root, [(lines, 0)])
            harness.listing = self._filtered_listing({
                "skipped": {"ignored": True, "filter-match": {"status": "mismatch", "reason": "ignored"}},
                "unrelated": {"ignored": False, "filter-match": {"status": "mismatch", "reason": "expression"}},
            })
            stderr = io.StringIO()
            with contextlib.redirect_stderr(stderr):
                self.assertEqual(harness.execute(make_args(root)), 0)
            self.assertEqual(harness.run_commands[0][-2:], ["--no-tests", "warn"])
            self.assertIn("[test-changed] WARNING: selection 1 matched only skipped/ignored tests (1); "
                          "passed with no tests run", stderr.getvalue())

            run_dir = root / "cache" / KEY
            record_dir = run_dir / "changed" / gate.plan_key(gate.split_plans(["-p alpha --test one"]))
            self.assertTrue((record_dir / "complete").is_file())
            attempt = latest_attempt(record_dir)
            proof = json.loads((attempt / "coverage.json").read_text())
            self.assertTrue(proof["complete"], proof["errors"])
            self.assertEqual(proof["categories"]["ignored"], [["alpha::one", "skipped"]])
            self.assertEqual(proof["categories"]["executed-passed"], [])
            self.assertEqual(gate.load_passed(run_dir / "passed.jsonl"), set())

            # The saved receipt validates against its verified listing; a dropped
            # or altered empty-run policy is rejected.
            receipt = json.loads((attempt / "run.json").read_text())
            result = receipt["results"][0]
            members = gate.receipt_inventories(attempt, receipt)[0]
            gate.validate_result_config(attempt, receipt, result, set(), members)
            for command in (result["command"][:-2], [*result["command"][:-1], "pass"]):
                with self.assertRaisesRegex(ValueError, "saved command disagrees"):
                    gate.validate_result_config(attempt, receipt, dict(result, command=command), set(), members)

    def test_failed_skipped_only_selection_does_not_claim_a_pass(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            harness = PlannedRunHarness(root, [([], 101)])
            harness.listing = self._filtered_listing({
                "skipped": {"ignored": True, "filter-match": {"status": "mismatch", "reason": "ignored"}},
            })
            stderr = io.StringIO()
            with contextlib.redirect_stderr(stderr):
                self.assertEqual(harness.execute(make_args(root)), 101)
            self.assertEqual(harness.run_commands[0][-2:], ["--no-tests", "warn"])
            self.assertNotIn("WARNING", stderr.getvalue())

    def test_fresh_empty_selection_still_fails_closed(self):
        # Nothing matched at all usually means a selection or change-map bug:
        # keep nextest's default so the run fails instead of passing vacuously.
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            harness = PlannedRunHarness(root, [([], 4)])
            harness.listing = self._filtered_listing({
                "unrelated": {"ignored": False, "filter-match": {"status": "mismatch", "reason": "expression"}},
                "skipped": {"ignored": True, "filter-match": {"status": "mismatch", "reason": "expression"}},
            })
            stderr = io.StringIO()
            with contextlib.redirect_stderr(stderr):
                self.assertEqual(harness.execute(make_args(root)), 4)
            self.assertNotIn("--no-tests", harness.run_commands[0])
            self.assertNotIn("WARNING", stderr.getvalue())
            record_dir = root / "cache" / KEY / "changed" / gate.plan_key(gate.split_plans(["-p alpha --test one"]))
            self.assertFalse((record_dir / "complete").exists())

    def test_empty_selection_fails_even_when_nextest_lets_it_pass(self):
        # NEXTEST_NO_TESTS=pass (or a profile) relaxes nextest's empty-run
        # failure; a selection that matched nothing must still fail, naming the
        # FEATURES knob (the Postgres store tests are empty without
        # intent-store/postgres).
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            harness = PlannedRunHarness(root, [([], 0)])
            harness.listing = self._filtered_listing({
                "unrelated": {"ignored": False, "filter-match": {"status": "mismatch", "reason": "expression"}},
            })
            stderr = io.StringIO()
            with contextlib.redirect_stderr(stderr):
                self.assertEqual(harness.execute(make_args(root)), 4)
            self.assertIn("matched no tests", stderr.getvalue())
            self.assertIn("FEATURES=intent-store/postgres", stderr.getvalue())
            record_dir = root / "cache" / KEY / "changed" / gate.plan_key(gate.split_plans(["-p alpha --test one"]))
            self.assertFalse((record_dir / "complete").exists())
            run_record = json.loads((latest_attempt(record_dir) / "run.json").read_text())
            self.assertEqual((run_record["exit_code"], run_record["results"][0]["exit_code"]), (4, 4))

    def test_filter_matching_nothing_fails_despite_ignored_tests(self):
        # Regression (intentd#2941): nextest reports every #[ignore] test as
        # mismatch reason "ignored" before evaluating the filter, so a filter
        # matching nothing passed as "matched only skipped/ignored tests".
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            # Mirrors cargo-nextest 0.9.143 for a filter matching nothing: it
            # still announces each ignored test, then exits 4 (no tests to run).
            lines = [
                suite_event("started", test_count=1),
                event("started", "alpha::one$skipped"),
                suite_event("ok", passed=0, failed=0, ignored=1, measured=0, filtered_out=0),
            ]
            harness = PlannedRunHarness(root, [(lines, 4)])
            harness.listing = self._filtered_listing({
                "skipped": {"ignored": True, "filter-match": {"status": "mismatch", "reason": "ignored"}},
                "unrelated": {"ignored": False, "filter-match": {"status": "mismatch", "reason": "expression"}},
            })
            harness.ignored_listing = self._filtered_listing({
                "skipped": {"ignored": True, "filter-match": {"status": "mismatch", "reason": "expression"}},
                "unrelated": {"ignored": False, "filter-match": {"status": "mismatch", "reason": "expression"}},
            })
            stderr = io.StringIO()
            with contextlib.redirect_stderr(stderr):
                self.assertEqual(harness.execute(make_args(root)), 4)
            self.assertEqual(len(harness.ignored_list_commands), 1)
            relist = harness.ignored_list_commands[0]
            self.assertEqual(relist[3:8], ["-p", "alpha", "--test", "one", "--run-ignored"])
            self.assertEqual(relist[8], "all")
            self.assertNotIn("--no-tests", harness.run_commands[0])
            self.assertNotIn("WARNING", stderr.getvalue())
            self.assertIn("[test-changed] ERROR: selection 1 matched no tests: -p alpha --test one; "
                          "check the filter", stderr.getvalue())

            record_dir = root / "cache" / KEY / "changed" / gate.plan_key(gate.split_plans(["-p alpha --test one"]))
            self.assertFalse((record_dir / "complete").exists())
            attempt = latest_attempt(record_dir)
            self.assertTrue((attempt / "listing-1-run-ignored.json").is_file())
            receipt = json.loads((attempt / "run.json").read_text())
            members = gate.receipt_inventories(attempt, receipt)[0]
            self.assertFalse(any(meta["active"] for meta in members.values()))
            gate.validate_result_config(attempt, receipt, receipt["results"][0], set(), members)
            proof = json.loads((attempt / "coverage.json").read_text())
            self.assertFalse(proof["complete"])
            self.assertEqual(proof["errors"], [])
            self.assertEqual(proof["active"], [])

    def test_filter_matching_a_real_ignored_test_still_warns_and_passes(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            lines = [
                suite_event("started", test_count=1),
                event("started", "alpha::one$skipped"),
                event("started", "alpha::one$other_ignored"),
                suite_event("ok", passed=0, failed=0, ignored=2, measured=0, filtered_out=0),
            ]
            harness = PlannedRunHarness(root, [(lines, 0)])
            harness.listing = self._filtered_listing({
                "skipped": {"ignored": True, "filter-match": {"status": "mismatch", "reason": "ignored"}},
                "other_ignored": {"ignored": True, "filter-match": {"status": "mismatch", "reason": "ignored"}},
            })
            harness.ignored_listing = self._filtered_listing({
                "skipped": {"ignored": True, "filter-match": {"status": "matches"}},
                "other_ignored": {"ignored": True, "filter-match": {"status": "mismatch", "reason": "expression"}},
            })
            stderr = io.StringIO()
            with contextlib.redirect_stderr(stderr):
                self.assertEqual(harness.execute(make_args(root)), 0)
            self.assertEqual(harness.run_commands[0][-2:], ["--no-tests", "warn"])
            self.assertIn("matched only skipped/ignored tests (1); passed with no tests run", stderr.getvalue())
            record_dir = root / "cache" / KEY / "changed" / gate.plan_key(gate.split_plans(["-p alpha --test one"]))
            self.assertTrue((record_dir / "complete").is_file())
            attempt = latest_attempt(record_dir)
            proof = json.loads((attempt / "coverage.json").read_text())
            self.assertTrue(proof["complete"], proof["errors"])
            self.assertEqual(proof["active"], [["alpha::one", "skipped"]])
            self.assertEqual(proof["categories"]["ignored"], [["alpha::one", "skipped"]])

    def test_unmatched_ignored_test_cannot_report_an_outcome(self):
        # Announcements of unmatched ignored tests are tolerated, but a pass or
        # failure reported for one is not evidence for the selection.
        for outcome, expected in (("ignored", 0), ("ok", 2), ("failed", 2)):
            with self.subTest(outcome=outcome), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                lines = [
                    suite_event("started", test_count=2),
                    event("started", "alpha::one$skipped"),
                    event(outcome, "alpha::one$skipped"),
                    event("started", "alpha::one$passes"),
                    event("ok", "alpha::one$passes"),
                    suite_event("ok", passed=1, failed=0, ignored=1, measured=0, filtered_out=0),
                ]
                harness = PlannedRunHarness(root, [(lines, 0)])
                harness.listing = self._filtered_listing({
                    "skipped": {"ignored": True, "filter-match": {"status": "mismatch", "reason": "ignored"}},
                    "passes": {"ignored": False, "filter-match": {"status": "matches"}},
                })
                harness.ignored_listing = self._filtered_listing({
                    "skipped": {"ignored": True, "filter-match": {"status": "mismatch", "reason": "expression"}},
                    "passes": {"ignored": False, "filter-match": {"status": "matches"}},
                })
                with contextlib.redirect_stderr(io.StringIO()):
                    self.assertEqual(harness.execute(make_args(root)), expected)
                attempt = latest_attempt(root / "cache" / KEY / "changed" /
                                         gate.plan_key(gate.split_plans(["-p alpha --test one"])))
                proof = json.loads((attempt / "coverage.json").read_text())
                self.assertEqual(proof["active"], [["alpha::one", "passes"]])
                self.assertEqual(proof["complete"], expected == 0, proof["errors"])
                if expected == 0:
                    self.assertEqual(proof["categories"]["executed-passed"], [["alpha::one", "passes"]])
                    self.assertEqual(proof["categories"]["ignored"], [])

    def test_listing_without_ignored_reason_is_not_relisted(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            harness = PlannedRunHarness(root, [([], 4)])
            harness.listing = self._filtered_listing({
                "unrelated": {"ignored": False, "filter-match": {"status": "mismatch", "reason": "expression"}},
            })
            with contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(harness.execute(make_args(root)), 4)
            self.assertEqual(harness.ignored_list_commands, [])

    def test_run_ignored_selection_replaces_existing_policy(self):
        self.assertEqual(gate.run_ignored_selection(["-E", "test(=a)"]), ["-E", "test(=a)", "--run-ignored", "all"])
        self.assertEqual(gate.run_ignored_selection(["--run-ignored", "only", "-E", "x"]),
                         ["-E", "x", "--run-ignored", "all"])
        self.assertEqual(gate.run_ignored_selection(["--run-ignored=only", "-E", "x"]),
                         ["-E", "x", "--run-ignored", "all"])

    def test_inventory_counts_ignored_tests_only_when_the_filter_matches(self):
        listing = self._filtered_listing({
            "hit": {"ignored": True, "filter-match": {"status": "mismatch", "reason": "ignored"}},
            "miss": {"ignored": True, "filter-match": {"status": "mismatch", "reason": "ignored"}},
        })
        members, _ = gate.inventory(listing, {("alpha::one", "hit")})
        self.assertEqual({i for i, m in members.items() if m["active"]}, {("alpha::one", "hit")})
        self.assertTrue(gate.skipped_only(members))
        nothing, _ = gate.inventory(listing, set())
        self.assertFalse(any(m["active"] for m in nothing.values()))
        self.assertEqual(gate.no_tests_args(set(), nothing), [])
        # Legacy receipts (no re-listing) keep their original reading.
        legacy, _ = gate.inventory(listing)
        self.assertTrue(all(m["active"] for m in legacy.values()))

    def test_resumed_empty_selection_fails_unless_it_reuses_its_own_passes(self):
        # Regression: a sibling selection's reused pass gave a matched-nothing
        # selection `--no-tests pass`, so a resumed run passed it vacuously.
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            seed = PlannedRunHarness(root, [([event("ok", "alpha::one$passes")], 0)])
            self.assertEqual(seed.execute(make_args(root, resume="1")), 0)

            plans = ["-p alpha --test one", "-p beta --test two"]
            listings = {
                "alpha": json.dumps({"rust-suites": {"alpha::one": {
                    "package-name": "alpha", "binary-name": "one", "binary-id": "alpha::one",
                    "testcases": {"passes": {"ignored": False, "filter-match": {"status": "matches"}}}}}}),
                "beta": json.dumps({"rust-suites": {"beta::two": {
                    "package-name": "beta", "binary-name": "two", "binary-id": "beta::two",
                    "testcases": {"unrelated": {"ignored": False, "filter-match": {
                        "status": "mismatch", "reason": "expression"}}}}}}),
            }
            harness = PlannedRunHarness(root, [([], 0), ([], 0)])
            original_run = harness.fake_run

            def fake_run(command, cwd, env=None):
                if command[:3] == ["cargo", "nextest", "list"]:
                    harness.list_commands.append(command)
                    return listings[command[command.index("-p") + 1]]
                return original_run(command, cwd, env)

            def fake_popen(command, **kwargs):
                # nextest exits 4 for an empty run unless --no-tests relaxes it.
                harness.run_commands.append(command)
                harness.runs.pop(0)
                empty_ok = command[-2:] in (["--no-tests", "pass"], ["--no-tests", "warn"])
                return FakeProcess([], 0 if empty_ok else 4)

            harness.fake_run = fake_run
            harness.fake_popen = fake_popen
            self.assertEqual(harness.execute(make_args(root, plan=plans, resume="1")), 4)
            self.assertEqual(len(harness.run_commands), 2)
            self.assertEqual(harness.run_commands[0][-2:], ["--no-tests", "pass"])
            self.assertNotIn("--no-tests", harness.run_commands[1])

            record_dir = root / "cache" / KEY / "changed" / gate.plan_key(gate.split_plans(plans))
            self.assertFalse((record_dir / "complete").exists())
            attempt = latest_attempt(record_dir)
            receipt = json.loads((attempt / "run.json").read_text())
            resumed = gate.identity_set(receipt["resumed_tests"])
            self.assertEqual(resumed, {("alpha::one", "passes")})
            inventories = gate.receipt_inventories(attempt, receipt)
            for result in receipt["results"]:
                gate.validate_result_config(attempt, receipt, result, resumed,
                                            inventories[result["selection_index"] - 1])
            # A saved command that relaxes the empty selection is rejected.
            empty = receipt["results"][1]
            legacy = dict(empty, command=[*empty["command"], "--no-tests", "pass"])
            with self.assertRaisesRegex(ValueError, "saved command disagrees"):
                gate.validate_result_config(attempt, receipt, legacy, resumed, inventories[1])

    def test_skipped_only_policy_requires_matched_tests(self):
        skipped = {"active": True, "skipped": True}
        runnable = {"active": True, "skipped": False}
        unmatched = {"active": False, "skipped": False}
        self.assertTrue(gate.skipped_only({"a": skipped, "b": unmatched}))
        self.assertFalse(gate.skipped_only({}))
        self.assertFalse(gate.skipped_only({"b": unmatched}))
        self.assertFalse(gate.skipped_only({"a": skipped, "c": runnable}))
        self.assertEqual(gate.no_tests_args(set(), {"a": skipped}), ["--no-tests", "warn"])
        self.assertEqual(gate.no_tests_args(set(), {"b": unmatched}), [])
        # Only passes reused by this selection's runnable members relax the policy.
        self.assertEqual(gate.no_tests_args({("x", "y")}, {"a": skipped}), ["--no-tests", "warn"])
        self.assertEqual(gate.no_tests_args({("x", "y")}, {"b": unmatched}), [])
        self.assertEqual(gate.no_tests_args({"b"}, {"b": unmatched}), [])
        self.assertEqual(gate.no_tests_args({"a"}, {"a": skipped}), ["--no-tests", "warn"])
        self.assertEqual(gate.no_tests_args({"c"}, {"b": unmatched, "c": runnable}), ["--no-tests", "pass"])
        # A selection that runs real tests but reused none keeps nextest's default.
        self.assertEqual(gate.no_tests_args({"a"}, {"c": runnable}), [])

    def test_planned_complete_marker_short_circuits_unless_forced(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            args = make_args(root, resume="1")
            first = PlannedRunHarness(root, [([event("ok", "alpha::one$passes")], 0)])
            self.assertEqual(first.execute(args), 0)
            second = PlannedRunHarness(root, [])
            self.assertEqual(second.execute(args), 0)
            self.assertEqual(second.list_commands, [])
            self.assertEqual(second.run_commands, [])
            forced = PlannedRunHarness(root, [([event("ok", "alpha::one$passes")], 0)])
            self.assertEqual(forced.execute(make_args(root, resume="1", force="1")), 0)
            self.assertEqual(len(forced.run_commands), 1)
            self.assertNotIn("--no-tests", forced.run_commands[0])
            self.assertIn("[test-changed] GATE_FORCE=1: running every planned test", forced.output_lines)

    def test_failing_planned_run_records_exit_code_and_stops_at_first_failure(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            plans = ["-p alpha --test one", "-p beta"]
            harness = PlannedRunHarness(
                root,
                [([event("ok", "alpha::one$passes"), event("failed", "alpha::one$fails")], 100)],
            )
            self.assertEqual(harness.execute(make_args(root, plan=plans)), 100)
            self.assertEqual(len(harness.run_commands), 1)
            run_dir = root / "cache" / KEY
            record_dir = run_dir / "changed" / gate.plan_key(gate.split_plans(plans))
            self.assertFalse((record_dir / "complete").exists())
            self.assertFalse((run_dir / "complete").exists())
            run_record = json.loads((latest_attempt(record_dir) / "run.json").read_text())
            self.assertEqual(run_record["exit_code"], 100)
            self.assertEqual(len(run_record["results"]), 1)
            self.assertEqual(
                harness.output_lines[-2:],
                [
                    "[test-changed] summary: 1 passed, 1 failed, 0 skipped/ignored, 0 resumed "
                    "(tests already passed for this tree); "
                    "test time limits x1 (INTENTD_TEST_TIMEOUT_MULTIPLIER unset)",
                    f"[test-changed] record: {latest_attempt(record_dir)}",
                ],
            )
            self.assertEqual(
                gate.load_passed(run_dir / "passed.jsonl"), {("alpha::one", "passes")}
            )

    def test_terminal_output_omits_raw_json_events_but_keeps_them_on_disk(self):
        # Agents pipe a noisy gate through `| tail`, which hides its exit code
        # (two failing runs looked green). The events file keeps every line.
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            lines = [
                event("ok", "alpha::one$passes"),
                suite_event("failed", passed=1, failed=1, ignored=0),
                "not json from the child\n",
                event("failed", "alpha::one$fails"),
            ]
            harness = PlannedRunHarness(root, [(lines, 100)])
            self.assertEqual(harness.execute(make_args(root)), 100)
            record_dir = root / "cache" / KEY / "changed" / gate.plan_key(gate.split_plans(["-p alpha --test one"]))
            raw = [line for line in harness.output_lines if line.lstrip().startswith("{")]
            self.assertEqual(raw, [], harness.output_lines)
            self.assertIn("not json from the child", harness.output_lines)
            self.assertEqual(
                harness.output_lines[-2:],
                [
                    "[test-changed] summary: 1 passed, 1 failed, 0 skipped/ignored, 0 resumed "
                    "(tests already passed for this tree); "
                    "test time limits x1 (INTENTD_TEST_TIMEOUT_MULTIPLIER unset)",
                    f"[test-changed] record: {latest_attempt(record_dir)}",
                ],
            )
            self.assertEqual((latest_attempt(record_dir) / "events-1.jsonl").read_text(), "".join(lines))

    def test_no_fail_fast_flag_is_forwarded_only_when_enabled(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            default = PlannedRunHarness(root, [([event("ok", "alpha::one$passes")], 0)])
            self.assertEqual(default.execute(make_args(root)), 0)
            self.assertNotIn("--no-fail-fast", default.run_commands[0])

            enabled = PlannedRunHarness(root, [([event("ok", "alpha::one$passes")], 0)])
            self.assertEqual(enabled.execute(make_args(root, no_fail_fast="1")), 0)
            self.assertIn("--no-fail-fast", enabled.run_commands[0])
            self.assertTrue(
                (root / "cache" / KEY / "changed" / gate.plan_key(gate.split_plans(["-p alpha --test one"])) / "complete").is_file()
            )

            workspace = PlannedRunHarness(root, [([event("ok", "alpha::one$passes")], 0)])
            args = make_args(root, no_fail_fast="1", label=gate.DEFAULT_LABEL, plan=None, base=None)
            self.assertEqual(workspace.execute(args), 0)
            self.assertEqual(workspace.run_commands[0][3], "--workspace")
            self.assertIn("--no-fail-fast", workspace.run_commands[0])

    def test_no_fail_fast_runs_every_plan_and_returns_first_failure(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            plans = ["-p alpha --test one", "-p beta"]
            harness = PlannedRunHarness(
                root,
                [
                    ([event("ok", "alpha::one$passes"), event("failed", "alpha::one$fails")], 100),
                    ([event("ok", "alpha::one$skipped")], 0),
                ],
            )
            self.assertEqual(harness.execute(make_args(root, plan=plans, no_fail_fast="1")), 100)
            self.assertEqual(len(harness.run_commands), 2)
            for command in harness.run_commands:
                self.assertIn("--no-fail-fast", command)
            run_dir = root / "cache" / KEY
            record_dir = run_dir / "changed" / gate.plan_key(gate.split_plans(plans))
            self.assertFalse((record_dir / "complete").exists())
            self.assertFalse((run_dir / "complete").exists())
            run_record = json.loads((latest_attempt(record_dir) / "run.json").read_text())
            self.assertEqual(run_record["exit_code"], 100)
            self.assertEqual(
                [{key: result[key] for key in ("plan", "passed", "failed", "ignored", "exit_code")}
                 for result in run_record["results"]],
                [
                    {"plan": plans[0], "passed": 1, "failed": 1, "ignored": 0, "exit_code": 100},
                    {"plan": plans[1], "passed": 1, "failed": 0, "ignored": 0, "exit_code": 0},
                ],
            )
            self.assertEqual(
                harness.output_lines[-2:],
                [
                    "[test-changed] summary: 2 passed, 1 failed, 0 skipped/ignored, 0 resumed "
                    "(tests already passed for this tree); "
                    "test time limits x1 (INTENTD_TEST_TIMEOUT_MULTIPLIER unset)",
                    f"[test-changed] record: {latest_attempt(record_dir)}",
                ],
            )
            self.assertEqual(
                gate.load_passed(run_dir / "passed.jsonl"),
                {("alpha::one", "passes"), ("alpha::one", "skipped")},
            )

            trailing = PlannedRunHarness(
                root,
                [
                    ([event("ok", "alpha::one$passes")], 0),
                    ([event("failed", "alpha::one$fails")], 100),
                    ([event("failed", "alpha::one$skipped")], 101),
                ],
            )
            three = plans + ["-p gamma"]
            self.assertEqual(trailing.execute(make_args(root, plan=three, no_fail_fast="1")), 100)
            self.assertEqual(len(trailing.run_commands), 3)
            record_three = run_dir / "changed" / gate.plan_key(gate.split_plans(three))
            results = json.loads((latest_attempt(record_three) / "run.json").read_text())["results"]
            self.assertEqual([result["exit_code"] for result in results], [0, 100, 101])
            self.assertFalse((record_three / "complete").exists())

    def test_interrupted_run_terminates_cargo_and_still_prints_record(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)

            def lines():
                yield event("ok", "alpha::one$passes")
                raise KeyboardInterrupt

            harness = PlannedRunHarness(root, [(lines(), 0)])
            with contextlib.redirect_stderr(io.StringIO()) as stderr:
                self.assertEqual(harness.execute(make_args(root)), 130)
            record_dir = root / "cache" / KEY / "changed" / gate.plan_key(gate.split_plans(["-p alpha --test one"]))
            self.assertFalse((record_dir / "complete").exists())
            self.assertEqual(json.loads((latest_attempt(record_dir) / "run.json").read_text())["exit_code"], 130)
            self.assertEqual(harness.output_lines[-1], f"[test-changed] record: {latest_attempt(record_dir)}")
            self.assertIn("1 passed, 0 failed", harness.output_lines[-2])
            self.assertIn("[test-changed] ERROR: interrupted", stderr.getvalue())

    def test_list_failure_still_writes_record_and_returns_its_exit_code(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "intentd").mkdir()
            failure = subprocess.CalledProcessError(101, ["cargo", "nextest", "list"])
            with mock.patch.object(gate, "isolated_output_args", return_value=[]), mock.patch.object(gate, "tree_key", return_value=KEY), mock.patch.object(
                gate, "run", side_effect=failure
            ), mock.patch.object(
                gate.subprocess, "Popen", side_effect=AssertionError("run must not start")
            ), contextlib.redirect_stdout(io.StringIO()) as stdout, contextlib.redirect_stderr(
                io.StringIO()
            ) as stderr:
                self.assertEqual(gate.run_nextest(make_args(root)), 101)
            record_dir = root / "cache" / KEY / "changed" / gate.plan_key(gate.split_plans(["-p alpha --test one"]))
            summary = (
                "[test-changed] summary: 0 passed, 0 failed, 0 skipped/ignored, 0 resumed "
                "(tests already passed for this tree); "
                "test time limits x1 (INTENTD_TEST_TIMEOUT_MULTIPLIER unset)"
            )
            self.assertEqual(
                stdout.getvalue().splitlines(),
                ["[test-changed] test time limits x1 (INTENTD_TEST_TIMEOUT_MULTIPLIER unset)",
                 "[test-changed] isolated Cargo outputs: ",
                 "[test-changed] postgres: off (0 tests need it, 0 ran)",
                 summary, f"[test-changed] record: {latest_attempt(record_dir)}"]
            )
            self.assertIn("[test-changed] ERROR:", stderr.getvalue())
            self.assertEqual((latest_attempt(record_dir) / "summary.txt").read_text(), summary + "\n")
            run_record = json.loads((latest_attempt(record_dir) / "run.json").read_text())
            self.assertEqual(run_record["exit_code"], 101)
            self.assertEqual(run_record["results"], [])
            self.assertFalse((record_dir / "complete").exists())

    def test_sigterm_terminates_cargo_and_finalizes_with_143(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)

            def lines():
                yield event("ok", "alpha::one$passes")
                os.kill(os.getpid(), gate.signal.SIGTERM)
                time.sleep(5)
                raise AssertionError("SIGTERM handler did not interrupt the stream")

            previous = gate.signal.getsignal(gate.signal.SIGTERM)
            harness = PlannedRunHarness(root, [(lines(), 0)])
            with contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(harness.execute(make_args(root)), 143)
            self.assertIs(gate.signal.getsignal(gate.signal.SIGTERM), previous)
            record_dir = root / "cache" / KEY / "changed" / gate.plan_key(gate.split_plans(["-p alpha --test one"]))
            self.assertFalse((record_dir / "complete").exists())
            run_record = json.loads((latest_attempt(record_dir) / "run.json").read_text())
            self.assertEqual(run_record["exit_code"], 143)
            self.assertEqual(run_record["results"][0]["exit_code"], None)
            self.assertEqual(run_record["passed"], 1)
            self.assertEqual(harness.output_lines[-1], f"[test-changed] record: {latest_attempt(record_dir)}")

    def test_sigterm_to_real_process_leaves_durable_record(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "intentd").mkdir()
            marker = root / "terminated"
            child_code = f"""
import importlib.util, json, os, sys, time
from pathlib import Path
from unittest import mock
spec = importlib.util.spec_from_file_location("resumable_nextest", {str(SCRIPT)!r})
gate = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gate)
from types import SimpleNamespace

class Proc:
    def __init__(self):
        self.stdout = self.lines()
    def lines(self):
        yield {event("ok", "alpha::one$passes")!r}
        yield "entry\\n"
        while True:
            time.sleep(0.05)
    def terminate(self):
        Path({str(marker)!r}).write_text("terminated")
    def wait(self):
        return -15

args = SimpleNamespace(repo_root=Path({str(root)!r}), intentd_dir="intentd", cache_dir=Path({str(root / "cache")!r}),
    resume="0", force="0", no_fail_fast="0", build_jobs="2", test_threads="1", label="test-changed",
    plan=["-p alpha --test one"], base=None)
with mock.patch.object(gate, "tree_key", return_value={KEY!r}), mock.patch.object(
    gate, "run", return_value={LISTING!r}
), mock.patch.object(gate, "isolated_output_args", return_value=[]
), mock.patch.object(gate.subprocess, "Popen", side_effect=lambda *a, **k: Proc()):
    raise SystemExit(gate.run_nextest(args))
"""
            child = subprocess.Popen(
                [sys.executable, "-c", child_code],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            assert child.stdout is not None
            try:
                for line in child.stdout:
                    if line == "entry\n":
                        break
                else:
                    self.fail("child never reached the streaming loop")
                child.send_signal(gate.signal.SIGTERM)
                remaining, stderr = child.communicate(timeout=20)
            finally:
                if child.poll() is None:
                    child.kill()
                    child.wait()
            record_dir = root / "cache" / KEY / "changed" / gate.plan_key(gate.split_plans(["-p alpha --test one"]))
            self.assertEqual(child.returncode, 143, stderr)
            self.assertTrue(marker.is_file(), "nextest child was not terminated")
            self.assertEqual(remaining.splitlines()[-1], f"[test-changed] record: {latest_attempt(record_dir)}")
            self.assertIn("1 passed, 0 failed", remaining.splitlines()[-2])
            self.assertIn("ERROR: interrupted", stderr)
            self.assertFalse((record_dir / "complete").exists())
            receipt = json.loads((latest_attempt(record_dir) / "run.json").read_text())
            self.assertEqual(receipt["exit_code"], 143)
            self.assertEqual(receipt["results"][0]["native_exit_code"], -15)
            self.assertIsNotNone(receipt["finished_at"])
            self.assertIsNotNone(receipt["results"][0]["finished_at"])

    def test_ignored_only_completed_plan_resumes_without_nextest(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            harness = PlannedRunHarness(root, [([event("ignored", "alpha::one$skipped")], 0)])
            self.assertEqual(harness.execute(make_args(root)), 0)
            record_dir = root / "cache" / KEY / "changed" / gate.plan_key(gate.split_plans(["-p alpha --test one"]))
            self.assertTrue((record_dir / "complete").is_file())
            self.assertEqual(gate.load_passed(root / "cache" / KEY / "passed.jsonl"), set())

            second = PlannedRunHarness(root, [])
            self.assertEqual(second.execute(make_args(root, resume="1")), 0)
            self.assertEqual(second.list_commands, [])
            self.assertEqual(second.run_commands, [])
            self.assertIn("resumed: skipped 0 tests already passed", second.stdout.getvalue())

            forced = PlannedRunHarness(root, [([event("ignored", "alpha::one$skipped")], 0)])
            self.assertEqual(forced.execute(make_args(root, resume="1", force="1")), 0)
            self.assertEqual(len(forced.run_commands), 1)

    def test_forced_rerun_with_failing_list_clears_stale_complete(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            first = PlannedRunHarness(root, [([event("ok", "alpha::one$passes")], 0)])
            self.assertEqual(first.execute(make_args(root)), 0)
            record_dir = root / "cache" / KEY / "changed" / gate.plan_key(gate.split_plans(["-p alpha --test one"]))
            self.assertTrue((record_dir / "complete").is_file())

            failure = subprocess.CalledProcessError(101, ["cargo", "nextest", "list"])
            with mock.patch.object(gate, "isolated_output_args", return_value=[]), mock.patch.object(gate, "tree_key", return_value=KEY), mock.patch.object(
                gate, "run", side_effect=failure
            ), mock.patch.object(
                gate.subprocess, "Popen", side_effect=AssertionError("run must not start")
            ), contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(
                io.StringIO()
            ):
                self.assertEqual(gate.run_nextest(make_args(root, resume="1", force="1")), 101)
            self.assertFalse((record_dir / "complete").exists())
            self.assertEqual(json.loads((latest_attempt(record_dir) / "run.json").read_text())["exit_code"], 101)

            third = PlannedRunHarness(root, [([], 0)])
            self.assertEqual(third.execute(make_args(root, resume="1")), 0)
            self.assertEqual(len(third.list_commands), 1)
            self.assertEqual(len(third.run_commands), 1)
            self.assertTrue((record_dir / "complete").is_file())

    def test_forced_rerun_interrupted_during_list_clears_stale_complete(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            first = PlannedRunHarness(root, [([event("ok", "alpha::one$passes")], 0)])
            self.assertEqual(first.execute(make_args(root)), 0)
            record_dir = root / "cache" / KEY / "changed" / gate.plan_key(gate.split_plans(["-p alpha --test one"]))
            self.assertTrue((record_dir / "complete").is_file())

            def terminated_list(command, cwd, env=None):
                os.kill(os.getpid(), gate.signal.SIGTERM)
                time.sleep(5)
                raise AssertionError("SIGTERM handler did not interrupt the list step")

            with mock.patch.object(gate, "isolated_output_args", return_value=[]), mock.patch.object(gate, "tree_key", return_value=KEY), mock.patch.object(
                gate, "run", side_effect=terminated_list
            ), mock.patch.object(
                gate.subprocess, "Popen", side_effect=AssertionError("run must not start")
            ), contextlib.redirect_stdout(io.StringIO()) as stdout, contextlib.redirect_stderr(
                io.StringIO()
            ):
                self.assertEqual(gate.run_nextest(make_args(root, resume="1", force="1")), 143)
            self.assertFalse((record_dir / "complete").exists())
            self.assertEqual(json.loads((latest_attempt(record_dir) / "run.json").read_text())["exit_code"], 143)
            self.assertEqual(
                stdout.getvalue().splitlines()[-1], f"[test-changed] record: {latest_attempt(record_dir)}"
            )

            third = PlannedRunHarness(root, [([], 0)])
            self.assertEqual(third.execute(make_args(root, resume="1")), 0)
            self.assertEqual(len(third.run_commands), 1)

    def test_workspace_forced_rerun_with_failing_list_clears_stale_complete(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "intentd").mkdir()
            run_dir = root / "cache" / KEY
            run_dir.mkdir(parents=True)
            (run_dir / "complete").write_text("complete\n", encoding="utf-8")
            (run_dir / "passed.jsonl").write_text(
                '{"binary_id":"alpha::one","test":"passes"}\n', encoding="utf-8"
            )
            failure = subprocess.CalledProcessError(101, ["cargo", "nextest", "list"])
            args = make_args(root, resume="1", force="1", label=gate.DEFAULT_LABEL, plan=None, base=None)
            with mock.patch.object(gate, "isolated_output_args", return_value=[]), mock.patch.object(gate, "tree_key", return_value=KEY), mock.patch.object(
                gate, "run", side_effect=failure
            ), mock.patch.object(
                gate.subprocess, "Popen", side_effect=AssertionError("run must not start")
            ), contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(
                io.StringIO()
            ):
                self.assertEqual(gate.run_nextest(args), 101)
            self.assertFalse((run_dir / "complete").exists())
            self.assertEqual(
                gate.load_passed(run_dir / "passed.jsonl"), {("alpha::one", "passes")}
            )

    def test_handled_runtime_error_records_the_cli_exit_code(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            harness = PlannedRunHarness(root, [([event("ok", "beta::two$unlisted")], 0)])
            harness.listing = LISTING
            argv = [
                "resumable_nextest.py",
                "--repo-root", str(root),
                "--intentd-dir", "intentd",
                "--cache-dir", str(root / "cache"),
                "--build-jobs", "2",
                "--test-threads", "1",
                "--label", "test-changed",
                "--plan", "-p alpha --test one",
            ]
            with mock.patch.object(gate, "tree_key", return_value=KEY), mock.patch.object(
                gate, "run", side_effect=harness.fake_run
            ), mock.patch.object(
                gate.subprocess, "Popen", side_effect=harness.fake_popen
            ), mock.patch.object(gate.sys, "argv", argv), contextlib.redirect_stdout(
                io.StringIO()
            ) as stdout, contextlib.redirect_stderr(io.StringIO()) as stderr:
                exit_code = gate.main()
            self.assertEqual(exit_code, 2)
            self.assertIn("ERROR: nextest test identifier was not listed", stderr.getvalue())
            record_dir = root / "cache" / KEY / "changed" / gate.plan_key(gate.split_plans(["-p alpha --test one"]))
            run_record = json.loads((latest_attempt(record_dir) / "run.json").read_text())
            self.assertEqual(run_record["exit_code"], exit_code)
            self.assertFalse((record_dir / "complete").exists())
            self.assertEqual(stdout.getvalue().splitlines()[-1], f"[test-changed] record: {latest_attempt(record_dir)}")

    def test_failure_exit_codes_match_main_and_interpreter(self):
        self.assertEqual(gate.failure_exit_code(RuntimeError("x")), gate.HANDLED_ERROR_EXIT)
        self.assertEqual(gate.failure_exit_code(OSError("x")), gate.HANDLED_ERROR_EXIT)
        self.assertEqual(gate.failure_exit_code(subprocess.CalledProcessError(101, ["cargo"])), 101)
        self.assertEqual(gate.failure_exit_code(KeyboardInterrupt()), 130)
        self.assertEqual(gate.failure_exit_code(gate.Terminated(gate.signal.SIGTERM)), 143)
        self.assertEqual(gate.failure_exit_code(AssertionError("x")), 1)

    def test_workspace_fast_path_still_requires_passed_record(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "intentd").mkdir()
            run_dir = root / "cache" / KEY
            run_dir.mkdir(parents=True)
            (run_dir / "complete").write_text("complete\n", encoding="utf-8")
            harness = PlannedRunHarness(root, [([event("ok", "alpha::one$passes")], 0)])
            args = make_args(root, resume="1", label=gate.DEFAULT_LABEL, plan=None, base=None)
            self.assertEqual(harness.execute(args), 0)
            self.assertEqual(len(harness.run_commands), 1)

    def test_workspace_run_keeps_scope_marker_and_appends_attempt_path(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            harness = PlannedRunHarness(
                root,
                [([event("ok", "alpha::one$passes"), event("ignored", "alpha::one$skipped")], 0)],
            )
            args = make_args(root, resume="1", label=gate.DEFAULT_LABEL, plan=None, base=None)
            self.assertEqual(harness.execute(args), 0)
            run_dir = root / "cache" / KEY
            self.assertEqual(harness.list_commands[0][3], "--workspace")
            self.assertEqual(harness.run_commands[0][3], "--workspace")
            self.assertIn(latest_attempt(run_dir).name, harness.run_commands[0])
            self.assertTrue((run_dir / "complete").is_file())
            self.assertFalse((run_dir / "changed").exists())
            self.assertTrue((latest_attempt(run_dir) / "run.json").exists())
            config = tomli.loads((latest_attempt(run_dir) / "nextest.toml").read_text())
            self.assertEqual(config["store"]["dir"], str(run_dir / "attempts"))
            self.assertEqual(config["profile"][latest_attempt(run_dir).name]["junit"]["path"], "junit.xml")
            summary = (
                "[test-intentd] summary: 1 passed, 0 failed, 1 skipped/ignored, 0 resumed "
                "(tests already passed for this tree); "
                "test time limits x1 (INTENTD_TEST_TIMEOUT_MULTIPLIER unset)"
            )
            self.assertEqual(harness.output_lines[0],
                             "[test-intentd] test time limits x1 (INTENTD_TEST_TIMEOUT_MULTIPLIER unset)")
            self.assertEqual(
                harness.output_lines[2:],
                [
                    "[test-intentd] no passed-test record for this tree; running the complete suite",
                    "[test-intentd] postgres: off (0 tests need it, 0 ran)",
                    summary,
                    f"[test-intentd] record: {latest_attempt(run_dir)}",
                ],
            )
            self.assertEqual((latest_attempt(run_dir) / "summary.txt").read_text(), summary + "\n")

    def test_forced_failure_supersedes_earlier_pass_so_resume_reruns_it(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            run_dir = root / "cache" / KEY
            run_dir.mkdir(parents=True)
            (run_dir / "passed.jsonl").write_text(
                '{"binary_id":"other","test":"elsewhere"}\n', encoding="utf-8"
            )
            record_dir = run_dir / "changed" / gate.plan_key(gate.split_plans(["-p alpha --test one"]))
            passes = event("ok", "alpha::one$passes")

            first = PlannedRunHarness(root, [([passes, event("ok", "alpha::one$fails")], 0)])
            self.assertEqual(first.execute(make_args(root)), 0)
            self.assertTrue((record_dir / "complete").is_file())

            forced = PlannedRunHarness(root, [([passes, event("failed", "alpha::one$fails")], 100)])
            self.assertEqual(forced.execute(make_args(root, resume="1", force="1")), 100)
            self.assertFalse((record_dir / "complete").exists())
            self.assertEqual(
                gate.load_passed(run_dir / "passed.jsonl"),
                {("alpha::one", "passes"), ("other", "elsewhere")},
            )
            lines = (run_dir / "passed.jsonl").read_text().splitlines()
            row = json.loads(lines[-1])
            self.assertEqual((row['binary_id'], row['test'], row['outcome']), ('alpha::one', 'fails', 'failed'))
            self.assertIn('attempt', row)

            resumed = PlannedRunHarness(root, [([event("failed", "alpha::one$fails")], 100)])
            self.assertEqual(resumed.execute(make_args(root, resume="1")), 100)
            self.assertEqual(len(resumed.list_commands), 1)
            self.assertEqual(len(resumed.run_commands), 1)
            profile = tomli.loads((latest_attempt(record_dir) / "nextest-1.toml").read_text())["profile"][latest_attempt(record_dir).name]
            self.assertNotIn("default-filter", profile)
            self.assertEqual(
                resumed.run_commands[0][resumed.run_commands[0].index("-E") + 1],
                gate.RESUME_GROUP_FILTER,
            )
            self.assertFalse((record_dir / "complete").exists())
            run_record = json.loads((latest_attempt(record_dir) / "run.json").read_text())
            self.assertEqual(run_record["exit_code"], 100)
            self.assertEqual((run_record["failed"], run_record["skipped_resumed"]), (1, 1))

            fixed = PlannedRunHarness(root, [([event("ok", "alpha::one$fails")], 0)])
            self.assertEqual(fixed.execute(make_args(root, resume="1")), 0)
            self.assertEqual(len(fixed.run_commands), 1)
            self.assertTrue((record_dir / "complete").is_file())
            self.assertEqual(
                gate.load_passed(run_dir / "passed.jsonl"),
                {("alpha::one", "passes"), ("alpha::one", "fails"), ("other", "elsewhere")},
            )

    def test_workspace_resume_excludes_test_that_failed_in_a_later_planned_run(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            run_dir = root / "cache" / KEY
            workspace = make_args(root, resume="1", label=gate.DEFAULT_LABEL, plan=None, base=None)
            all_pass = [event("ok", "alpha::one$passes"), event("ok", "alpha::one$fails")]
            self.assertEqual(PlannedRunHarness(root, [(all_pass, 0)]).execute(workspace), 0)
            self.assertTrue((run_dir / "complete").is_file())

            planned = PlannedRunHarness(root, [([event("failed", "alpha::one$fails")], 100)])
            self.assertEqual(planned.execute(make_args(root, resume="1", force="1")), 100)
            self.assertFalse((run_dir / "complete").exists())
            self.assertEqual(gate.load_passed(run_dir / "passed.jsonl"), {("alpha::one", "passes")})

            resumed = PlannedRunHarness(root, [([event("failed", "alpha::one$fails")], 100)])
            self.assertEqual(resumed.execute(workspace), 100)
            self.assertEqual(len(resumed.run_commands), 1)
            self.assertEqual(resumed.run_commands[0][3], "--workspace")
            config = tomli.loads((latest_attempt(run_dir) / "nextest.toml").read_text())
            self.assertNotIn("default-filter", config["profile"][latest_attempt(run_dir).name])
            self.assertEqual(
                resumed.run_commands[0][resumed.run_commands[0].index("-E") + 1],
                gate.RESUME_GROUP_FILTER,
            )
            self.assertFalse((run_dir / "complete").exists())
            self.assertIn("1 failed", resumed.output_lines[-2])

    def test_completed_plan_does_not_fast_path_over_a_failure_recorded_by_another_plan(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            run_dir = root / "cache" / KEY
            plan_b = make_args(root, resume="1", plan=["-p alpha"])
            record_b = run_dir / "changed" / gate.plan_key(gate.split_plans(["-p alpha"]))
            all_pass = [event("ok", "alpha::one$passes"), event("ok", "alpha::one$fails")]
            self.assertEqual(PlannedRunHarness(root, [(all_pass, 0)]).execute(plan_b), 0)
            self.assertTrue((record_b / "complete").is_file())

            plan_a = PlannedRunHarness(root, [([event("failed", "alpha::one$fails")], 100)])
            self.assertEqual(plan_a.execute(make_args(root, resume="1", force="1")), 100)
            self.assertFalse((record_b / "complete").exists())

            rerun = PlannedRunHarness(root, [([event("ok", "alpha::one$fails")], 0)])
            self.assertEqual(rerun.execute(plan_b), 0)
            self.assertEqual(len(rerun.list_commands), 1)
            self.assertEqual(len(rerun.run_commands), 1)
            profile = tomli.loads((latest_attempt(record_b) / "nextest-1.toml").read_text())["profile"][latest_attempt(record_b).name]
            self.assertNotIn("default-filter", profile)
            self.assertEqual(
                rerun.run_commands[0][rerun.run_commands[0].index("-E") + 1],
                gate.RESUME_GROUP_FILTER,
            )
            self.assertNotIn("resumed: skipped 2 tests already passed for this tree", rerun.output_lines)
            self.assertTrue((record_b / "complete").is_file())

            skip = PlannedRunHarness(root, [])
            self.assertEqual(skip.execute(plan_b), 0)
            self.assertEqual(skip.run_commands, [])
            self.assertEqual(skip.list_commands, [])
            self.assertEqual(
                skip.output_lines, ["[test-changed] test time limits x1 (INTENTD_TEST_TIMEOUT_MULTIPLIER unset)",
                                    "resumed: skipped 2 tests already passed for this tree",
                                    f"[test-changed] record: {latest_attempt(record_b)}"]
            )

    def test_invalidate_completion_markers_drops_tree_and_every_plan_marker(self):
        with tempfile.TemporaryDirectory() as temporary:
            run_dir = Path(temporary)
            (run_dir / "complete").write_text("complete\n", encoding="utf-8")
            for plan in ("aaaa", "bbbb"):
                (run_dir / "changed" / plan).mkdir(parents=True)
                (run_dir / "changed" / plan / "complete").write_text("complete\n", encoding="utf-8")
                (run_dir / "changed" / plan / "run.json").write_text("{}\n", encoding="utf-8")
            (run_dir / "passed.jsonl").write_text('{"binary_id":"x","test":"y"}\n', encoding="utf-8")
            gate.invalidate_completion_markers(run_dir)
            self.assertFalse((run_dir / "complete").exists())
            self.assertEqual(list((run_dir / "changed").glob("*/complete")), [])
            self.assertTrue((run_dir / "changed" / "aaaa" / "run.json").is_file())
            self.assertEqual(gate.load_passed(run_dir / "passed.jsonl"), {("x", "y")})
            gate.invalidate_completion_markers(run_dir / "missing")

    def test_observed_failure_invalidates_markers_before_the_run_finishes(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            run_dir = root / "cache" / KEY
            plan_b = make_args(root, resume="1", plan=["-p alpha"])
            record_b = run_dir / "changed" / gate.plan_key(gate.split_plans(["-p alpha"]))
            all_pass = [event("ok", "alpha::one$passes"), event("ok", "alpha::one$fails")]
            workspace = make_args(root, resume="1", label=gate.DEFAULT_LABEL, plan=None, base=None)
            self.assertEqual(PlannedRunHarness(root, [(all_pass, 0)]).execute(workspace), 0)
            self.assertEqual(PlannedRunHarness(root, [([], 0)]).execute(plan_b), 0)
            self.assertTrue((run_dir / "complete").is_file())
            self.assertTrue((record_b / "complete").is_file())

            def lines():
                yield event("failed", "alpha::one$fails")
                raise KeyboardInterrupt

            forced = PlannedRunHarness(root, [(lines(), 0)])
            with contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(forced.execute(make_args(root, resume="1", force="1")), 130)
            self.assertFalse((run_dir / "complete").exists())
            self.assertFalse((record_b / "complete").exists())
            self.assertEqual(gate.load_passed(run_dir / "passed.jsonl"), {("alpha::one", "passes")})

    def test_truncating_the_shared_journal_drops_every_completion_marker(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            run_dir = root / "cache" / KEY
            plan_b = make_args(root, resume="1", plan=["-p alpha"])
            record_b = run_dir / "changed" / gate.plan_key(gate.split_plans(["-p alpha"]))
            all_pass = [event("ok", "alpha::one$passes"), event("ok", "alpha::one$fails")]
            workspace = make_args(root, resume="1", label=gate.DEFAULT_LABEL, plan=None, base=None)
            self.assertEqual(PlannedRunHarness(root, [(all_pass, 0)]).execute(workspace), 0)
            self.assertEqual(PlannedRunHarness(root, [([], 0)]).execute(plan_b), 0)
            self.assertTrue((run_dir / "complete").is_file())
            self.assertTrue((record_b / "complete").is_file())

            def lines():
                raise KeyboardInterrupt
                yield

            full = PlannedRunHarness(root, [(lines(), 0)])
            with contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(
                    full.execute(make_args(root, label=gate.DEFAULT_LABEL, plan=None, base=None)),
                    130,
                )
            self.assertEqual(len(full.run_commands), 1)
            self.assertEqual((run_dir / "passed.jsonl").read_text(), "")
            self.assertFalse((run_dir / "complete").exists())
            self.assertFalse((record_b / "complete").exists())

            rerun = PlannedRunHarness(root, [(all_pass, 0)])
            self.assertEqual(rerun.execute(plan_b), 0)
            self.assertEqual(len(rerun.run_commands), 1)
            self.assertTrue((record_b / "complete").is_file())

    def test_plan_marker_cannot_outlive_a_failure_erased_by_an_interrupted_full_run(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            run_dir = root / "cache" / KEY
            plan_b = make_args(root, resume="1", plan=["-p alpha"])
            record_b = run_dir / "changed" / gate.plan_key(gate.split_plans(["-p alpha"]))
            all_pass = [event("ok", "alpha::one$passes"), event("ok", "alpha::one$fails")]
            self.assertEqual(PlannedRunHarness(root, [(all_pass, 0)]).execute(plan_b), 0)
            self.assertTrue((record_b / "complete").is_file())

            plan_a = PlannedRunHarness(root, [([event("failed", "alpha::one$fails")], 100)])
            self.assertEqual(plan_a.execute(make_args(root, resume="1", force="1")), 100)
            self.assertFalse((record_b / "complete").exists())
            self.assertIn(("alpha::one", "fails"), gate.load_outcomes(run_dir / "passed.jsonl"))

            def lines():
                yield event("ok", "alpha::one$passes")
                raise KeyboardInterrupt

            full = PlannedRunHarness(root, [(lines(), 0)])
            with contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(
                    full.execute(make_args(root, label=gate.DEFAULT_LABEL, plan=None, base=None)),
                    130,
                )
            self.assertEqual(gate.load_outcomes(run_dir / "passed.jsonl"), {("alpha::one", "passes"): "ok"})
            self.assertFalse((run_dir / "complete").exists())
            self.assertFalse((record_b / "complete").exists())

            resumed = PlannedRunHarness(root, [([event("failed", "alpha::one$fails")], 100)])
            self.assertEqual(resumed.execute(plan_b), 100)
            self.assertEqual(len(resumed.list_commands), 1)
            self.assertEqual(len(resumed.run_commands), 1)
            profile = tomli.loads((latest_attempt(record_b) / "nextest-1.toml").read_text())["profile"][latest_attempt(record_b).name]
            self.assertNotIn("default-filter", profile)
            self.assertEqual(
                resumed.run_commands[0][resumed.run_commands[0].index("-E") + 1],
                gate.RESUME_GROUP_FILTER,
            )
            self.assertNotIn("resumed: skipped 2 tests already passed for this tree", resumed.output_lines)
            self.assertFalse((record_b / "complete").exists())


class IsolatedOutputTests(unittest.TestCase):
    def test_stable_checkout_identity_and_separate_storage_roots(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            first = root / "first"
            first.mkdir()
            alias = root / "alias"
            alias.symlink_to(first, target_is_directory=True)
            metadata = {"target_directory": str(root / "target"),
                        "build_directory": str(root / "build 🚀")}
            with mock.patch.object(gate, "run", return_value=json.dumps(metadata)) as run:
                original = gate.isolated_output_args(first, ["--config", "profile.test.debug=0"], {})
                self.assertEqual(original, gate.isolated_output_args(alias, [], {}))
                with mock.patch.object(gate, "run", return_value=json.dumps({
                    "target_directory": original[1],
                    "build_directory": json.loads(original[3].split("=", 1)[1]),
                })):
                    self.assertEqual(original, gate.isolated_output_args(first, [], {}))
                parsed = tomli.loads(original[3])
                self.assertIn("🚀", parsed["build"]["build-dir"])
                other = gate.isolated_output_args(root / "other", [], {})
                self.assertNotEqual(original[1], other[1])
                self.assertNotEqual(original[3], other[3])
                self.assertTrue(Path(original[1]).is_relative_to(root / "target"))
                self.assertTrue(Path(json.loads(original[3].split("=", 1)[1])).is_relative_to(root / "build 🚀"))
                self.assertEqual(run.call_args_list[0].args[0],
                                 ["cargo", "metadata", "--no-deps", "--format-version", "1",
                                  "--config", "profile.test.debug=0"])

    def test_invalid_output_metadata_fails_closed(self):
        for target in (None, 5, "relative"):
            with self.subTest(target=target), mock.patch.object(
                gate, "run", return_value=json.dumps({"target_directory": target})
            ):
                with self.assertRaisesRegex(RuntimeError, "invalid target_directory"):
                    gate.isolated_output_args(Path.cwd(), [], {})


class EffectiveOutputResumeTests(unittest.TestCase):
    def setUp(self):
        # These synthetic suites isolate recording/output policy. The real
        # fixture boundary is exercised in test_rust_test_policy.py.
        fixture = mock.patch.object(gate, "transfer_fixture_identity", return_value=None)
        fixture.start()
        self.addCleanup(fixture.stop)

    def test_metadata_failure_cannot_accept_complete_record(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            harness = PlannedRunHarness(root, [([event("ok", "alpha::one$passes")], 0)])
            self.assertEqual(harness.execute(make_args(root)), 0)
            failure = subprocess.CalledProcessError(101, ["cargo", "metadata"])
            with mock.patch.object(gate, "tree_key", return_value=KEY), mock.patch.object(
                gate, "isolated_output_args", side_effect=failure
            ), contextlib.redirect_stderr(io.StringIO()) as stderr:
                self.assertEqual(gate.run_nextest(make_args(root, resume="1")), 101)
            self.assertIn("resolving Cargo outputs", stderr.getvalue())

    def test_resolved_output_changes_cannot_reuse_completed_record(self):
        if not shutil.which("cargo"):
            self.skipTest("real output resolution requires Cargo")
        for mode in ("cargo-home-template", "retargeted-output-symlink"):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                harness = PlannedRunHarness(root, [([event("ok", "alpha::one$passes")], 0)] * 2)
                source = root / "intentd"
                (source / "src").mkdir()
                (source / "Cargo.toml").write_text('[package]\nname="probe"\nversion="0.0.0"\nedition="2021"\n')
                (source / "src/lib.rs").write_text("")
                first, second = root / "first", root / "second"
                first.mkdir()
                second.mkdir()
                alias = root / "output"
                alias.symlink_to(first, target_is_directory=True)
                env = {k: v for k, v in os.environ.items()
                       if not k.startswith(("CARGO_", "RUST", "NEXTEST_")) and k != "COMPACT"}
                env.update(CARGO_HOME=str(first), RUSTUP_AUTO_INSTALL="0")
                if mode == "cargo-home-template":
                    env["CARGO_BUILD_BUILD_DIR"] = "{cargo-cache-home}/build"
                else:
                    env["CARGO_TARGET_DIR"] = str(alias)
                real_popen = subprocess.Popen
                def run(command, cwd, env=None):
                    if command[:2] == ["cargo", "metadata"]:
                        with mock.patch.object(subprocess, "Popen", real_popen):
                            return subprocess.check_output(command, cwd=cwd, env=env, text=True, timeout=30)
                    if command[:3] == ["cargo", "nextest", "list"]:
                        return harness.fake_run(command, cwd, env)
                    return "stable tool version"
                with mock.patch.dict(os.environ, env, clear=True), mock.patch.object(
                    gate, "worktree_tree", return_value="stable source"
                ), mock.patch.object(gate, "submodule_heads", return_value="stable pins"), mock.patch.object(
                    gate, "required_hash", return_value="stable file"
                ), mock.patch.object(gate, "build_settings", return_value={}), mock.patch.object(
                    gate, "run", side_effect=run
                ), mock.patch.object(gate.subprocess, "Popen", side_effect=harness.fake_popen), contextlib.redirect_stdout(harness.stdout):
                    # Metadata must remain real even while nextest execution is stubbed.
                    with mock.patch.object(gate, "isolated_output_args", wraps=gate.isolated_output_args):
                        self.assertEqual(gate.run_nextest(make_args(root, resume="1")), 0)
                        self.assertEqual(gate.run_nextest(make_args(root, resume="1")), 0)
                        self.assertEqual(len(harness.run_commands), 1)
                        if mode == "cargo-home-template":
                            os.environ["CARGO_HOME"] = str(second)
                        else:
                            alias.unlink()
                            alias.symlink_to(second, target_is_directory=True)
                        self.assertEqual(gate.run_nextest(make_args(root, resume="1")), 0)
                self.assertEqual(len(harness.run_commands), 2, "changed effective outputs reused a completed record")


class LargeResumeTransportTests(unittest.TestCase):
    setUp = AttemptReceiptTests.setUp

    def test_large_partial_resume_starts_real_child_with_bounded_arguments(self):
        real_popen = subprocess.Popen
        # A single old exclusion exceeds Linux MAX_ARG_STRLEN at 2500 names;
        # 30000 names with repeated filters also exceeds aggregate exec limits.
        for count, plans in product((2500, 30000), ([], [
                '-p alpha --test one -E all() -E default() -E test(unfinished)'])):
            with self.subTest(count=count, plans=plans), tempfile.TemporaryDirectory() as temp:
                root = Path(temp)
                names = [f'test_{n:05d}_preserves_expected_identity_after_interrupted_operation'
                         for n in range(count)]
                listing = json.loads(LISTING)
                listing['rust-suites']['alpha::one']['testcases'] = {
                    name: {'ignored': False, 'filter-match': {'status': 'matches'}}
                    for name in [*names, 'unfinished']}
                seed = PlannedRunHarness(root, [([event('ok', 'alpha::one$' + n) for n in names], 101)])
                seed.listing = json.dumps(listing)
                self.assertEqual(seed.execute(make_args(root, plan=plans)), 101)
                source = latest_attempt(AttemptReceiptTests.scope(root, plans))
                frozen = AttemptReceiptTests.snapshot(source)
                current = PlannedRunHarness(root, [])
                current.listing = json.dumps(listing)
                launches = []

                def spawn(command, **kwargs):
                    # Pass the entire real command through OS exec, not a mock.
                    # The child verifies the disk transport before emitting a pass.
                    code = (
                        f"import json, pathlib, sys\n"
                        f"sys.path.insert(0, {str(SCRIPT.resolve().parent)!r})\n"
                        f"from _vendor import tomli\n"
                    ) + r'''
command = sys.argv[1:]
config = pathlib.Path(command[command.index('--tool-config-file') + 1].split(':', 1)[1])
settings = tomli.loads(config.read_text())
profile = settings['profile'][command[command.index('--profile') + 1]]
assert 'default-filter' not in profile
assert settings['nextest-version'] == '0.9.133'
assert profile['overrides'][0]['test-group'] == '@tool:intent-gate:resumed'
assert len(profile['overrides'][0]['filter']) > 131072
assert 'test_00000_' in profile['overrides'][0]['filter']
print(json.dumps({'type':'test', 'event':'ok', 'name':'alpha::one$unfinished'}), flush=True)
'''
                    child = real_popen([sys.executable, '-S', '-B', '-c', code, *command], **kwargs)
                    self.addCleanup(child.stdout.close)
                    launches.append(command)
                    return child

                current.fake_popen = spawn
                self.assertEqual(current.execute(make_args(root, plan=plans, resume='1')), 0)
                self.assertEqual(len(launches), 1)
                self.assertLess(max(len(a.encode()) for a in launches[0]), 4096)
                self.assertLess(sum(len(a.encode()) + 1 for a in launches[0]), 8192)
                attempt = latest_attempt(AttemptReceiptTests.scope(root, plans))
                receipt = json.loads((attempt / 'run.json').read_text())
                proof = json.loads((attempt / 'coverage.json').read_text())
                self.assertTrue(proof['complete'], proof['errors'])
                self.assertEqual(receipt['results'][0]['native_exit_code'], 0)
                self.assertEqual(proof['categories']['executed-passed'], [['alpha::one', 'unfinished']])
                self.assertEqual(proof['categories']['resumed-passed'], [['alpha::one', n] for n in names])
                self.assertEqual(len(proof['resume_sources']), count)
                for index, ref in enumerate(proof['resume_sources'], 1):
                    self.assertEqual(ref['attempt'], str(source.relative_to(root / 'cache' / KEY)))
                    self.assertEqual(ref['event_line'], index)
                    self.assertEqual(ref['test'], names[index - 1])
                self.assertEqual(AttemptReceiptTests.snapshot(source), frozen)
                frozen_current = AttemptReceiptTests.snapshot(attempt)
                shortcut = PlannedRunHarness(root, [])
                self.assertEqual(shortcut.execute(make_args(root, plan=plans, resume='1')), 0)
                self.assertEqual(shortcut.run_commands, [])
                self.assertEqual(AttemptReceiptTests.snapshot(source), frozen)
                self.assertEqual(AttemptReceiptTests.snapshot(attempt), frozen_current)


class ResumeSelectionTests(unittest.TestCase):
    setUp = AttemptReceiptTests.setUp

    def test_intersection_preserves_each_union_term_and_argument_forms(self):
        passed = {('binary', 'passed')}
        remaining = 'not ((binary_id(/^binary$/) and (test(/^passed$/))))'
        for args in (['-E', 'default()'], ['--filterset', 'default()'],
                     ['--filterset=default()'], ['--filter-expr', 'default()'],
                     ['--filter-expr=default()'], ['-Edefault()'], ['-E=default()']):
            selection = ['-p', 'binary', '--ignore-default-filter', *args,
                         '-E', 'test(=pending)', '--', 'substring']
            original = selection.copy()
            self.assertEqual(gate.resume_selection(selection, passed), [
                '-p', 'binary', '--ignore-default-filter',
                '-E', f'(default()) and ({remaining})',
                '-E', f'(test(=pending)) and ({remaining})', '--', 'substring'])
            self.assertEqual(selection, original)
        self.assertEqual(gate.resume_selection(['--workspace', '--', '-Ename'], passed),
                         ['--workspace', '-E', remaining, '--', '-Ename'])
        self.assertEqual(gate.resume_selection(['--workspace'], passed),
                         ['--workspace', '-E', remaining])
        self.assertEqual(gate.resume_selection(['-E', 'default()'], set()), ['-E', 'default()'])
        with self.assertRaisesRegex(ValueError, 'missing filterset'):
            gate.resume_selection(['-E'], passed)

    def test_group_transport_tampering_cannot_grant_credit(self):
        for damage in ('identities', 'group', 'minimum-version', 'command', 'schema'):
            with self.subTest(damage=damage), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                args = make_args(root, resume='1')
                seed = PlannedRunHarness(root, [([event('ok', 'alpha::one$passes')], 101)])
                self.assertEqual(seed.execute(args), 101)
                source = PlannedRunHarness(root, [([event('ok', 'alpha::one$fails')], 0)])
                self.assertEqual(source.execute(args), 0)
                attempt = latest_attempt(AttemptReceiptTests.scope(root, args.plan))
                receipt = json.loads((attempt / 'run.json').read_text())
                result = receipt['results'][0]
                config = attempt / result['config']
                if damage == 'identities':
                    config.write_text(config.read_text().replace('test(/^passes$/)', 'test(/^fails$/)'))
                elif damage == 'group':
                    config.write_text(config.read_text().replace('@tool:intent-gate:resumed', '@tool:intent-gate:other'))
                elif damage == 'minimum-version':
                    config.write_text(config.read_text().replace('0.9.133', '0.9.99'))
                elif damage == 'command':
                    result['command'][result['command'].index('-E') + 1] = 'all()'
                else:
                    receipt['receipt_schema'] = 2
                (attempt / 'run.json').write_text(json.dumps(receipt))
                credits, rejected = gate.eligible_credits(root / 'cache' / KEY / 'passed.jsonl',
                                                          gate.Evidence(root / 'cache' / KEY, receipt))
                self.assertEqual(set(credits), {('alpha::one', 'passes')})
                self.assertTrue(rejected)

    def test_prior_schema_partial_receipts_remain_eligible_without_rewriting(self):
        for schema, plans in product((1, 2), ([], ['-p alpha'])):
            with self.subTest(schema=schema, plans=plans), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                # Model both prior receipt formats with their original saved
                # command/config pairs; do not weaken validation for either.
                seed = PlannedRunHarness(root, [([event('ok', 'alpha::one$passes')], 101)])
                self.assertEqual(seed.execute(make_args(root, plan=plans, resume='1')), 101)
                prior = latest_attempt(AttemptReceiptTests.scope(root, plans))
                source = PlannedRunHarness(root, [([event('ok', 'alpha::one$fails')], 0)])
                self.assertEqual(source.execute(make_args(root, plan=plans, resume='1')), 0)
                completed = latest_attempt(AttemptReceiptTests.scope(root, plans))
                for attempt in (prior, completed):
                    receipt = json.loads((attempt / 'run.json').read_text())
                    receipt['receipt_schema'] = schema
                    for result in receipt['results']:
                        config = attempt / result['config']
                        gate.write_tool_config(config, attempt.parent, attempt.name, result['junit'])
                        if receipt['resumed_tests']:
                            exclusion = gate.remaining_filter(set(map(tuple, receipt['resumed_tests'])))
                            command = result['command']
                            position = command.index('-E')
                            if schema == 1:
                                del command[position:position + 2]
                                config.write_text(config.read_text().replace('inherits = "default"',
                                    'inherits = "default"\ndefault-filter = ' + json.dumps(exclusion)))
                            else:
                                command[position + 1] = exclusion
                    (attempt / 'run.json').write_text(json.dumps(receipt))
                frozen = {p: AttemptReceiptTests.snapshot(p) for p in (prior, completed)}
                shortcut = PlannedRunHarness(root, [])
                self.assertEqual(shortcut.execute(make_args(root, plan=plans, resume='1')), 0)
                self.assertEqual(shortcut.run_commands, [])
                self.assertEqual(shortcut.list_commands, [])
                for p, snapshot in frozen.items():
                    self.assertEqual(AttemptReceiptTests.snapshot(p), snapshot)
                # Neither schema may silently accept the other's command/config.
                receipt = json.loads((completed / 'run.json').read_text())
                resumed = set(map(tuple, receipt['resumed_tests']))
                receipt['receipt_schema'] = 3
                with self.assertRaisesRegex(ValueError, 'config disagrees'):
                    gate.validate_result_config(completed, receipt, receipt['results'][0], resumed,
                                                gate.receipt_inventories(completed, receipt)[0])
                receipt['receipt_schema'] = schema
                receipt['results'][0]['command'].extend(['-E', gate.remaining_filter(resumed)])
                with self.assertRaisesRegex(ValueError, 'command disagrees'):
                    gate.validate_result_config(completed, receipt, receipt['results'][0], resumed,
                                                gate.receipt_inventories(completed, receipt)[0])


class ProjectDefaultFilterTests(unittest.TestCase):
    """Real nextest selects independently of the runner's saved evidence."""

    setUp = AttemptReceiptTests.setUp

    def check_resume(self, plans, expected=('b_pass',)):
        if not shutil.which('cargo') or subprocess.run(
                ['cargo', 'nextest', '--version'], capture_output=True).returncode:
            self.skipTest('project filter regression requires installed cargo-nextest')
        with tempfile.TemporaryDirectory(prefix='intent-default-filter-') as temporary:
            root = Path(temporary)
            crate = root / 'intentd'
            (crate / 'src').mkdir(parents=True)
            (crate / '.config').mkdir()
            (crate / 'Cargo.toml').write_text(
                '[package]\nname="default-probe"\nversion="0.0.0"\nedition="2021"\n')
            marker = root / 'filtered-ran'
            (crate / 'src/lib.rs').write_text(
                '#[test] fn a_pass() {}\n'
                '#[test] fn b_pass() { assert_eq!(std::env::var("NEXTEST_TEST_GROUP").unwrap(), "project-serial"); }\n'
                '#[test] fn c_filtered() { assert_eq!(std::env::var("NEXTEST_TEST_GROUP").unwrap(), "@global"); std::fs::write('
                'std::env::var("FILTER_SENTINEL").unwrap(), "ran").unwrap(); }\n')
            (crate / '.config/nextest.toml').write_text(
                '[profile.default]\ndefault-filter = "not test(=c_filtered)"\n'
                '[test-groups.project-serial]\nmax-threads = 1\n'
                '[[profile.default.overrides]]\nfilter = "default()"\n'
                'test-group = "project-serial"\n')
            env = {k: v for k, v in os.environ.items()
                   if not k.startswith(('CARGO_', 'RUST', 'NEXTEST_')) and k != 'COMPACT'}
            env.update(RUSTUP_AUTO_INSTALL='0', FILTER_SENTINEL=str(marker))
            frozen = {}

            def invoke(selection):
                output = io.StringIO()
                with contextlib.redirect_stdout(output):
                    status = gate.run_nextest(make_args(root, plan=selection, resume='1'))
                attempt = Path(next(line.split('record: ', 1)[1]
                    for line in output.getvalue().splitlines() if 'record: ' in line))
                receipt = json.loads((attempt / 'run.json').read_text())
                proof = json.loads((attempt / 'coverage.json').read_text())
                for prior, snapshot in frozen.items():
                    self.assertEqual(AttemptReceiptTests.snapshot(prior), snapshot)
                frozen[attempt] = AttemptReceiptTests.snapshot(attempt)
                self.assertEqual(status, 0, proof)
                self.assertTrue(proof['complete'], proof)
                return attempt, receipt, proof

            with mock.patch.dict(os.environ, env, clear=True), mock.patch.object(
                    gate, 'tree_key', return_value=KEY):
                seed, _, _ = invoke(['-p default-probe --lib -E test(=a_pass)'])
                attempt, receipt, proof = invoke(plans)
                identities = lambda names: [['default-probe', name] for name in names]
                self.assertEqual(proof['categories']['executed-passed'], identities(expected))
                self.assertEqual(proof['categories']['resumed-passed'], identities(['a_pass']))
                self.assertEqual(proof['inactive_filtered'], identities(
                    [] if 'c_filtered' in expected else ['c_filtered']))
                self.assertEqual(proof['categories']['unfinished'], [])
                self.assertEqual(proof['categories']['failed'], [])
                self.assertEqual(len(proof['resume_sources']), 1)
                source = proof['resume_sources'][0]
                self.assertEqual(source['attempt'], str(seed.relative_to(root / 'cache' / KEY)))
                raw_seed = json.loads((seed / 'events-1.jsonl').read_text().splitlines()[source['event_line'] - 1])
                self.assertEqual(raw_seed['name'], 'default-probe::default_probe$a_pass')
                self.assertEqual(raw_seed['event'], 'ok')
                result = receipt['results'][0]
                self.assertEqual(result['native_exit_code'], 0)
                raw = [json.loads(line) for line in (attempt / result['events']).read_text().splitlines()]
                self.assertEqual({r['name'].split('$')[1] for r in raw if r['type'] == 'test'}, set(expected))
                junit = gate.ET.parse(attempt / result['junit'])
                self.assertEqual({c.attrib['name'] for c in junit.iter('testcase')}, set(expected))
                self.assertEqual(marker.exists(), 'c_filtered' in expected)
                # Compare real discovery with the effective execution selection.
                command = result['command'].copy()
                command[2] = 'list'
                for option in ('--test-threads', '--message-format-version', '--no-tests'):
                    if option in command:
                        index = command.index(option)
                        del command[index:index + 2]
                command[command.index('--message-format') + 1] = 'json'
                members, _ = gate.inventory(gate.run(command, crate, gate.nextest_env()))
                self.assertEqual({name for (_, name), meta in members.items() if meta['active']}, set(expected))
                shortcut, shortcut_receipt, shortcut_proof = invoke(plans)
                self.assertNotEqual(shortcut, attempt)
                self.assertEqual(shortcut_receipt['kind'], 'completed-resume')
                self.assertEqual(shortcut_receipt['results'], [])
                self.assertEqual(shortcut_proof['categories']['executed-passed'], [])
                self.assertEqual(shortcut_proof['categories']['resumed-passed'], identities(['a_pass', *expected]))
                self.assertEqual((attempt.parent.parent / 'complete').read_text().strip(), attempt.name)
                self.assertEqual(marker.exists(), 'c_filtered' in expected)

    def test_full_partial_resume_preserves_project_default_filter(self):
        self.check_resume([])

    def test_planned_partial_resume_preserves_project_default_filter(self):
        self.check_resume(['-p default-probe --lib'])

    def test_user_filter_union_and_explicit_default_override(self):
        for filters, expected in (
            ('-E test(=a_pass) --filterset=test(=b_pass)', ('b_pass',)),
            ('--ignore-default-filter', ('b_pass', 'c_filtered')),
            ('--ignore-default-filter -E default()', ('b_pass',)),
            ('--filter-expr=default()', ('b_pass',)),
            ('--ignore-default-filter -E group(=project-serial)', ('b_pass',)),
            ('--ignore-default-filter -Etest(=a_pass) -E=test(=b_pass)', ('b_pass',)),
        ):
            with self.subTest(filters=filters):
                self.check_resume(['-p default-probe --lib ' + filters], expected)


class SharedTargetInventoryTests(unittest.TestCase):
    def test_other_worktree_build_cannot_replace_listed_gate_inventory(self):
        """A second Cargo writer runs while nextest waits to list its first binary."""
        if not shutil.which("cargo") or not shutil.which("rustc"):
            self.skipTest("real Cargo/nextest control requires installed Rust tools")
        available = subprocess.run(["cargo", "nextest", "--version"], capture_output=True)
        if available.returncode:
            self.skipTest("real Cargo/nextest control requires installed nextest")
        for mode in ("environment", "config", "separate-build", "relative"):
            with self.subTest(mode=mode):
                self.check_other_worktree(mode)

    def check_other_worktree(self, mode):
        with tempfile.TemporaryDirectory(prefix="intent-gate-inventory-") as temporary:
            root = Path(temporary)
            first, second, target = root / "first", root / "second", root / "target"
            build = root / "build" if mode == "separate-build" else target
            first.mkdir()
            env = {k: v for k, v in os.environ.items()
                   if not k.startswith(("CARGO_", "RUST", "NEXTEST_")) and k != "COMPACT"}
            env["RUSTUP_AUTO_INSTALL"] = "0"
            if mode in {"environment", "relative"}:
                env["CARGO_TARGET_DIR"] = "../target" if mode == "relative" else str(target)
            else:
                (first / ".cargo").mkdir()
                (first / ".cargo/config.toml").write_text(
                    f'[build]\ntarget-dir={json.dumps(str(target))}\n'
                    f'build-dir={json.dumps(str(build))}\n')
            def command(args, cwd=first):
                result = subprocess.run(args, cwd=cwd, env=env, text=True,
                                        capture_output=True, timeout=60)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                return result.stdout
            command(["git", "init", "-q"])
            (first / "src").mkdir()
            (first / "Cargo.toml").write_text(
                '[package]\nname="inventory-probe"\nversion="0.0.0"\nedition="2021"\n')
            (first / "src/lib.rs").write_text('#[test] fn first_only() {}\n')
            command(["git", "add", "."])
            command(["git", "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
                     "-c", "commit.gpgsign=false", "commit", "-qm", "fixture"])
            command(["git", "worktree", "add", "--detach", str(second), "HEAD"])
            (second / "src/lib.rs").write_text('#[test] fn second_only() {}\n')
            host = next(line.split(": ", 1)[1] for line in command(["rustc", "-vV"]).splitlines()
                        if line.startswith("host: "))
            runner = root / "runner.py"
            runner.write_text(
                "import json, os, subprocess, sys\n"
                "from pathlib import Path\n"
                "if '--list' in sys.argv and '--ignored' not in sys.argv:\n"
                f"    Path({str(second / 'src/lib.rs')!r}).write_text('#[test] fn second_only() {{}}\\n')\n"
                "    env = {k: v for k, v in os.environ.items() if not k.startswith(('CARGO', 'NEXTEST_', 'RUST'))}\n"
                f"    env.update(CARGO_TARGET_DIR={str(target)!r}, CARGO_BUILD_BUILD_DIR={str(build)!r}, RUSTUP_AUTO_INSTALL='0', NEXTEST_EXPERIMENTAL_LIBTEST_JSON='1')\n"
                f"    result = subprocess.run(['cargo', 'nextest', 'list', '--offline', '--lib', '--message-format', 'json'], cwd={str(second)!r}, env=env, check=True, text=True, stdout=subprocess.PIPE, timeout=30)\n"
                f"    execution = subprocess.run(['cargo', 'nextest', 'run', '--offline', '--lib', '--message-format', 'libtest-json-plus', '--message-format-version', '0.1'], cwd={str(second)!r}, env=env, check=True, text=True, stdout=subprocess.PIPE, timeout=30)\n"
                "    events = [json.loads(line) for line in execution.stdout.splitlines()]\n"
                f"    with open({str(root / 'interference')!r}, 'a') as log: log.write(json.dumps([sys.argv, json.loads(result.stdout), events]) + '\\n')\n"
                "os.execv(sys.argv[1], sys.argv[1:])\n")
            env['CARGO_TARGET_' + host.upper().replace('-', '_') + '_RUNNER'] = (
                gate.shlex.join([sys.executable, str(runner)]))
            args = make_args(root, intentd_dir=first, plan=["-p inventory-probe --lib"], build_jobs="1")
            with mock.patch.dict(os.environ, env, clear=True), mock.patch.object(
                gate, "tree_key", return_value=KEY
            ):
                status = gate.run_nextest(args)
            self.assertEqual(status, 0)
            self.assertTrue((root / 'interference').is_file(), "second writer never ran")
            interference = [json.loads(line) for line in (root / 'interference').read_text().splitlines()]
            for argv, listing, events in interference:
                other = listing['rust-suites']['inventory-probe']
                self.assertEqual(set(other['testcases']), {'second_only'})
                self.assertNotEqual(argv[1], other['binary-path'])
                passed = [e['name'] for e in events if e.get('type') == 'test' and e.get('event') == 'ok']
                self.assertEqual(passed, ['inventory-probe::inventory_probe$second_only'])
            outcomes = gate.load_outcomes(root / "cache" / KEY / "passed.jsonl")
            self.assertEqual({name for (_, name) in outcomes}, {"first_only"})
            record = root / "cache" / KEY / "changed" / gate.plan_key([["-p", "inventory-probe", "--lib"]])
            result = json.loads((latest_attempt(record) / "run.json").read_text())
            self.assertEqual(result["passed"], 1)
            self.assertEqual(result["cargo_output_args"][0], "--target-dir")
            self.assertTrue((record / "complete").is_file())
            outputs = json.loads((latest_attempt(record) / "cargo-outputs.json").read_text())
            self.assertEqual(outputs["source_root"], str(first.resolve()))
            self.assertEqual(outputs["args"], result["cargo_output_args"])


class CallerPolicyResumeTests(unittest.TestCase):
    def setUp(self):
        # These synthetic suites isolate recording/output policy. The real
        # fixture boundary is exercised in test_rust_test_policy.py.
        fixture = mock.patch.object(gate, "transfer_fixture_identity", return_value=None)
        fixture.start()
        self.addCleanup(fixture.stop)

    def test_direct_runner_policy_is_honest_and_incompatible_records_do_not_resume(self):
        # Keep all source/config/output inputs identical: only effective child
        # policy may separate these records. Direct runner use does not arm it.
        for plans in ([], ["-p alpha --test one"]):
            with self.subTest(plans=plans), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                harness = PlannedRunHarness(root, [])
                listing = json.loads(LISTING)
                listing['rust-suites']['alpha::one']['testcases'] = {'passes': {}}
                harness.listing = json.dumps(listing)
                seen_env = []
                inputs = []
                dumps = json.dumps

                def capture_inputs(value, **kwargs):
                    if isinstance(value, dict) and "root-tree" in value:
                        inputs.append(value.copy())
                    return dumps(value, **kwargs)

                def run(command, cwd, env=None):
                    if command in (["rustc", "-vV"], ["cargo", "-V"], ["cargo", "nextest", "--version"]):
                        return "version"
                    return harness.fake_run(command, cwd, env)

                def popen(command, **kwargs):
                    seen_env.append(kwargs["env"].get("INTENTD_ASSERT_BOUND_CALLER"))
                    harness.run_commands.append(command)
                    return FakeProcess([event("ok", "alpha::one$passes")], 0)

                fixture_identity = {"root": str(root / "fixture"), "manifest": "verified"}
                with mock.patch.dict(os.environ, {}, clear=True), mock.patch.object(
                    gate, "callback_fixture_identity", return_value=fixture_identity
                ), mock.patch.object(
                    gate, "worktree_tree", return_value="tree"
                ), mock.patch.object(gate, "submodule_heads", return_value=[]), mock.patch.object(
                    gate, "required_hash", return_value="hash"
                ), mock.patch.object(gate, "build_settings", return_value={}), mock.patch.object(
                    gate, "run", side_effect=run
                ), mock.patch.object(gate.subprocess, "Popen", side_effect=popen), mock.patch.object(
                    gate.json, "dumps", side_effect=capture_inputs
                ), contextlib.redirect_stdout(harness.stdout):
                    args = make_args(root, plan=plans, resume="1")
                    for value in (None, "", "0", "false", "1"):
                        if value is None:
                            os.environ.pop("INTENTD_ASSERT_BOUND_CALLER", None)
                        else:
                            os.environ["INTENTD_ASSERT_BOUND_CALLER"] = value
                        before = len(seen_env)
                        self.assertEqual(gate.run_nextest(args), 0)
                        self.assertEqual(seen_env[before:], [value], "different policy reused passing credit")
                        self.assertEqual(gate.run_nextest(args), 0)
                        self.assertEqual(len(seen_env), before + 1, "same policy failed to resume")
                    self.assertEqual(len(list(args.cache_dir.glob("*/passed.jsonl"))), 5)
                    for value in inputs:
                        self.assertIn("test-policy", value)
                        self.assertEqual(value["callback-fixture"], None if plans else fixture_identity)
                    self.assertEqual(inputs[-1]["test-policy"], {"INTENTD_ASSERT_BOUND_CALLER": "1"})

                    # Seed a genuine schema-2 input hash (no policy field), with
                    # complete evidence for both full and planned scopes.
                    legacy = inputs[-1].copy()
                    legacy.pop("test-policy")
                    legacy.pop("callback-fixture")
                    legacy.pop("test-stack")
                    legacy.pop("transfer-fixture")
                    legacy["schema"] = 2
                    key = gate.hashlib.sha256(dumps(legacy, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
                    shutil.rmtree(args.cache_dir)
                    record = args.cache_dir / key
                    record.mkdir(parents=True)
                    (record / "passed.jsonl").write_text(gate.record_line("alpha::one", "passes", "ok"))
                    (record / "complete").touch()
                    planned = record / "changed" / gate.plan_key(gate.split_plans(plans))
                    planned.mkdir(parents=True)
                    (planned / "complete").touch()
                    before = len(seen_env)
                    self.assertGreater(gate.SCHEMA_VERSION, 2)
                    self.assertEqual(gate.run_nextest(args), 0)
                    self.assertEqual(seen_env[before:], ["1"], "legacy evidence skipped armed verification")
                    self.assertEqual(gate.run_nextest(args), 0)
                    self.assertEqual(len(seen_env), before + 1)


class StackSettingResumeTests(unittest.TestCase):
    """Exercise real controlled children with stable source/build inputs."""

    @contextlib.contextmanager
    def harness(self, root):
        harness = PlannedRunHarness(root, [])
        listing = json.loads(LISTING)
        listing['rust-suites']['alpha::one']['testcases'] = {'passes': {}, 'fails': {}}
        harness.listing = json.dumps(listing)
        harness.children = root / "children.jsonl"
        harness.inputs = []
        harness.interrupt = False
        harness.transfer = {"root": str(root / "transfer"), "contract.json": "verified"}
        dumps = json.dumps
        real_popen = subprocess.Popen
        python_loader_env = {k: os.environ[k] for k in ("LD_LIBRARY_PATH", "DYLD_LIBRARY_PATH") if k in os.environ}

        def capture_inputs(value, **kwargs):
            if isinstance(value, dict) and "root-tree" in value:
                harness.inputs.append(value.copy())
            return dumps(value, **kwargs)

        def run(command, cwd, env=None):
            if command in (["rustc", "-vV"], ["cargo", "-V"], ["cargo", "nextest", "--version"]):
                return "version"
            return harness.fake_run(command, cwd, env)

        def popen(command, **kwargs):
            harness.run_commands.append(command)
            if gate.TRANSFER_FIXTURE_ENV in kwargs["env"]:
                self.assertEqual(kwargs["env"][gate.TRANSFER_FIXTURE_ENV], harness.transfer["root"])
            config = command[command.index("--tool-config-file") + 1].split(":", 1)[1]
            # The child observes the actual launch environment and honors the
            # generated resume filter. No Rust build or user cache is involved.
            code = (
                f"import json, os, pathlib, sys\n"
                f"sys.path.insert(0, {str(SCRIPT.resolve().parent)!r})\n"
                f"from _vendor import tomli\n"
            ) + r'''
config, receipt, interrupted = sys.argv[1:]
profile = next(iter(tomli.loads(pathlib.Path(config).read_text())["profile"].values()))
assert "default-filter" not in profile
expression = profile.get("overrides", [{"filter": ""}])[0]["filter"]
tests = [name for name in ("passes", "fails") if "test(/^" + name + "$/)" not in expression]
if interrupted == "1":
    tests = tests[:1]
with open(receipt, "a") as output:
    output.write(json.dumps({"present": "RUST_MIN_STACK" in os.environ,
                             "value": os.environ.get("RUST_MIN_STACK"),
                             "executed": tests}) + "\n")
for name in tests:
    print(json.dumps({"type": "test", "event": "ok", "name": "alpha::one$" + name}))
sys.exit(101 if interrupted == "1" else 0)
'''
            # Preserve only interpreter loading paths; the controlled Rust
            # environment and stack assertions remain unchanged.
            kwargs["env"] = {**kwargs["env"], **python_loader_env}
            process = real_popen(
                [sys.executable, "-S", "-B", "-c", code, config, str(harness.children),
                 "1" if harness.interrupt else "0"], **kwargs
            )
            self.addCleanup(process.stdout.close)
            return process

        with mock.patch.dict(os.environ, {}, clear=True), mock.patch.object(
            gate, "callback_fixture_identity",
            return_value={"root": str(root / "fixture"), "manifest": "verified"}
        ), mock.patch.object(
            gate, "transfer_fixture_identity", side_effect=lambda _: harness.transfer.copy()
        ), mock.patch.object(
            gate, "worktree_tree", return_value="tree"
        ), mock.patch.object(gate, "submodule_heads", return_value=[]), mock.patch.object(
            gate, "required_hash", return_value="hash"
        ), mock.patch.object(gate, "build_settings", return_value={}), mock.patch.object(
            gate, "run", side_effect=run
        ), mock.patch.object(gate.subprocess, "Popen", side_effect=popen), mock.patch.object(
            gate.json, "dumps", side_effect=capture_inputs
        ):
            yield harness

    def execute(self, harness, args, value):
        if value is None:
            os.environ.pop("RUST_MIN_STACK", None)
        else:
            os.environ["RUST_MIN_STACK"] = value
        before = self.receipts(harness)
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            status = gate.run_nextest(args)
        return status, self.receipts(harness)[len(before):], output.getvalue()

    @staticmethod
    def receipts(harness):
        if not harness.children.exists():
            return []
        return [json.loads(line) for line in harness.children.read_text().splitlines()]

    def assert_execution(self, result, value, tests=("passes", "fails"), resumed=0, status=0):
        actual_status, children, output = result
        self.assertEqual(actual_status, status)
        self.assertEqual(children, [{"present": value is not None, "value": value, "executed": list(tests)}], output)
        self.assertIn(f"summary: {len(tests)} passed, 0 failed, 0 skipped/ignored, {resumed} resumed", output)

    def assert_reused(self, result, count=2):
        status, children, output = result
        self.assertEqual(status, 0)
        self.assertEqual(children, [], output)
        self.assertIn(f"resumed: skipped {count} tests already passed", output)

    def test_changed_stack_executes_in_both_directions_and_same_stack_reuses(self):
        for plans, values in product(
            ([], ["-p alpha --test one"]),
            (("8388608", None, ""), (None, "8388608", ""), ("", None, "8388608")),
        ):
            with self.subTest(plans=plans, values=values), tempfile.TemporaryDirectory() as directory:
                with self.harness(Path(directory)) as harness:
                    args = make_args(harness.root, plan=plans, resume="1")
                    for value in values:
                        self.assert_execution(self.execute(harness, args, value), value)
                        self.assert_reused(self.execute(harness, args, value))
                    self.assertEqual(len(list(args.cache_dir.glob("*/passed.jsonl"))), 3)
                    for value in values:
                        self.assert_reused(self.execute(harness, args, value))

    def test_partial_evidence_only_resumes_for_the_same_child_stack(self):
        for plans, first, second in product(
            ([], ["-p alpha --test one"]), (None, "", "8388608"), (None, "", "8388608"),
        ):
            with self.subTest(plans=plans, first=first, second=second), tempfile.TemporaryDirectory() as directory:
                with self.harness(Path(directory)) as harness:
                    args = make_args(harness.root, plan=plans, resume="1")
                    harness.interrupt = True
                    self.assert_execution(self.execute(harness, args, first), first, ("passes",), status=101)
                    harness.interrupt = False
                    if first == second:
                        self.assert_execution(self.execute(harness, args, second), second, ("fails",), resumed=1)
                    else:
                        self.assert_execution(self.execute(harness, args, second), second)
                    self.assert_reused(self.execute(harness, args, second))

    def test_stack_identity_uses_child_environment_and_records_versioned_evidence(self):
        for plans, value in product(([], ["-p alpha --test one"]), (None, "", "8388608")):
            with self.subTest(plans=plans, value=value), tempfile.TemporaryDirectory() as directory:
                with self.harness(Path(directory)) as harness:
                    args = make_args(harness.root, plan=plans, resume="1")
                    # Deliberately disagree with the ambient environment. The
                    # identity must describe nextest_env(), which Popen receives.
                    child_env = {"PATH": os.defpath}
                    if value is not None:
                        child_env["RUST_MIN_STACK"] = value
                    with mock.patch.object(gate, "nextest_env", return_value=child_env):
                        self.assert_execution(self.execute(harness, args, "ambient"), value)
                        self.assert_reused(self.execute(harness, args, "other ambient"))
                    evidence = {"version": 1, "RUST_MIN_STACK": value}
                    self.assertEqual(harness.inputs[-1]["test-stack"], evidence)
                    record = next(args.cache_dir.glob("*/passed.jsonl")).parent
                    if plans:
                        record = record / "changed" / gate.plan_key(gate.split_plans(plans))
                    self.assertEqual(json.loads((latest_attempt(record) / "test-stack.json").read_text()), evidence)

    def test_transfer_and_stack_changes_independently_reject_resume_credit(self):
        for plans, partial in product(([], ["-p intent-services --lib"]), (False, True)):
            with self.subTest(plans=plans, partial=partial), tempfile.TemporaryDirectory() as directory:
                with self.harness(Path(directory)) as harness:
                    args = make_args(harness.root, plan=plans, resume="1")
                    for stack, fixture in product((None, "", "8388608"), ("one", "two")):
                        harness.transfer["contract.json"] = fixture
                        harness.interrupt = partial
                        self.assert_execution(
                            self.execute(harness, args, stack), stack,
                            ("passes",) if partial else ("passes", "fails"), status=101 if partial else 0,
                        )
                        self.assertEqual(harness.inputs[-1]["transfer-fixture"], harness.transfer)
                        harness.interrupt = False
                        if partial:
                            self.assert_execution(self.execute(harness, args, stack), stack, ("fails",), resumed=1)
                        self.assert_reused(self.execute(harness, args, stack))
                    self.assertEqual(len(list(args.cache_dir.glob("*/passed.jsonl"))), 6)

    def test_schema_three_passes_and_complete_markers_cannot_resume(self):
        # Schema 3 existed both before and after transfer fixture identity landed.
        for plans, transfer in product(([], ["-p alpha --test one"]), (False, True)):
            with self.subTest(plans=plans, transfer=transfer), tempfile.TemporaryDirectory() as directory:
                with self.harness(Path(directory)) as harness:
                    args = make_args(harness.root, plan=plans, resume="1")
                    self.assert_execution(self.execute(harness, args, None), None)
                    legacy = harness.inputs[-1].copy()
                    legacy.pop("test-stack", None)
                    if not transfer:
                        legacy.pop("transfer-fixture")
                    legacy["schema"] = 3
                    key = gate.hashlib.sha256(json.dumps(legacy, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
                    # A separate temporary store leaves the fresh and legacy
                    # evidence intact, including both complete marker types.
                    args.cache_dir = harness.root / "legacy-cache"
                    record = args.cache_dir / key
                    record.mkdir(parents=True)
                    passed = "".join(gate.record_line("alpha::one", name, "ok") for name in ("passes", "fails"))
                    (record / "passed.jsonl").write_text(passed)
                    (record / "complete").touch()
                    planned = record / "changed" / gate.plan_key(gate.split_plans(plans))
                    planned.mkdir(parents=True)
                    (planned / "complete").touch()
                    (planned / "run.json").write_text(json.dumps({"passed": 2, "skipped_resumed": 0}))
                    self.assert_execution(self.execute(harness, args, None), None)
                    self.assert_reused(self.execute(harness, args, None))
                    self.assertEqual((record / "passed.jsonl").read_text(), passed)
                    self.assertTrue((record / "complete").exists())
                    self.assertTrue((planned / "complete").exists())


class FilterSelectionTests(unittest.TestCase):
    """`make test-select E=EXPR` hands EXPR to the runner as --filterset."""

    # Regex anchors, spaces, parens and an apostrophe must all survive.
    EXPRESSION = "test(/it's a $/) | (package(intent-acp) & test(=exact name))"

    def parse(self, *argv):
        captured = []
        with mock.patch.object(sys, "argv", ["resumable_nextest.py", "--repo-root", ".",
                                             "--intentd-dir", "intentd", "--cache-dir", "cache",
                                             "--build-jobs", "1", "--test-threads", "1", *argv]), \
                mock.patch.object(gate, "run_nextest", side_effect=lambda a: captured.append(a) or 0):
            self.assertEqual(gate.main(), 0)
        return captured[0]

    def test_filterset_is_one_workspace_plan_restored_exactly(self):
        args = self.parse("--label", "test-select", "--filterset", self.EXPRESSION)
        self.assertEqual(gate.split_plans(args.plan), [["--workspace", "-E", self.EXPRESSION]])
        self.assertEqual(args.label, "test-select")

    def test_features_join_the_one_workspace_plan(self):
        for value, expected in (("intent-store/postgres", "intent-store/postgres"),
                                (" intent-store/postgres,  alpha/x ", "intent-store/postgres,alpha/x"),
                                ("a b", "a,b")):
            with self.subTest(value=value):
                args = self.parse("--label", "test-select", "--filterset", self.EXPRESSION, "--features", value)
                self.assertEqual(gate.split_plans(args.plan),
                                 [["--workspace", "--features", expected, "-E", self.EXPRESSION]])
        args = self.parse("--filterset", self.EXPRESSION)
        self.assertNotIn("--features", gate.split_plans(args.plan)[0])

    def test_extra_filterset_runs_second_without_e_and_with_the_same_features(self):
        # make test-select's source lints run after E as their own selection, so
        # an E that matches nothing still fails instead of passing on the lints,
        # and minus E, so lints E already selects do not run twice.
        lints = "binary_id(=intent-core::fixed_sleep_lint) | binary_id(=intentd::tmp_hygiene_lint)"
        extra = f"({lints}) - ({self.EXPRESSION})"
        args = self.parse("--filterset", self.EXPRESSION, "--extra-filterset", lints)
        self.assertEqual(gate.split_plans(args.plan), [["--workspace", "-E", self.EXPRESSION],
                                                       ["--workspace", "-E", extra]])
        self.assertTrue(args.require_runnable)
        self.assertEqual(args.optional_selections, {2})
        args = self.parse("--filterset", self.EXPRESSION, "--features", "a/b", "--extra-filterset", lints)
        self.assertEqual(gate.split_plans(args.plan), [["--workspace", "--features", "a/b", "-E", self.EXPRESSION],
                                                       ["--workspace", "--features", "a/b", "-E", extra]])
        self.assertFalse(hasattr(self.parse("--filterset", self.EXPRESSION), "optional_selections"))

    def run_with_extra(self, root, runs):
        plans = [gate.shlex.join(gate.filterset_selection("test(=e)")),
                 gate.shlex.join(gate.filterset_selection("(lints) - (test(=e))"))]
        harness = PlannedRunHarness(root, runs)
        args = make_args(root, plan=plans, label="test-select", require_runnable=True,
                         optional_selections={2})
        with contextlib.redirect_stderr(io.StringIO()) as stderr, self.fixtures(root):
            status = harness.execute(args)
        return status, harness, stderr.getvalue()

    def test_an_empty_e_fails_before_the_extra_selection_runs(self):
        with tempfile.TemporaryDirectory() as temporary:
            status, harness, stderr = self.run_with_extra(
                Path(temporary), [([], 4), ([event("ok", "intentd::tmp_hygiene_lint$scan")], 0)])
            self.assertEqual(status, 4)
            self.assertEqual(len(harness.run_commands), 1, "the lints ran after an empty E")
            self.assertIn("selection 1 matched no tests", stderr)

    def test_an_empty_extra_selection_passes_but_an_extra_failure_fails(self):
        with tempfile.TemporaryDirectory() as temporary:
            status, harness, _ = self.run_with_extra(
                Path(temporary), [([event("ok", "alpha::one$passes")], 0), ([], 0)])
            self.assertEqual(status, 0)
            self.assertNotIn("--no-tests", harness.run_commands[0], "E itself must run something")
            self.assertEqual(harness.run_commands[1][-2:], ["--no-tests", "pass"])
        with tempfile.TemporaryDirectory() as temporary:
            status, harness, _ = self.run_with_extra(
                Path(temporary), [([event("ok", "alpha::one$passes")], 0),
                                  ([event("failed", "intentd::tmp_hygiene_lint$scan")], 100)])
            self.assertEqual(status, 100)

    def test_extra_filterset_needs_a_plain_filterset_run_and_an_expression(self):
        for argv, message in ((["--extra-filterset", "all()"], "--extra-filterset needs --filterset"),
                              (["--plan", "-p a", "--extra-filterset", "all()"], "--extra-filterset needs --filterset"),
                              (["--filterset", "all()", "--extra-filterset", " "], "--extra-filterset needs"),
                              (["--filterset", "all()", "--stress-count", "2", "--extra-filterset", "all()"],
                               "--extra-filterset")):
            with self.subTest(argv=argv), contextlib.redirect_stderr(io.StringIO()) as stderr:
                with self.assertRaises(SystemExit) as refused:
                    self.parse(*argv)
                self.assertEqual(refused.exception.code, 2)
                self.assertIn(message, stderr.getvalue())

    def test_features_need_a_filterset_and_valid_names(self):
        for argv, message in ((["--features", "intent-store/postgres"], "--features needs --filterset"),
                              (["--filterset", "all()", "--features", "x'; touch pwned"], "Cargo features"),
                              (["--filterset", "all()", "--features", " , "], "Cargo features"),
                              (["--filterset", "all()", "--features=--all-features"], "Cargo features")):
            with self.subTest(argv=argv), contextlib.redirect_stderr(io.StringIO()) as stderr:
                with self.assertRaises(SystemExit) as refused:
                    self.parse(*argv)
                self.assertEqual(refused.exception.code, 2)
                self.assertIn(message, stderr.getvalue())

    def test_feature_builds_never_share_resume_credit_with_default_builds(self):
        # Review of intent#9654: TREE/passed.jsonl is shared by every selection
        # of a tree, so a FEATURES=intent-store/postgres pass credited a later
        # default RESUME=1 run (and the reverse). Feature builds key a tree of
        # their own.
        featured = [gate.shlex.join(gate.filterset_selection("all()", "intent-store/postgres"))]

        def keyed(*_args, features=None, **_kwargs):
            return hashlib.sha256(json.dumps(features).encode()).hexdigest()

        for first, second in ((featured, None), (None, featured)):
            with self.subTest(first=first), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                with mock.patch.object(gate, "tree_key", side_effect=keyed), self.fixtures(root):
                    passed = PlannedRunHarness(root, [([event("ok", "alpha::one$passes")], 0)])
                    self.assertEqual(self.execute_with_real_key(
                        passed, make_args(root, plan=first, label="test-select")), 0)
                    resumed = PlannedRunHarness(root, [([event("ok", "alpha::one$passes")], 0)])
                    self.assertEqual(self.execute_with_real_key(
                        resumed, make_args(root, plan=second, resume="1", label="test-select")), 0)
                self.assertEqual(len(resumed.run_commands), 1, "the pass was credited across feature sets")
                self.assertNotIn("resumed: skipped", resumed.stdout.getvalue())
                self.assertEqual(len(list((root / "cache").iterdir())), 2, "one tree per feature set")

    @staticmethod
    @contextlib.contextmanager
    def fixtures(root):
        environment = {k: v for k, v in os.environ.items() if k != "NODE_OPTIONS"}
        with mock.patch.dict(os.environ, environment, clear=True), \
                mock.patch.object(gate, "callback_fixture_identity",
                                  return_value={"root": str(root / "callback"), "manifest": "verified"}), \
                mock.patch.object(gate, "transfer_fixture_identity", return_value={"root": str(root / "transfer")}):
            yield

    @staticmethod
    def execute_with_real_key(harness, args):
        """PlannedRunHarness.execute without its fixed tree key."""
        harness.selection_index = 0
        with mock.patch.object(gate, "apply_storage_policy"), mock.patch.object(
                gate, "run", side_effect=harness.fake_run), mock.patch.object(
                gate.subprocess, "Popen", side_effect=harness.fake_popen), \
                contextlib.redirect_stdout(harness.stdout):
            return gate.run_nextest(args)

    def test_selection_features_normalize_every_cargo_spelling(self):
        self.assertEqual(gate.selection_features([["--workspace", "-E", "all()"]]), [])
        self.assertEqual(gate.selection_features([["--features", "b,a"], ["-F", "a"], ["--features=c d"],
                                                  ["-Fe"], ["--all-features", "--no-default-features"]]),
                         ["--all-features", "--no-default-features",
                          "feature:a", "feature:b", "feature:c", "feature:d", "feature:e"])

    def test_features_join_the_tree_key_only_when_present(self):
        with tempfile.TemporaryDirectory() as temporary, \
                mock.patch.object(gate, "worktree_tree", return_value="tree"), \
                mock.patch.object(gate, "submodule_heads", return_value=[]), \
                mock.patch.object(gate, "required_hash", return_value="hash"), \
                mock.patch.object(gate, "run", return_value="version"):
            root = Path(temporary)
            plain = gate.tree_inputs(root, root, child_env={})
            self.assertNotIn("cargo-features", plain, "default records keep their existing keys")
            self.assertEqual(gate.tree_inputs(root, root, child_env={}, features=[]), plain)
            featured = gate.tree_inputs(root, root, child_env={}, features=["feature:intent-store/postgres"])
            self.assertEqual(featured["cargo-features"], ["feature:intent-store/postgres"])

    def test_filter_selecting_only_ignored_tests_fails_test_select(self):
        # test-changed keeps the skipped-only warning (a changed crate may hold
        # only #[ignore] tests); a named test-select selection must run something.
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            harness = PlannedRunHarness(root, [([], 4)])
            harness.listing = json.dumps({"rust-suites": {"alpha::one": {
                "package-name": "alpha", "binary-name": "one", "binary-id": "alpha::one",
                "testcases": {"skipped": {"ignored": True,
                                         "filter-match": {"status": "mismatch", "reason": "ignored"}}}}}})
            plans = [gate.shlex.join(gate.filterset_selection("test(=skipped)"))]
            args = make_args(root, plan=plans, label="test-select", require_runnable=True)
            stderr = io.StringIO()
            with contextlib.redirect_stderr(stderr), self.fixtures(root):
                self.assertEqual(harness.execute(args), 4)
            self.assertNotIn("--no-tests", harness.run_commands[0])
            self.assertIn("matched only skipped/ignored tests (1), so nothing ran", stderr.getvalue())
            # Even when nextest is told to let an empty run pass.
            harness = PlannedRunHarness(root, [([], 0)])
            harness.listing = json.dumps({"rust-suites": {"alpha::one": {
                "package-name": "alpha", "binary-name": "one", "binary-id": "alpha::one",
                "testcases": {"skipped": {"ignored": True,
                                         "filter-match": {"status": "mismatch", "reason": "ignored"}}}}}})
            with contextlib.redirect_stderr(io.StringIO()), self.fixtures(root):
                self.assertEqual(harness.execute(args), 4)

    def test_filterset_requires_a_runnable_test_and_plans_do_not(self):
        self.assertTrue(self.parse("--filterset", "all()").require_runnable)
        with mock.patch.object(sys, "argv", ["resumable_nextest.py", "--repo-root", ".",
                                             "--intentd-dir", "intentd", "--cache-dir", "cache",
                                             "--build-jobs", "1", "--test-threads", "1", "--plan", "-p a"]), \
                mock.patch.object(gate, "run_nextest", return_value=0) as run:
            gate.main()
        self.assertFalse(run.call_args.args[0].require_runnable)

    def test_filterset_refuses_plan_and_blank_expression(self):
        for argv in (["--filterset", "all()", "--plan", "-p alpha"], ["--filterset", ""],
                     ["--filterset", "  "]):
            with self.subTest(argv=argv), contextlib.redirect_stderr(io.StringIO()) as stderr:
                with self.assertRaises(SystemExit) as refused:
                    self.parse(*argv)
                self.assertEqual(refused.exception.code, 2)
                self.assertIn("--filterset", stderr.getvalue())

    def test_filtered_run_prepares_both_fixtures_and_records_its_own_scope(self):
        plans = [gate.shlex.join(["--workspace", "-E", self.EXPRESSION])]
        self.assertTrue(gate.needs_callback_fixture(gate.split_plans(plans)))
        self.assertTrue(gate.needs_transfer_fixture(gate.split_plans(plans)))
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            test_name = "callback_registration::tests::exact_name"
            harness = PlannedRunHarness(root, [([event("ok", f"intent-acp::intent_acp${test_name}")], 0)])
            harness.listing = json.dumps({"rust-suites": {"intent-acp": {
                "package-name": "intent-acp", "binary-name": "intent_acp", "binary-id": "intent-acp",
                "testcases": {test_name: {"ignored": False, "filter-match": {"status": "matches"}}},
            }}})
            callback = {"root": str(root / "callback"), "manifest": "verified"}
            transfer = {"root": str(root / "transfer")}
            environment = {k: v for k, v in os.environ.items() if k != "NODE_OPTIONS"}
            with mock.patch.dict(os.environ, environment, clear=True), \
                    mock.patch.object(gate, "callback_fixture_identity", return_value=callback) as cb, \
                    mock.patch.object(gate, "transfer_fixture_identity", return_value=transfer):
                status = harness.execute(make_args(root, plan=plans, label="test-select", base=None))
            self.assertEqual(status, 0)
            cb.assert_called_once()
            self.assertEqual(len(harness.list_commands), 1, "pre-listing must not list twice")
            self.assertEqual(harness.run_commands[0][3:6], ["--workspace", "-E", self.EXPRESSION])
            self.assertEqual(harness.run_environments[0][gate.CALLBACK_FIXTURE_ENV], callback["root"])
            self.assertEqual(harness.run_environments[0][gate.TRANSFER_FIXTURE_ENV], transfer["root"])
            record_dir = root / "cache" / KEY / "changed" / gate.plan_key(gate.split_plans(plans))
            run_record = json.loads((latest_attempt(record_dir) / "run.json").read_text())
            self.assertEqual((run_record["label"], run_record["exit_code"]), ("test-select", 0))
            self.assertEqual(run_record["callback_fixture"], callback)
            # plans/results keep their display join (receipt validation compares
            # it); the exact argv, spaces inside the filterset included, is here.
            self.assertEqual(run_record["selections"], gate.split_plans(plans))
            self.assertEqual(harness.output_lines[-1],
                             f"[test-select] record: {latest_attempt(record_dir)}")

    def test_filterset_auto_enables_required_features_and_keys_the_record(self):
        expr = "test(gitlab_env_token_is_bound_to_the_configured_host_over_wss)"
        lints = "binary_id(=intentd::tmp_hygiene_lint)"
        extra = f"({lints}) - ({expr})"
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            intentd = root / "intentd"
            test_file = intentd / "crates/intentd/tests/e2e_wss_gitlab_auth.rs"
            test_file.parent.mkdir(parents=True)
            (intentd / "Cargo.toml").write_text("[workspace]\n")
            test_file.write_text(
                "#[tokio::test]\nasync fn gitlab_env_token_is_bound_to_the_configured_host_over_wss() {}\n"
            )
            metadata = {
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
            }
            plans = [gate.shlex.join(gate.filterset_selection(expr)),
                     gate.shlex.join(gate.filterset_selection(extra))]
            harness = PlannedRunHarness(root, [
                ([event("ok", "alpha::one$passes")], 0),
                ([], 0),
            ])
            args = make_args(root, plan=plans, label="test-select", require_runnable=True,
                             optional_selections={2}, filterset=expr, features=None)
            with mock.patch("required_features.load_metadata", return_value=metadata), self.fixtures(root):
                self.assertEqual(harness.execute(args), 0)
            self.assertIn("enabling FEATURES=intentd/repository-test-fixtures", harness.stdout.getvalue())
            for cmd in harness.list_commands:
                self.assertEqual(cmd[cmd.index("--features") + 1], "intentd/repository-test-fixtures")
            record_dir = root / "cache" / KEY / "changed"
            receipt = json.loads((next(record_dir.glob("*/attempts/*/run.json"))).read_text())
            self.assertEqual(receipt["cargo_features"], ["feature:intentd/repository-test-fixtures"])

    def test_empty_filterset_names_missing_required_features(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            intentd = root / "intentd"
            src_file = intentd / "crates/intentd-server/src/main.rs"
            src_file.parent.mkdir(parents=True)
            (intentd / "Cargo.toml").write_text("[workspace]\n")
            src_file.write_text("#[test]\nfn server_pg_only() {}\n")
            metadata = {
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
            }
            plans = [gate.shlex.join(gate.filterset_selection("package(intentd-server)"))]
            harness = PlannedRunHarness(root, [([], 4)])
            args = make_args(root, plan=plans, label="test-select", require_runnable=True,
                             filterset="package(intentd-server)", features=None)
            stderr = io.StringIO()
            with mock.patch("required_features.load_metadata", return_value=metadata), \
                    contextlib.redirect_stderr(stderr), self.fixtures(root):
                self.assertEqual(harness.execute(args), 4)
            self.assertIn("PG=1 FEATURES=intentd-server/postgres", stderr.getvalue())

    def test_non_callback_filterset_runs_without_callback_fixture_on_unsupported_host(self):
        plans = [gate.shlex.join(["--workspace", "-E", "test(claude_account_models::tests::)"])]
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            test_name = "claude_account_models::tests::mtime_check"
            harness = PlannedRunHarness(
                root, [([event("ok", f"intent-services::intent_services${test_name}")], 0)]
            )
            harness.listing = json.dumps({"rust-suites": {"intent-services": {
                "package-name": "intent-services", "binary-name": "intent_services",
                "binary-id": "intent-services",
                "testcases": {
                    test_name: {"ignored": False, "filter-match": {"status": "matches"}},
                    "agent_manager::repository_origin::callback_delivery::tests::uses_fixture": {
                        "ignored": False, "filter-match": {"status": "mismatch", "reason": "expression"},
                    },
                },
            }}})
            transfer = {"root": str(root / "transfer")}
            environment = {k: v for k, v in os.environ.items()
                           if k not in (gate.CALLBACK_FIXTURE_ENV, "NODE_OPTIONS")}
            environment["HOME"] = str(root / "home")
            with mock.patch.dict(os.environ, environment, clear=True), \
                    mock.patch.object(gate, "callback_fixture_identity",
                                      side_effect=AssertionError("must not require callback fixture")), \
                    mock.patch.object(gate, "transfer_fixture_identity", return_value=transfer):
                status = harness.execute(make_args(root, plan=plans, label="test-select", base=None))
            self.assertEqual(status, 0)
            self.assertEqual(len(harness.list_commands), 1)
            self.assertNotIn(gate.CALLBACK_FIXTURE_ENV, harness.run_environments[0])
            record_dir = root / "cache" / KEY / "changed" / gate.plan_key(gate.split_plans(plans))
            run_record = json.loads((latest_attempt(record_dir) / "run.json").read_text())
            self.assertIsNone(run_record["callback_fixture"])

    def test_callback_filterset_fails_fast_without_running_tests_on_unsupported_host(self):
        for binary, test_name in (
            ("intent-acp", "callback_registration::tests::registers_callback"),
            ("intent-services", "agent_manager::repository_origin::callback_delivery::tests::delivers"),
        ):
            with self.subTest(binary=binary, test_name=test_name), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                plans = [
                    gate.shlex.join(["--workspace", "-E", "test(non_callback)"]),
                    gate.shlex.join(["--workspace", "-E", f"test(={test_name})"]),
                ]
                listings = iter([
                    json.dumps({"rust-suites": {"alpha::one": {
                        "package-name": "alpha", "binary-name": "one", "binary-id": "alpha::one",
                        "testcases": {"non_callback": {"ignored": False, "filter-match": {"status": "matches"}}},
                    }}}),
                    json.dumps({"rust-suites": {binary: {
                        "package-name": binary, "binary-name": binary.replace("-", "_"),
                        "binary-id": binary,
                        "testcases": {test_name: {"ignored": False, "filter-match": {"status": "matches"}}},
                    }}}),
                ])

                def fake_run(command, cwd, env=None):
                    if command[:2] == ["cargo", "metadata"]:
                        return json.dumps({"target_directory": str(root / "target")})
                    assert command[:3] == ["cargo", "nextest", "list"], command
                    return next(listings)

                (root / "intentd").mkdir()
                environment = {k: v for k, v in os.environ.items()
                               if k not in (gate.CALLBACK_FIXTURE_ENV, "NODE_OPTIONS")}
                environment["HOME"] = str(root / "home")
                with mock.patch.dict(os.environ, environment, clear=True), \
                        mock.patch.object(gate, "apply_storage_policy"), \
                        mock.patch.object(gate, "acquire_gate_lock", return_value=42), \
                        mock.patch.object(gate, "release_gate_lock") as release, \
                        mock.patch.object(gate, "transfer_fixture_identity", return_value={"root": str(root)}), \
                        mock.patch.object(gate, "tree_key", return_value=KEY) as key, \
                        mock.patch.object(gate, "run", side_effect=fake_run), \
                        mock.patch.object(gate.subprocess, "Popen") as popen, \
                        contextlib.redirect_stdout(io.StringIO()), \
                        contextlib.redirect_stderr(io.StringIO()):
                    with self.assertRaisesRegex(RuntimeError, "INTENT_ACP_CALLBACK_ADAPTER_FIXTURE"):
                        gate.run_nextest(make_args(root, plan=plans, label="test-select", resume="1"))
                popen.assert_not_called()
                key.assert_not_called()
                release.assert_called_once_with(42)

    def test_unset_fixture_help_lists_test_select_among_preparing_targets(self):
        with tempfile.TemporaryDirectory() as temporary:
            help_text = gate.callback_setup_help(Path(temporary))
        self.assertIn("make test, test-changed, test-select, gate, coverage-all and", help_text)


class TransferFixtureSelectionTests(unittest.TestCase):
    def test_affected_and_unknown_selectors_require_preflight(self):
        for plans in ([], [["--workspace"]], [["-p", "intent-services"]],
                      [["--package=intent-services", "--lib"]],
                      [["-p", "intent-services", "--tests"]],
                      [["-p", "intent-services", "--lib", "--bins", "--tests"]],
                      [["-p", "intent-*"]], [["--lib"]], [["-E", "all()"]],
                      [["-p", "alpha", "--test"]], [["-p", "alpha"], ["-p", "intent-services"]]):
            with self.subTest(plans=plans):
                self.assertTrue(gate.needs_transfer_fixture(plans))

    def test_unrelated_targets_do_not_require_preflight(self):
        for plan in (["-p", "alpha", "--lib", "--bins", "--tests"],
                     ["-p", "intent-acp", "--lib"],
                     ["-p", "intent-services", "--test", "one"],
                     ["--package=intent-services", "--bins"],
                     ["--package", "intent-services", "--bin", "one"],
                     ["-p", "intentd-server", "--test", "two_tenants",
                      "--features", "intentd-server/postgres"],
                     ["-p", "intent-services", "--test", "one", "--features=intent-store/postgres"],
                     ["-p", "alpha", "-F", "alpha/x", "--lib"]):
            with self.subTest(plan=plan):
                self.assertFalse(gate.needs_transfer_fixture([plan]))
        self.assertTrue(gate.needs_transfer_fixture([["-p", "intent-services", "--features", "x"]]))

    def test_fixture_identity_separates_resume_credit(self):
        with tempfile.TemporaryDirectory() as directory, mock.patch.object(
            gate, "worktree_tree", return_value="tree"
        ), mock.patch.object(gate, "submodule_heads", return_value=[]), mock.patch.object(
            gate, "required_hash", return_value="hash"
        ), mock.patch.object(gate, "run", return_value="version"), mock.patch.object(
            gate, "build_settings", return_value={}
        ):
            root = Path(directory)
            identities = (None, {"root": "/canonical", "contract.json": "one"},
                          {"root": "/canonical", "contract.json": "two"},
                          {"root": "/alias", "contract.json": "two"})
            callbacks = (None, {"manifest": "callback-one"}, {"manifest": "callback-two"})
            keys = [gate.tree_key(root, root, fixture_identity=callback, transfer_identity=value)
                    for callback, value in product(callbacks, identities)]
            self.assertEqual(len(set(keys)), len(keys))
            self.assertEqual(keys[-1], gate.tree_key(
                root, root, fixture_identity=callbacks[-1], transfer_identity=identities[-1]))

    def test_hermetic_runs_keep_separate_resume_credit(self):
        """`make test HERMETIC=1` (no provider CLIs) never shares passes with
        an ordinary run, and ordinary keys are unchanged by the feature."""
        with tempfile.TemporaryDirectory() as directory, mock.patch.object(
            gate, "worktree_tree", return_value="tree"
        ), mock.patch.object(gate, "submodule_heads", return_value=[]), mock.patch.object(
            gate, "required_hash", return_value="hash"
        ), mock.patch.object(gate, "run", return_value="version"), mock.patch.object(
            gate, "build_settings", return_value={}
        ):
            root = Path(directory)
            modes = {
                "ordinary": {},
                "off": {"INTENT_GATE_HERMETIC": "0", "HIDE_NODE": "1"},
                "hermetic": {"INTENT_GATE_HERMETIC": "1"},
                "hide-node": {"INTENT_GATE_HERMETIC": "1", "HIDE_NODE": "1"},
                "unchecked": {"INTENT_GATE_HERMETIC": "1", "SKIP_SELF_CHECK": "1"},
            }
            keys, inputs = {}, {}
            for mode, env in modes.items():
                with mock.patch.dict(os.environ, env, clear=True):
                    keys[mode] = gate.tree_key(root, root)
                    inputs[mode] = gate.tree_inputs(root, root)
            self.assertEqual(keys["ordinary"], keys["off"])
            self.assertNotIn("hermetic", inputs["ordinary"])
            self.assertEqual(len({keys[m] for m in modes if m != "off"}), 4)
            self.assertEqual(inputs["hermetic"]["hermetic"],
                             {"HIDE_NODE": False, "SKIP_SELF_CHECK": False})
            self.assertEqual(inputs["hide-node"]["hermetic"],
                             {"HIDE_NODE": True, "SKIP_SELF_CHECK": False})
            self.assertEqual(inputs["unchecked"]["hermetic"],
                             {"HIDE_NODE": False, "SKIP_SELF_CHECK": True})


class CoverageReconciliationTests(unittest.TestCase):
    setUp = AttemptReceiptTests.setUp
    scope = staticmethod(AttemptReceiptTests.scope)
    snapshot = staticmethod(AttemptReceiptTests.snapshot)
    def harness(self, root, runs, tests=None):
        harness = PlannedRunHarness(root, runs)
        listing = json.loads(LISTING)
        listing['rust-suites']['alpha::one']['testcases'] = tests or {
            'passes': {'ignored': False, 'filter-match': {'status': 'matches'}},
            'fails': {'ignored': False, 'filter-match': {'status': 'matches'}},
        }
        original = harness.fake_run
        harness.fake_run = lambda command, cwd, env=None: (
            json.dumps(listing) if command[:3] == ['cargo', 'nextest', 'list']
            else original(command, cwd, env))
        return harness

    def report(self, root, plans):
        return json.loads((latest_attempt(self.scope(root, plans)) / 'coverage.json').read_text())

    def test_incomplete_success_never_completes(self):
        for plans in ([], ['-p alpha']):
            with self.subTest(plans=plans), tempfile.TemporaryDirectory() as temp:
                root = Path(temp)
                harness = self.harness(root, [([event('ok', 'alpha::one$passes')], 0)])
                self.assertEqual(harness.execute(make_args(root, plan=plans)), 2)
                report = self.report(root, plans)
                self.assertFalse(report['complete'])
                self.assertEqual(report['categories']['unfinished'], [['alpha::one', 'fails']])
                self.assertFalse((self.scope(root, plans) / 'complete').exists())

    def test_interrupted_passes_have_exact_sources_and_no_double_credit(self):
        for plans in ([], ['-p alpha', '-p beta']):
            with self.subTest(plans=plans), tempfile.TemporaryDirectory() as temp:
                root = Path(temp)
                first = self.harness(root, [([event('ok', 'alpha::one$passes')], 101)])
                self.assertEqual(first.execute(make_args(root, plan=plans)), 101)
                source = latest_attempt(self.scope(root, plans))
                frozen = self.snapshot(source)
                runs = [([event('ok', 'alpha::one$fails')], 0)] * (len(plans) or 1)
                second = self.harness(root, runs)
                self.assertEqual(second.execute(make_args(root, plan=plans, resume='1')), 0)
                report = self.report(root, plans)
                self.assertTrue(report['complete'])
                self.assertEqual(report['categories']['executed-passed'], [['alpha::one', 'fails']])
                self.assertEqual(report['categories']['resumed-passed'], [['alpha::one', 'passes']])
                self.assertEqual(len(report['active']), 2)
                self.assertEqual(len(report['resume_sources']), 1)
                self.assertEqual(self.snapshot(source), frozen)

    def test_damaged_source_cannot_be_resumed_or_shortcut(self):
        for damage in ('events', 'fingerprint', 'membership', 'junit', 'marker', 'journal'):
            with self.subTest(damage=damage), tempfile.TemporaryDirectory() as temp:
                root = Path(temp)
                plans = ['-p alpha']
                lines = [event('ok', 'alpha::one$passes'), event('ok', 'alpha::one$fails')]
                self.assertEqual(self.harness(root, [(lines, 0)]).execute(make_args(root, plan=plans)), 0)
                scope = self.scope(root, plans)
                source = latest_attempt(scope)
                if damage == 'events':
                    (source / 'events-1.jsonl').unlink()
                elif damage == 'junit':
                    (source / 'junit-1.xml').write_text('<testsuites><testsuite name="alpha::one"><testcase name="passes"><failure/></testcase></testsuite></testsuites>')
                elif damage == 'marker':
                    (scope / 'complete').write_text('unchecked legacy marker')
                elif damage == 'journal':
                    (root / 'cache' / KEY / 'passed.jsonl').write_text('')
                else:
                    receipt = json.loads((source / 'run.json').read_text())
                    receipt['test_stack' if damage == 'fingerprint' else 'selection_membership'] = {}
                    (source / 'run.json').write_text(json.dumps(receipt))
                harness = self.harness(root, [([] if damage == "marker" else lines, 0)])
                self.assertEqual(harness.execute(make_args(root, plan=plans, resume='1')), 0)
                self.assertEqual(len(harness.run_commands), 1)

    def test_filtered_and_ignored_membership_are_disjoint(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            tests = {'passes': {}, 'skipped': {'ignored': True},
                     'filtered': {'filter-match': {'status': 'mismatch', 'reason': 'expression'}}}
            harness = self.harness(root, [([event('ok', 'alpha::one$passes'), suite_event(passed=1, failed=0, ignored=1)], 0)], tests)
            self.assertEqual(harness.execute(make_args(root)), 0)
            report = self.report(root, ['-p alpha --test one'])
            self.assertEqual(report['inactive_filtered'], [['alpha::one', 'filtered']])
            self.assertEqual(report['categories']['ignored'], [['alpha::one', 'skipped']])
            self.assertEqual(sum(map(len, report['categories'].values())), len(report['active']))

    def test_duplicate_terminals_and_inactive_execution_fail_closed(self):
        for lines, tests in (
            ([event('ok', 'alpha::one$passes')] * 2, {'passes': {}}),
            ([event('ok', 'alpha::one$passes')], {'passes': {'filter-match': {'status': 'mismatch'}}}),
            ([event('ok', 'alpha::one$passes'), suite_event(ignored=2)], {'passes': {}, 'skipped': {'ignored': True}}),
        ):
            with self.subTest(lines=lines), tempfile.TemporaryDirectory() as temp:
                root = Path(temp)
                self.assertEqual(self.harness(root, [(lines, 0)], tests).execute(make_args(root)), 2)
                report = self.report(root, ['-p alpha --test one'])
                self.assertFalse(report['complete'])
                self.assertTrue(report['errors'])

    def test_retries_retain_native_events_but_count_one_identity(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            lines = [event('failed', 'alpha::one$passes#1'), event('ok', 'alpha::one$passes#2')]
            harness = self.harness(root, [(lines, 0)], {'passes': {}})
            self.assertEqual(harness.execute(make_args(root)), 0)
            report = self.report(root, ['-p alpha --test one'])
            self.assertEqual(report['categories']['executed-passed'], [['alpha::one', 'passes']])
            self.assertEqual([r['outcome'] for r in report['selections'][0]['outcomes'][0]['events']], ['failed', 'ok'])
            resumed = self.harness(root, [], {'passes': {}})
            self.assertEqual(resumed.execute(make_args(root, resume='1')), 0)
            self.assertEqual(resumed.run_commands, [])

    def test_overlap_cannot_hide_an_unfinished_selection(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            plans = ['-p alpha', '-p beta']
            harness = self.harness(root, [([event('ok', 'alpha::one$passes')], 0), ([], 0)], {'passes': {}})
            self.assertEqual(harness.execute(make_args(root, plan=plans)), 2)
            report = self.report(root, plans)
            self.assertEqual(report['categories']['unfinished'], [['alpha::one', 'passes']])
            self.assertEqual(report['categories']['executed-passed'], [])

    def test_junit_final_outcomes_and_membership_are_checked(self):
        for cases, status in (
            ('<testcase name="passes"/>', 0),
            ('<testcase name="passes"><flakyFailure/></testcase>', 0),
            ('<testcase name="passes"><failure/></testcase>', 2),
            ('<testcase name="passes"/><testcase name="passes"/>', 2),
            ('<testcase name="unknown"/>', 2),
            ('', 2),
        ):
            with self.subTest(cases=cases), tempfile.TemporaryDirectory() as temp:
                root = Path(temp)
                harness = self.harness(root, [([event('ok', 'alpha::one$passes')], 0)], {'passes': {}})
                original = harness.fake_popen
                def popen(command, **kwargs):
                    config = Path(command[command.index('--tool-config-file') + 1].split(':', 1)[1])
                    (config.parent / 'junit-1.xml').write_text('<testsuites><testsuite name="alpha::one">' + cases + '</testsuite></testsuites>')
                    return original(command, **kwargs)
                harness.fake_popen = popen
                self.assertEqual(harness.execute(make_args(root)), status)
                self.assertEqual(self.report(root, ['-p alpha --test one'])['complete'], status == 0)

    def test_duplicate_listing_membership_is_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            harness = PlannedRunHarness(root, [])
            listing = json.loads(LISTING)
            listing['rust-suites']['duplicate'] = listing['rust-suites']['alpha::one']
            harness.listing = json.dumps(listing)
            with self.assertRaises((ValueError, RuntimeError)):
                harness.execute(make_args(root))
            self.assertEqual(harness.run_commands, [])
            self.assertFalse((self.scope(root, ['-p alpha --test one']) / 'complete').exists())

    def test_reference_fields_and_raw_duplicate_json_cannot_grant_credit(self):
        for damage in ('selection', 'line', 'path', 'id', 'duplicate-key', 'duplicate-result', 'duplicate-membership', 'command', 'config', 'stack-file', 'duplicate-journal', 'native-status'):
            with self.subTest(damage=damage), tempfile.TemporaryDirectory() as temp:
                root = Path(temp)
                tests = {'passes': {}}
                lines = [event('ok', 'alpha::one$passes')]
                self.assertEqual(self.harness(root, [(lines, 0)], tests).execute(make_args(root)), 0)
                scope = self.scope(root, ['-p alpha --test one'])
                source = latest_attempt(scope)
                journal = root / 'cache' / KEY / 'passed.jsonl'
                row = json.loads(journal.read_text())
                receipt = json.loads((source / 'run.json').read_text())
                if damage == 'selection':
                    row['selection_index'] = 2
                elif damage == 'line':
                    row['event_line'] = 10
                elif damage == 'path':
                    row['attempt'] = '../' + row['attempt']
                elif damage == 'id':
                    receipt['attempt_id'] = 'b' * 32
                elif damage == 'duplicate-key':
                    (source / 'events-1.jsonl').write_text('{"type":"test","event":"failed","event":"ok","name":"alpha::one$passes"}\n')
                elif damage == 'command':
                    receipt['results'][0]['command'].append('--ignored')
                elif damage == 'config':
                    (source / 'nextest-1.toml').write_text('')
                elif damage == 'stack-file':
                    (source / 'test-stack.json').unlink()
                elif damage == 'native-status':
                    receipt['results'][0]['native_exit_code'] = False
                elif damage == 'duplicate-journal':
                    pass
                elif damage == 'duplicate-result':
                    receipt['results'] *= 2
                else:
                    receipt['selection_membership'][0] *= 2
                journal.write_text((json.dumps(row) + '\n') * (2 if damage == 'duplicate-journal' else 1))
                (source / 'run.json').write_text(json.dumps(receipt))
                harness = self.harness(root, [(lines, 0)], tests)
                self.assertEqual(harness.execute(make_args(root, resume='1')), 0)
                self.assertEqual(len(harness.run_commands), 1)
                self.assertEqual(self.report(root, ['-p alpha --test one'])['categories']['resumed-passed'], [])


    def test_failure_arriving_during_execution_invalidates_initial_resume_credit(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = self.harness(root, [([event('ok', 'alpha::one$passes')], 101)])
            self.assertEqual(source.execute(make_args(root)), 101)
            def lines():
                with (root / 'cache' / KEY / 'passed.jsonl').open('a') as journal:
                    journal.write(gate.record_line('alpha::one', 'passes', 'failed'))
                yield event('ok', 'alpha::one$fails')
            second = self.harness(root, [(lines(), 0)])
            self.assertEqual(second.execute(make_args(root, resume='1')), 2)
            self.assertFalse(self.report(root, ['-p alpha --test one'])['complete'])
            self.assertFalse((self.scope(root, ['-p alpha --test one']) / 'complete').exists())


    def test_loss_before_second_event_file_keeps_first_selection_pass(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            plans = ['-p alpha', '-p beta']
            def interrupted():
                raise KeyboardInterrupt
                yield
            source = self.harness(root, [([event('ok', 'alpha::one$passes')], 0), (interrupted(), 0)])
            with contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(source.execute(make_args(root, plan=plans)), 130)
            directory = latest_attempt(self.scope(root, plans))
            receipt = json.loads((directory / 'run.json').read_text())
            receipt.update(finished_at=None, exit_code=None)
            receipt['results'][1].update(finished_at=None, exit_code=None, native_exit_code=None)
            (directory / 'run.json').write_text(json.dumps(receipt))
            (directory / 'events-2.jsonl').unlink()
            frozen = self.snapshot(directory)
            second = self.harness(root, [([event('ok', 'alpha::one$fails')], 0)] * 2)
            self.assertEqual(second.execute(make_args(root, plan=plans, resume='1')), 0)
            self.assertEqual(self.report(root, plans)['categories']['resumed-passed'], [['alpha::one', 'passes']])
            self.assertEqual(self.snapshot(directory), frozen)


    def test_suite_summary_cannot_claim_unobserved_or_unlisted_passes(self):
        for summary in (suite_event(passed=2, failed=0, ignored=0),
                        suite_event(crate='unknown', passed=1, failed=0, ignored=0),
                        suite_event(passed=1), event('unknown', 'alpha::one$passes')):
            with self.subTest(summary=summary), tempfile.TemporaryDirectory() as temp:
                root = Path(temp)
                harness = self.harness(root, [([event('ok', 'alpha::one$passes'), summary], 0)], {'passes': {}})
                self.assertEqual(harness.execute(make_args(root)), 2)
                self.assertFalse(self.report(root, ['-p alpha --test one'])['complete'])


# Captured cargo-nextest 0.9.143 fixtures: real list projection, verbatim stdout
# and JUnit. Replaying these requires only Python, not Cargo or a Rust toolchain.
CAPTURED_NEXTEST = {
    'full': {
        'listing': '''{
  "rust-suites": {
    "coverage-probe": {
      "package-name": "coverage-probe",
      "binary-id": "coverage-probe",
      "binary-name": "coverage_probe",
      "testcases": {
        "filtered": {
          "kind": "test",
          "ignored": false,
          "filter-match": {
            "status": "matches"
          }
        },
        "flaky": {
          "kind": "test",
          "ignored": false,
          "filter-match": {
            "status": "matches"
          }
        },
        "ignored": {
          "kind": "test",
          "ignored": true,
          "filter-match": {
            "status": "mismatch",
            "reason": "ignored"
          }
        },
        "passes": {
          "kind": "test",
          "ignored": false,
          "filter-match": {
            "status": "matches"
          }
        }
      }
    }
  }
}''',
        'events': '''{"type":"suite","event":"started","test_count":4,"nextest":{"crate":"coverage-probe","test_binary":"coverage_probe","kind":"lib"}}
{"type":"test","event":"started","name":"coverage-probe::coverage_probe$filtered"}
{"type":"test","event":"ok","name":"coverage-probe::coverage_probe$filtered","exec_time":0.013692121}
{"type":"test","event":"started","name":"coverage-probe::coverage_probe$ignored"}
{"type":"test","event":"started","name":"coverage-probe::coverage_probe$flaky"}
{"type":"test","event":"ignored","name":"coverage-probe::coverage_probe$ignored"}
{"type":"test","event":"ok","name":"coverage-probe::coverage_probe$flaky#2","exec_time":0.014177485}
{"type":"suite","event":"ok","passed":2,"failed":0,"ignored":1,"measured":0,"filtered_out":0,"exec_time":0.027869606,"nextest":{"crate":"coverage-probe","test_binary":"coverage_probe","kind":"lib"}}
{"type":"suite","event":"started","test_count":4,"nextest":{"crate":"coverage-probe","test_binary":"coverage_probe","kind":"lib"}}
{"type":"test","event":"started","name":"coverage-probe::coverage_probe$passes"}
{"type":"test","event":"ok","name":"coverage-probe::coverage_probe$passes","exec_time":0.009071929}
{"type":"suite","event":"ok","passed":1,"failed":0,"ignored":1,"measured":0,"filtered_out":2,"exec_time":0.009071929,"nextest":{"crate":"coverage-probe","test_binary":"coverage_probe","kind":"lib"}}
''',
        'junit': '''<?xml version="1.0" encoding="UTF-8"?>
<testsuites name="nextest-run" tests="3" skipped="0" failures="0" errors="0" uuid="d1c627f7-9b6b-478d-84e1-64d16b368ca3" timestamp="2026-10-05T15:26:34.457+00:00" time="0.108">
    <testsuite name="coverage-probe" tests="3" skipped="0" errors="0" failures="0">
        <testcase name="filtered" classname="coverage-probe" timestamp="2026-10-05T15:26:34.457+00:00" time="0.014"/>
        <testcase name="flaky" classname="coverage-probe" timestamp="2026-10-05T15:26:34.490+00:00" time="0.014">
            <flakyFailure timestamp="2026-10-05T15:26:34.471+00:00" time="0.017" message="thread &apos;flaky&apos; (2788581) panicked at src/lib.rs:5:5" type="test failure with exit code 101">thread &apos;flaky&apos; (2788581) panicked at src/lib.rs:5:5:
assertion failed: std::env::var(&quot;NEXTEST_ATTEMPT&quot;).unwrap().parse::&lt;usize&gt;().unwrap() &gt; 1
note: run with `RUST_BACKTRACE=1` environment variable to display a backtrace
test flaky ... FAILED

failures:

failures:
    flaky

test result: FAILED. 0 passed; 1 failed; 0 ignored; 0 measured; 3 filtered out; finished in 0.00s
                <system-out>
running 1 test

thread &apos;flaky&apos; (2788581) panicked at src/lib.rs:5:5:
assertion failed: std::env::var(&quot;NEXTEST_ATTEMPT&quot;).unwrap().parse::&lt;usize&gt;().unwrap() &gt; 1
note: run with `RUST_BACKTRACE=1` environment variable to display a backtrace
test flaky ... FAILED

failures:

failures:
    flaky

test result: FAILED. 0 passed; 1 failed; 0 ignored; 0 measured; 3 filtered out; finished in 0.00s

</system-out>
                <system-err>(stdout and stderr are combined)</system-err>
            </flakyFailure>
        </testcase>
        <testcase name="passes" classname="coverage-probe" timestamp="2026-10-05T15:26:34.505+00:00" time="0.009"/>
    </testsuite>
</testsuites>
''',
    },
    'filtered': {
        'listing': '''{
  "rust-suites": {
    "coverage-probe": {
      "package-name": "coverage-probe",
      "binary-id": "coverage-probe",
      "binary-name": "coverage_probe",
      "testcases": {
        "filtered": {
          "kind": "test",
          "ignored": false,
          "filter-match": {
            "status": "mismatch",
            "reason": "expression"
          }
        },
        "flaky": {
          "kind": "test",
          "ignored": false,
          "filter-match": {
            "status": "mismatch",
            "reason": "expression"
          }
        },
        "ignored": {
          "kind": "test",
          "ignored": true,
          "filter-match": {
            "status": "mismatch",
            "reason": "ignored"
          }
        },
        "passes": {
          "kind": "test",
          "ignored": false,
          "filter-match": {
            "status": "matches"
          }
        }
      }
    }
  }
}''',
        'events': '''{"type":"suite","event":"started","test_count":2,"nextest":{"crate":"coverage-probe","test_binary":"coverage_probe","kind":"lib"}}
{"type":"test","event":"started","name":"coverage-probe::coverage_probe$ignored"}
{"type":"suite","event":"ok","passed":0,"failed":0,"ignored":1,"measured":0,"filtered_out":2,"exec_time":0,"nextest":{"crate":"coverage-probe","test_binary":"coverage_probe","kind":"lib"}}
{"type":"suite","event":"started","test_count":2,"nextest":{"crate":"coverage-probe","test_binary":"coverage_probe","kind":"lib"}}
{"type":"test","event":"started","name":"coverage-probe::coverage_probe$passes"}
{"type":"test","event":"ok","name":"coverage-probe::coverage_probe$passes","exec_time":0.03023805}
{"type":"suite","event":"ok","passed":1,"failed":0,"ignored":1,"measured":0,"filtered_out":2,"exec_time":0.03023805,"nextest":{"crate":"coverage-probe","test_binary":"coverage_probe","kind":"lib"}}
''',
        'junit': '''<?xml version="1.0" encoding="UTF-8"?>
<testsuites name="nextest-run" tests="1" skipped="0" failures="0" errors="0" uuid="832c4ddc-71d1-49ba-81e9-b2c365fc7908" timestamp="2026-10-05T15:26:37.921+00:00" time="0.036">
    <testsuite name="coverage-probe" tests="1" skipped="0" errors="0" failures="0">
        <testcase name="passes" classname="coverage-probe" timestamp="2026-10-05T15:26:37.924+00:00" time="0.030"/>
    </testsuite>
</testsuites>
''',
    },
    'interrupted': {
        'listing': '''{
  "rust-suites": {
    "coverage-probe": {
      "package-name": "coverage-probe",
      "binary-id": "coverage-probe",
      "binary-name": "coverage_probe",
      "testcases": {
        "a_pass": {
          "kind": "test",
          "ignored": false,
          "filter-match": {
            "status": "matches"
          }
        },
        "b_wait": {
          "kind": "test",
          "ignored": false,
          "filter-match": {
            "status": "matches"
          }
        }
      }
    }
  }
}''',
        'events': '''{"type":"suite","event":"started","test_count":2,"nextest":{"crate":"coverage-probe","test_binary":"coverage_probe","kind":"lib"}}
{"type":"test","event":"started","name":"coverage-probe::coverage_probe$a_pass"}
{"type":"test","event":"ok","name":"coverage-probe::coverage_probe$a_pass","exec_time":0.012768281}
{"type":"test","event":"started","name":"coverage-probe::coverage_probe$b_wait"}
''',
        'junit': '''<?xml version="1.0" encoding="UTF-8"?>
<testsuites name="nextest-run" tests="2" skipped="0" failures="1" errors="0" uuid="920ee485-9d36-42cd-bb06-feff20142af2" timestamp="2026-10-05T15:30:55.034+00:00" time="0.035">
    <testsuite name="coverage-probe" tests="2" skipped="0" errors="0" failures="1">
        <testcase name="a_pass" classname="coverage-probe" timestamp="2026-10-05T15:30:55.035+00:00" time="0.013"/>
        <testcase name="b_wait" classname="coverage-probe" timestamp="2026-10-05T15:30:55.048+00:00" time="0.021">
            <failure message="process aborted with signal 15 (SIGTERM)" type="test abort">process aborted with signal 15 (SIGTERM)</failure>
            <system-out>
running 1 test
</system-out>
            <system-err>(stdout and stderr are combined)</system-err>
        </testcase>
    </testsuite>
</testsuites>
''',
    },
}


CAPTURED_IGNORED_MODES = {
    'all': {
        'listing': '''{
  "rust-suites": {
    "coverage-probe": {
      "package-name": "coverage-probe",
      "binary-id": "coverage-probe",
      "binary-name": "coverage_probe",
      "testcases": {
        "opt_in": {
          "kind": "test",
          "ignored": true,
          "filter-match": {
            "status": "matches"
          }
        },
        "ordinary": {
          "kind": "test",
          "ignored": false,
          "filter-match": {
            "status": "matches"
          }
        }
      }
    }
  }
}''',
        'events': '''{"type":"suite","event":"started","test_count":2,"nextest":{"crate":"coverage-probe","test_binary":"coverage_probe","kind":"lib"}}
{"type":"test","event":"started","name":"coverage-probe::coverage_probe$opt_in"}
{"type":"test","event":"ok","name":"coverage-probe::coverage_probe$opt_in","exec_time":0.02726781}
{"type":"suite","event":"ok","passed":1,"failed":0,"ignored":1,"measured":0,"filtered_out":0,"exec_time":0.02726781,"nextest":{"crate":"coverage-probe","test_binary":"coverage_probe","kind":"lib"}}
{"type":"suite","event":"started","test_count":2,"nextest":{"crate":"coverage-probe","test_binary":"coverage_probe","kind":"lib"}}
{"type":"test","event":"started","name":"coverage-probe::coverage_probe$ordinary"}
{"type":"test","event":"ok","name":"coverage-probe::coverage_probe$ordinary","exec_time":0.024622307}
{"type":"suite","event":"ok","passed":1,"failed":0,"ignored":1,"measured":0,"filtered_out":0,"exec_time":0.024622307,"nextest":{"crate":"coverage-probe","test_binary":"coverage_probe","kind":"lib"}}
''',
        'junit': '''<?xml version="1.0" encoding="UTF-8"?>
<testsuites name="nextest-run" tests="2" skipped="0" failures="0" errors="0" uuid="24918fef-65f0-4ed1-956f-7d06bfb2ccde" timestamp="2026-10-05T15:55:14.097+00:00" time="0.070">
    <testsuite name="coverage-probe" tests="2" skipped="0" errors="0" failures="0">
        <testcase name="opt_in" classname="coverage-probe" timestamp="2026-10-05T15:55:14.098+00:00" time="0.027"/>
        <testcase name="ordinary" classname="coverage-probe" timestamp="2026-10-05T15:55:14.125+00:00" time="0.025"/>
    </testsuite>
</testsuites>
''',
    },
    'only': {
        'listing': '''{
  "rust-suites": {
    "coverage-probe": {
      "package-name": "coverage-probe",
      "binary-id": "coverage-probe",
      "binary-name": "coverage_probe",
      "testcases": {
        "opt_in": {
          "kind": "test",
          "ignored": true,
          "filter-match": {
            "status": "matches"
          }
        },
        "ordinary": {
          "kind": "test",
          "ignored": false,
          "filter-match": {
            "status": "mismatch",
            "reason": "ignored"
          }
        }
      }
    }
  }
}''',
        'events': '''{"type":"suite","event":"started","test_count":1,"nextest":{"crate":"coverage-probe","test_binary":"coverage_probe","kind":"lib"}}
{"type":"test","event":"started","name":"coverage-probe::coverage_probe$ordinary"}
{"type":"test","event":"started","name":"coverage-probe::coverage_probe$opt_in"}
{"type":"test","event":"ignored","name":"coverage-probe::coverage_probe$ordinary"}
{"type":"test","event":"ok","name":"coverage-probe::coverage_probe$opt_in","exec_time":0.053474325}
{"type":"suite","event":"ok","passed":1,"failed":0,"ignored":1,"measured":0,"filtered_out":18446744073709551615,"exec_time":0.053474325,"nextest":{"crate":"coverage-probe","test_binary":"coverage_probe","kind":"lib"}}
''',
        'junit': '''<?xml version="1.0" encoding="UTF-8"?>
<testsuites name="nextest-run" tests="1" skipped="0" failures="0" errors="0" uuid="c44657f5-5ae5-4f35-b74a-443083b1f700" timestamp="2026-10-05T15:55:14.906+00:00" time="0.056">
    <testsuite name="coverage-probe" tests="1" skipped="0" errors="0" failures="0">
        <testcase name="opt_in" classname="coverage-probe" timestamp="2026-10-05T15:55:14.909+00:00" time="0.053"/>
    </testsuite>
</testsuites>
''',
    },
    'all-filtered': {
        'listing': '''{
  "rust-suites": {
    "coverage-probe": {
      "package-name": "coverage-probe",
      "binary-id": "coverage-probe",
      "binary-name": "coverage_probe",
      "testcases": {
        "normal1": {
          "kind": "test",
          "ignored": false,
          "filter-match": {
            "status": "matches"
          }
        },
        "normal2": {
          "kind": "test",
          "ignored": false,
          "filter-match": {
            "status": "mismatch",
            "reason": "expression"
          }
        },
        "normal3": {
          "kind": "test",
          "ignored": false,
          "filter-match": {
            "status": "mismatch",
            "reason": "expression"
          }
        },
        "opt1": {
          "kind": "test",
          "ignored": true,
          "filter-match": {
            "status": "mismatch",
            "reason": "expression"
          }
        },
        "opt2": {
          "kind": "test",
          "ignored": true,
          "filter-match": {
            "status": "mismatch",
            "reason": "expression"
          }
        }
      }
    }
  }
}''',
        'events': '''{"type":"suite","event":"started","test_count":3,"nextest":{"crate":"coverage-probe","test_binary":"coverage_probe","kind":"lib"}}
{"type":"test","event":"started","name":"coverage-probe::coverage_probe$normal1"}
{"type":"test","event":"ok","name":"coverage-probe::coverage_probe$normal1","exec_time":0.004047634}
{"type":"suite","event":"ok","passed":1,"failed":0,"ignored":2,"measured":0,"filtered_out":2,"exec_time":0.004047634,"nextest":{"crate":"coverage-probe","test_binary":"coverage_probe","kind":"lib"}}
''',
        'junit': '''<?xml version="1.0" encoding="UTF-8"?>
<testsuites name="nextest-run" tests="1" skipped="0" failures="0" errors="0" uuid="3b69eb06-e877-4a77-99cb-421ad2bb2b38" timestamp="2026-10-05T16:01:03.355+00:00" time="0.004">
    <testsuite name="coverage-probe" tests="1" skipped="0" errors="0" failures="0">
        <testcase name="normal1" classname="coverage-probe" timestamp="2026-10-05T16:01:03.355+00:00" time="0.004"/>
    </testsuite>
</testsuites>
''',
    },
    'only-filtered': {
        'listing': '''{
  "rust-suites": {
    "coverage-probe": {
      "package-name": "coverage-probe",
      "binary-id": "coverage-probe",
      "binary-name": "coverage_probe",
      "testcases": {
        "normal1": {
          "kind": "test",
          "ignored": false,
          "filter-match": {
            "status": "mismatch",
            "reason": "ignored"
          }
        },
        "normal2": {
          "kind": "test",
          "ignored": false,
          "filter-match": {
            "status": "mismatch",
            "reason": "ignored"
          }
        },
        "normal3": {
          "kind": "test",
          "ignored": false,
          "filter-match": {
            "status": "mismatch",
            "reason": "ignored"
          }
        },
        "opt1": {
          "kind": "test",
          "ignored": true,
          "filter-match": {
            "status": "matches"
          }
        },
        "opt2": {
          "kind": "test",
          "ignored": true,
          "filter-match": {
            "status": "mismatch",
            "reason": "expression"
          }
        }
      }
    }
  }
}''',
        'events': '''{"type":"suite","event":"started","test_count":2,"nextest":{"crate":"coverage-probe","test_binary":"coverage_probe","kind":"lib"}}
{"type":"test","event":"started","name":"coverage-probe::coverage_probe$normal1"}
{"type":"test","event":"started","name":"coverage-probe::coverage_probe$normal2"}
{"type":"test","event":"started","name":"coverage-probe::coverage_probe$normal3"}
{"type":"test","event":"started","name":"coverage-probe::coverage_probe$opt1"}
{"type":"test","event":"ignored","name":"coverage-probe::coverage_probe$normal1"}
{"type":"test","event":"ignored","name":"coverage-probe::coverage_probe$normal2"}
{"type":"test","event":"ignored","name":"coverage-probe::coverage_probe$normal3"}
{"type":"test","event":"ok","name":"coverage-probe::coverage_probe$opt1","exec_time":0.005019092}
{"type":"suite","event":"ok","passed":1,"failed":0,"ignored":2,"measured":0,"filtered_out":18446744073709551615,"exec_time":0.005019092,"nextest":{"crate":"coverage-probe","test_binary":"coverage_probe","kind":"lib"}}
''',
        'junit': '''<?xml version="1.0" encoding="UTF-8"?>
<testsuites name="nextest-run" tests="1" skipped="0" failures="0" errors="0" uuid="7552f528-dcdf-4ce3-b4b1-99fdc3879661" timestamp="2026-10-05T16:01:03.999+00:00" time="0.005">
    <testsuite name="coverage-probe" tests="1" skipped="0" errors="0" failures="0">
        <testcase name="opt1" classname="coverage-probe" timestamp="2026-10-05T16:01:03.999+00:00" time="0.005"/>
    </testsuite>
</testsuites>
''',
    },
}

# Native tool-filtered stdout/JUnit; replay uses the pre-resume inventory.
CAPTURED_MODE_RESUME = {
    ('default', 'fresh'): {
        'events': '''{"type":"suite","event":"started","test_count":2,"nextest":{"crate":"coverage-probe","test_binary":"coverage_probe","kind":"lib"}}
{"type":"test","event":"started","name":"coverage-probe::coverage_probe$opt_in"}
{"type":"suite","event":"ok","passed":0,"failed":0,"ignored":1,"measured":0,"filtered_out":0,"exec_time":0,"nextest":{"crate":"coverage-probe","test_binary":"coverage_probe","kind":"lib"}}
{"type":"suite","event":"started","test_count":2,"nextest":{"crate":"coverage-probe","test_binary":"coverage_probe","kind":"lib"}}
{"type":"test","event":"started","name":"coverage-probe::coverage_probe$ordinary"}
{"type":"test","event":"ok","name":"coverage-probe::coverage_probe$ordinary","exec_time":0.003753527}
{"type":"suite","event":"ok","passed":1,"failed":0,"ignored":1,"measured":0,"filtered_out":0,"exec_time":0.003753527,"nextest":{"crate":"coverage-probe","test_binary":"coverage_probe","kind":"lib"}}
''',
        'junit': '''<?xml version="1.0" encoding="UTF-8"?>
<testsuites name="nextest-run" tests="1" skipped="0" failures="0" errors="0" uuid="8b37de6f-7f9c-46ba-8065-eccc709c1c3b" timestamp="2026-10-05T16:02:58.130+00:00" time="0.004">
    <testsuite name="coverage-probe" tests="1" skipped="0" errors="0" failures="0">
        <testcase name="ordinary" classname="coverage-probe" timestamp="2026-10-05T16:02:58.130+00:00" time="0.004"/>
    </testsuite>
</testsuites>
''',
        'listing': '''{
  "rust-suites": {
    "coverage-probe": {
      "package-name": "coverage-probe",
      "binary-id": "coverage-probe",
      "binary-name": "coverage_probe",
      "testcases": {
        "opt_in": {
          "kind": "test",
          "ignored": true,
          "filter-match": {
            "status": "mismatch",
            "reason": "ignored"
          }
        },
        "ordinary": {
          "kind": "test",
          "ignored": false,
          "filter-match": {
            "status": "matches"
          }
        }
      }
    }
  }
}''',
    },
    ('default', 'resume_ordinary'): {
        'events': '''{"type":"suite","event":"started","test_count":1,"nextest":{"crate":"coverage-probe","test_binary":"coverage_probe","kind":"lib"}}
{"type":"test","event":"started","name":"coverage-probe::coverage_probe$opt_in"}
{"type":"suite","event":"ok","passed":0,"failed":0,"ignored":1,"measured":0,"filtered_out":0,"exec_time":0,"nextest":{"crate":"coverage-probe","test_binary":"coverage_probe","kind":"lib"}}
''',
        'junit': '''<?xml version="1.0" encoding="UTF-8"?>
<testsuites name="nextest-run" tests="0" skipped="0" failures="0" errors="0" uuid="25bdcee1-7db8-4ed8-999c-fbe784cff121" timestamp="2026-10-05T16:02:58.313+00:00" time="0.000">
</testsuites>
''',
    },
    ('default', 'resume_opt_in'): {
        'events': '''{"type":"suite","event":"started","test_count":2,"nextest":{"crate":"coverage-probe","test_binary":"coverage_probe","kind":"lib"}}
{"type":"test","event":"started","name":"coverage-probe::coverage_probe$opt_in"}
{"type":"suite","event":"ok","passed":0,"failed":0,"ignored":1,"measured":0,"filtered_out":0,"exec_time":0,"nextest":{"crate":"coverage-probe","test_binary":"coverage_probe","kind":"lib"}}
{"type":"suite","event":"started","test_count":2,"nextest":{"crate":"coverage-probe","test_binary":"coverage_probe","kind":"lib"}}
{"type":"test","event":"started","name":"coverage-probe::coverage_probe$ordinary"}
{"type":"test","event":"ok","name":"coverage-probe::coverage_probe$ordinary","exec_time":0.00424383}
{"type":"suite","event":"ok","passed":1,"failed":0,"ignored":1,"measured":0,"filtered_out":0,"exec_time":0.00424383,"nextest":{"crate":"coverage-probe","test_binary":"coverage_probe","kind":"lib"}}
''',
        'junit': '''<?xml version="1.0" encoding="UTF-8"?>
<testsuites name="nextest-run" tests="1" skipped="0" failures="0" errors="0" uuid="bd3a3e27-495f-4a11-baae-9b0242b7d092" timestamp="2026-10-05T16:02:58.487+00:00" time="0.005">
    <testsuite name="coverage-probe" tests="1" skipped="0" errors="0" failures="0">
        <testcase name="ordinary" classname="coverage-probe" timestamp="2026-10-05T16:02:58.487+00:00" time="0.004"/>
    </testsuite>
</testsuites>
''',
    },
    ('default', 'resume_both'): {
        'events': '''{"type":"suite","event":"started","test_count":1,"nextest":{"crate":"coverage-probe","test_binary":"coverage_probe","kind":"lib"}}
{"type":"test","event":"started","name":"coverage-probe::coverage_probe$opt_in"}
{"type":"suite","event":"ok","passed":0,"failed":0,"ignored":1,"measured":0,"filtered_out":0,"exec_time":0,"nextest":{"crate":"coverage-probe","test_binary":"coverage_probe","kind":"lib"}}
''',
        'junit': '''<?xml version="1.0" encoding="UTF-8"?>
<testsuites name="nextest-run" tests="0" skipped="0" failures="0" errors="0" uuid="d647ceff-9ab8-4947-8cb8-a4673b30d8d0" timestamp="2026-10-05T16:02:58.660+00:00" time="0.000">
</testsuites>
''',
    },
    ('all', 'resume_ordinary'): {
        'events': '''{"type":"suite","event":"started","test_count":1,"nextest":{"crate":"coverage-probe","test_binary":"coverage_probe","kind":"lib"}}
{"type":"test","event":"started","name":"coverage-probe::coverage_probe$opt_in"}
{"type":"suite","event":"ok","passed":0,"failed":0,"ignored":1,"measured":0,"filtered_out":1,"exec_time":0,"nextest":{"crate":"coverage-probe","test_binary":"coverage_probe","kind":"lib"}}
{"type":"suite","event":"started","test_count":1,"nextest":{"crate":"coverage-probe","test_binary":"coverage_probe","kind":"lib"}}
{"type":"test","event":"ok","name":"coverage-probe::coverage_probe$opt_in","exec_time":0.004719626}
{"type":"suite","event":"ok","passed":1,"failed":0,"ignored":1,"measured":0,"filtered_out":0,"exec_time":0.004719626,"nextest":{"crate":"coverage-probe","test_binary":"coverage_probe","kind":"lib"}}
''',
        'junit': '''<?xml version="1.0" encoding="UTF-8"?>
<testsuites name="nextest-run" tests="1" skipped="0" failures="0" errors="0" uuid="ccdd9726-8bc9-4f0a-907b-7779e4b40256" timestamp="2026-10-05T16:02:59.200+00:00" time="0.005">
    <testsuite name="coverage-probe" tests="1" skipped="0" errors="0" failures="0">
        <testcase name="opt_in" classname="coverage-probe" timestamp="2026-10-05T16:02:59.201+00:00" time="0.005"/>
    </testsuite>
</testsuites>
''',
    },
    ('all', 'resume_opt_in'): {
        'events': '''{"type":"suite","event":"started","test_count":2,"nextest":{"crate":"coverage-probe","test_binary":"coverage_probe","kind":"lib"}}
{"type":"test","event":"started","name":"coverage-probe::coverage_probe$ordinary"}
{"type":"test","event":"ok","name":"coverage-probe::coverage_probe$ordinary","exec_time":0.005466696}
{"type":"suite","event":"ok","passed":1,"failed":0,"ignored":1,"measured":0,"filtered_out":0,"exec_time":0.005466696,"nextest":{"crate":"coverage-probe","test_binary":"coverage_probe","kind":"lib"}}
''',
        'junit': '''<?xml version="1.0" encoding="UTF-8"?>
<testsuites name="nextest-run" tests="1" skipped="0" failures="0" errors="0" uuid="a96b452d-4009-4527-be94-b82a39287b59" timestamp="2026-10-05T16:02:59.384+00:00" time="0.006">
    <testsuite name="coverage-probe" tests="1" skipped="0" errors="0" failures="0">
        <testcase name="ordinary" classname="coverage-probe" timestamp="2026-10-05T16:02:59.384+00:00" time="0.005"/>
    </testsuite>
</testsuites>
''',
    },
    ('all', 'resume_both'): {
        'events': '''''',
        'junit': '''<?xml version="1.0" encoding="UTF-8"?>
<testsuites name="nextest-run" tests="0" skipped="0" failures="0" errors="0" uuid="e783c4c8-608b-4551-b0dc-783c1f1f4e72" timestamp="2026-10-05T16:02:59.573+00:00" time="0.000">
</testsuites>
''',
    },
    ('only', 'resume_ordinary'): {
        'events': '''{"type":"suite","event":"started","test_count":1,"nextest":{"crate":"coverage-probe","test_binary":"coverage_probe","kind":"lib"}}
{"type":"test","event":"started","name":"coverage-probe::coverage_probe$ordinary"}
{"type":"test","event":"started","name":"coverage-probe::coverage_probe$opt_in"}
{"type":"test","event":"ignored","name":"coverage-probe::coverage_probe$ordinary"}
{"type":"test","event":"ok","name":"coverage-probe::coverage_probe$opt_in","exec_time":0.004094281}
{"type":"suite","event":"ok","passed":1,"failed":0,"ignored":1,"measured":0,"filtered_out":18446744073709551615,"exec_time":0.004094281,"nextest":{"crate":"coverage-probe","test_binary":"coverage_probe","kind":"lib"}}
''',
        'junit': '''<?xml version="1.0" encoding="UTF-8"?>
<testsuites name="nextest-run" tests="1" skipped="0" failures="0" errors="0" uuid="a15979ba-f8d3-4740-8908-c4791446d938" timestamp="2026-10-05T16:03:00.240+00:00" time="0.004">
    <testsuite name="coverage-probe" tests="1" skipped="0" errors="0" failures="0">
        <testcase name="opt_in" classname="coverage-probe" timestamp="2026-10-05T16:03:00.240+00:00" time="0.004"/>
    </testsuite>
</testsuites>
''',
    },
    ('only', 'resume_opt_in'): {
        'events': '''{"type":"suite","event":"started","test_count":1,"nextest":{"crate":"coverage-probe","test_binary":"coverage_probe","kind":"lib"}}
{"type":"test","event":"started","name":"coverage-probe::coverage_probe$ordinary"}
{"type":"suite","event":"ok","passed":0,"failed":0,"ignored":1,"measured":0,"filtered_out":0,"exec_time":0,"nextest":{"crate":"coverage-probe","test_binary":"coverage_probe","kind":"lib"}}
''',
        'junit': '''<?xml version="1.0" encoding="UTF-8"?>
<testsuites name="nextest-run" tests="0" skipped="0" failures="0" errors="0" uuid="e1bb1fce-8d5a-42c2-b0e1-d7723bc7215e" timestamp="2026-10-05T16:03:00.381+00:00" time="0.000">
</testsuites>
''',
    },
    ('only', 'resume_both'): {
        'events': '''{"type":"suite","event":"started","test_count":1,"nextest":{"crate":"coverage-probe","test_binary":"coverage_probe","kind":"lib"}}
{"type":"test","event":"started","name":"coverage-probe::coverage_probe$ordinary"}
{"type":"suite","event":"ok","passed":0,"failed":0,"ignored":1,"measured":0,"filtered_out":0,"exec_time":0,"nextest":{"crate":"coverage-probe","test_binary":"coverage_probe","kind":"lib"}}
''',
        'junit': '''<?xml version="1.0" encoding="UTF-8"?>
<testsuites name="nextest-run" tests="0" skipped="0" failures="0" errors="0" uuid="4167a3cb-7b19-4eec-9af7-9f40778b55ef" timestamp="2026-10-05T16:03:00.533+00:00" time="0.000">
</testsuites>
''',
    },
}

class CapturedNextestTests(unittest.TestCase):
    setUp = AttemptReceiptTests.setUp
    scope = staticmethod(AttemptReceiptTests.scope)
    snapshot = staticmethod(AttemptReceiptTests.snapshot)

    def harness(self, root, fixture, count=1, interrupted=False):
        fixtures = fixture if isinstance(fixture, list) else [fixture] * count
        def lines(item):
            yield from item['events'].splitlines(keepends=True)
            if interrupted:
                raise gate.Terminated(gate.signal.SIGTERM)
        harness = PlannedRunHarness(root, [(lines(item), 100 if interrupted else 0) for item in fixtures])
        if isinstance(fixture, list):
            listings = iter(fixtures)
            original_run = harness.fake_run
            def run(command, cwd, env=None):
                if command[:3] == ['cargo', 'nextest', 'list'] and not harness.relist_pending:
                    harness.listing = next(listings)['listing']
                return original_run(command, cwd, env)
            harness.fake_run = run
        else:
            harness.listing = fixture['listing']
        children = iter(fixtures)
        original = harness.fake_popen
        def popen(command, **kwargs):
            config = Path(command[command.index('--tool-config-file') + 1].split(':', 1)[1])
            profile = command[command.index('--profile') + 1]
            junit = tomli.loads(config.read_text())['profile'][profile]['junit']['path']
            (config.parent / junit).write_text(next(children)['junit'])
            return original(command, **kwargs)
        harness.fake_popen = popen
        return harness

    def proof(self, root, plans):
        directory = latest_attempt(self.scope(root, plans))
        return directory, json.loads((directory / 'coverage.json').read_text())

    def test_repeated_frames_reject_duplicate_credit_and_contradictions(self):
        fixture = CAPTURED_NEXTEST['filtered']
        lines = fixture['events'].splitlines(keepends=True)
        variants = {
            'duplicate summary': fixture['events'] + lines[-1],
            'duplicate test across frames': fixture['events'] + ''.join(lines[-4:]),
            'overlapping starts': lines[0] + fixture['events'],
            'wrong frame count': fixture['events'].replace('"passed":0', '"passed":1'),
            'wrong ignored count': fixture['events'].replace('"ignored":1', '"ignored":2'),
            'expression filtered event': ''.join(lines[:-1]) + event('ok', 'coverage-probe::coverage_probe$filtered') + lines[-1],
            'unknown suite': fixture['events'].replace('"crate":"coverage-probe"', '"crate":"unknown"'),
        }
        for reason, raw in variants.items():
            with self.subTest(reason=reason), tempfile.TemporaryDirectory() as temp:
                root = Path(temp)
                with contextlib.redirect_stderr(io.StringIO()):
                    self.assertEqual(self.harness(root, dict(fixture, events=raw)).execute(make_args(root, plan=[])), 2)
                directory, proof = self.proof(root, [])
                self.assertFalse(proof['complete'])
                self.assertTrue(proof['errors'])
                self.assertFalse((directory.parent.parent / 'complete').exists())

    def test_ignored_filter_reason_is_independent_of_annotation(self):
        listing = json.loads(CAPTURED_NEXTEST['filtered']['listing'])
        tests = listing['rust-suites']['coverage-probe']['testcases']
        tests['ignored']['filter-match']['reason'] = 'expression'
        members, _ = gate.inventory(json.dumps(listing))
        self.assertFalse(members['coverage-probe', 'ignored']['active'])
        tests['ignored']['filter-match']['reason'] = 'ignored'
        tests['ignored']['ignored'] = False
        members, _ = gate.inventory(json.dumps(listing))
        self.assertTrue(members['coverage-probe', 'ignored']['active'])

    def test_cancellation_exception_rejects_missing_or_conflicting_proof(self):
        fixture = CAPTURED_NEXTEST['interrupted']
        variants = {
            'unknown case': dict(fixture, junit=fixture['junit'].replace('name="b_wait"', 'name="unknown"')),
            'unstarted abort': dict(fixture, events=''.join(fixture['events'].splitlines(keepends=True)[:-1])),
            'unrecorded success': dict(fixture, junit='<testsuites><testsuite name="coverage-probe"><testcase name="a_pass"/><testcase name="b_wait"/></testsuite></testsuites>'),
            'duplicate case': dict(fixture, junit=fixture['junit'].replace('</testsuite>', '<testcase name="a_pass"/></testsuite>')),
            'conflicting pass': dict(fixture, junit=fixture['junit'].replace('/>', '><failure/></testcase>', 1)),
            'ordinary failure': dict(fixture, junit=fixture['junit'].replace('type="test abort"', 'type="test failure"')),
            'missing passed case': dict(fixture, junit='\n'.join(line for line in fixture['junit'].splitlines() if 'name="a_pass"' not in line)),
        }
        for reason, changed in variants.items():
            with self.subTest(reason=reason), tempfile.TemporaryDirectory() as temp:
                root = Path(temp)
                with contextlib.redirect_stderr(io.StringIO()):
                    self.assertEqual(self.harness(root, changed, interrupted=True).execute(make_args(root, plan=[])), 143)
                directory, proof = self.proof(root, [])
                self.assertFalse(proof['complete'])
                self.assertTrue(proof['errors'])
                receipt = json.loads((directory / 'run.json').read_text())
                tree = directory.parent.parent
                credits, _ = gate.eligible_credits(tree / 'passed.jsonl', gate.Evidence(tree, receipt))
                self.assertEqual(credits, {})

    def test_cancellation_invalidates_older_pass_in_shared_journal(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            plans = ['-p coverage-probe --lib']
            fixture = CAPTURED_NEXTEST['interrupted']
            passed = dict(fixture,
                events=event('ok', 'coverage-probe::coverage_probe$a_pass') + event('ok', 'coverage-probe::coverage_probe$b_wait'),
                junit='<testsuites><testsuite name="coverage-probe"><testcase name="a_pass"/><testcase name="b_wait"/></testsuite></testsuites>')
            self.assertEqual(self.harness(root, passed).execute(make_args(root, plan=plans)), 0)
            old, _ = self.proof(root, plans)
            frozen = self.snapshot(old)
            with contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(self.harness(root, fixture, interrupted=True).execute(
                    make_args(root, plan=plans, resume='1', force='1')), 143)
            directory, proof = self.proof(root, plans)
            self.assertFalse(proof['complete'])
            self.assertFalse((self.scope(root, plans) / 'complete').exists())
            receipt = json.loads((directory / 'run.json').read_text())
            tree = root / 'cache' / KEY
            credits, _ = gate.eligible_credits(tree / 'passed.jsonl', gate.Evidence(tree, receipt))
            self.assertEqual(set(credits), {('coverage-probe', 'a_pass')})
            row = json.loads((tree / 'passed.jsonl').read_text().splitlines()[-1])
            self.assertEqual(row['test'], 'b_wait')
            self.assertEqual(row['failure_evidence']['source'], 'junit')
            self.assertNotIn('event_line', row)
            self.assertEqual(self.snapshot(old), frozen)

    def test_explicit_ignored_modes_execute_shortcut_force_and_overlap(self):
        for mode, overlap in product(('all', 'only'), (False, True)):
            with self.subTest(mode=mode, overlap=overlap), tempfile.TemporaryDirectory() as temp:
                root = Path(temp)
                plans = [f'-p coverage-probe --lib --run-ignored {mode}'] * (2 if overlap else 1)
                fixture = CAPTURED_IGNORED_MODES[mode]
                passed = [['coverage-probe', name] for name in (['opt_in', 'ordinary'] if mode == 'all' else ['opt_in'])]
                ignored = [] if mode == 'all' else [['coverage-probe', 'ordinary']]
                frozen = {}
                for step in ('execution', 'shortcut', 'force'):
                    child = self.harness(root, fixture, count=0 if step == 'shortcut' else len(plans))
                    self.assertEqual(child.execute(make_args(root, plan=plans,
                        resume='0' if step == 'execution' else '1', force='1' if step == 'force' else '0')), 0)
                    directory, proof = self.proof(root, plans)
                    self.assertTrue(proof['complete'])
                    self.assertEqual(proof['categories']['resumed-passed' if step == 'shortcut' else 'executed-passed'], passed)
                    self.assertEqual(proof['categories']['ignored'], ignored)
                    self.assertEqual(proof['inactive_filtered'], [])
                    for old, snapshot in frozen.items():
                        self.assertEqual(self.snapshot(old), snapshot)
                    frozen[directory] = self.snapshot(directory)

    def test_ignored_modes_combine_with_expression_filters(self):
        for mode in ('all', 'only'):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as temp:
                root = Path(temp)
                name = 'normal1' if mode == 'all' else 'opt1'
                plans = [f'-p coverage-probe --lib --run-ignored {mode} -E test(={name})']
                fixture = CAPTURED_IGNORED_MODES[mode + '-filtered']
                for step in ('execution', 'shortcut', 'force'):
                    child = self.harness(root, fixture, count=0 if step == 'shortcut' else 1)
                    self.assertEqual(child.execute(make_args(root, plan=plans,
                        resume='0' if step == 'execution' else '1', force='1' if step == 'force' else '0')), 0)
                    _, proof = self.proof(root, plans)
                    self.assertTrue(proof['complete'])
                    self.assertEqual(proof['categories']['resumed-passed' if step == 'shortcut' else 'executed-passed'], [['coverage-probe', name]])
                    self.assertEqual(proof['categories']['ignored'], [] if mode == 'all' else
                        [['coverage-probe', n] for n in ('normal1', 'normal2', 'normal3')])
                    self.assertEqual(proof['inactive_filtered'], [['coverage-probe', n] for n in
                        (('normal2', 'normal3', 'opt1', 'opt2') if mode == 'all' else ('opt2',))])

    def test_ignored_mode_overlap_does_not_supersede_executed_passes(self):
        for modes in (('all', 'only'), ('only', 'all')):
            with self.subTest(modes=modes), tempfile.TemporaryDirectory() as temp:
                root = Path(temp)
                plans = [f'-p coverage-probe --lib --run-ignored {m}' for m in modes]
                fixtures = [CAPTURED_IGNORED_MODES[m] for m in modes]
                frozen = {}
                for step in ('execution', 'shortcut', 'force'):
                    child = self.harness(root, [] if step == 'shortcut' else fixtures)
                    self.assertEqual(child.execute(make_args(root, plan=plans,
                        resume='0' if step == 'execution' else '1', force='1' if step == 'force' else '0')), 0)
                    directory, proof = self.proof(root, plans)
                    self.assertTrue(proof['complete'])
                    self.assertEqual(proof['categories']['ignored'], [])
                    self.assertEqual(proof['categories']['resumed-passed' if step == 'shortcut' else 'executed-passed'],
                                     [['coverage-probe', 'opt_in'], ['coverage-probe', 'ordinary']])
                    for old, snapshot in frozen.items():
                        self.assertEqual(self.snapshot(old), snapshot)
                    frozen[directory] = self.snapshot(directory)

    def test_prior_pass_is_not_resume_credit_for_currently_skipped_test(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            all_plans = ['-p coverage-probe --lib --run-ignored all']
            only_plans = ['-p coverage-probe --lib --run-ignored only']
            self.assertEqual(self.harness(root, CAPTURED_IGNORED_MODES['all']).execute(make_args(root, plan=all_plans)), 0)
            source, _ = self.proof(root, all_plans)
            frozen = self.snapshot(source)
            fixture = dict(CAPTURED_IGNORED_MODES['only'],
                events=event('ignored', 'coverage-probe::coverage_probe$ordinary') +
                    suite_event(crate='coverage-probe', binary='coverage_probe', passed=0, failed=0, ignored=1),
                junit='<testsuites/>')
            self.assertEqual(self.harness(root, fixture).execute(make_args(root, plan=only_plans, resume='1')), 0)
            _, proof = self.proof(root, only_plans)
            self.assertEqual(proof['categories']['resumed-passed'], [['coverage-probe', 'opt_in']])
            self.assertEqual(proof['categories']['ignored'], [['coverage-probe', 'ordinary']])
            self.assertEqual(self.snapshot(source), frozen)

    def test_ignored_annotation_cannot_hide_missing_or_contradictory_execution(self):
        original = CAPTURED_IGNORED_MODES['all']
        junit = '\n'.join(line for line in original['junit'].splitlines() if 'name="opt_in"' not in line)
        ignored = original['events'].replace('"event":"ok","name":"coverage-probe::coverage_probe$opt_in"',
                                            '"event":"ignored","name":"coverage-probe::coverage_probe$opt_in"')
        ignored = ignored.replace('"passed":1', '"passed":0', 1)
        missing = '\n'.join(line for line in ignored.splitlines() if '$opt_in"' not in line) + '\n'
        for name, raw in (('contradictory', ignored), ('missing', missing)):
            with self.subTest(name=name), tempfile.TemporaryDirectory() as temp:
                root = Path(temp)
                plans = ['-p coverage-probe --lib --run-ignored all']
                with contextlib.redirect_stderr(io.StringIO()):
                    self.assertEqual(self.harness(root, dict(original, events=raw, junit=junit)).execute(
                        make_args(root, plan=plans)), 2)
                _, proof = self.proof(root, plans)
                self.assertFalse(proof['complete'])
                self.assertEqual(proof['categories']['ignored'], [])

    def test_native_ignored_modes_with_each_partial_resume_filter(self):
        credit_cases = {'fresh': [], 'resume_ordinary': ['ordinary'], 'resume_opt_in': ['opt_in'],
                        'resume_both': ['opt_in', 'ordinary'], 'force': ['opt_in', 'ordinary']}
        for mode, case in product(('default', 'all', 'only'), credit_cases):
            with self.subTest(mode=mode, case=case), tempfile.TemporaryDirectory() as temp:
                root = Path(temp)
                credit = credit_cases[case]
                frozen = {}
                if credit:
                    seed = dict(CAPTURED_IGNORED_MODES['all'],
                        events=''.join(event('ok', 'coverage-probe::coverage_probe$' + name) for name in credit),
                        junit='<testsuites><testsuite name="coverage-probe">' +
                            ''.join(f'<testcase name="{name}"/>' for name in credit) + '</testsuite></testsuites>')
                    child = self.harness(root, seed)
                    child.runs = [(lines, 101) for lines, _ in child.runs]
                    seed_plans = ['-p coverage-probe --run-ignored all']
                    self.assertEqual(child.execute(make_args(root, plan=seed_plans)), 101)
                    source, _ = self.proof(root, seed_plans)
                    frozen[source] = self.snapshot(source)
                base = CAPTURED_MODE_RESUME['default', 'fresh'] if mode == 'default' else CAPTURED_IGNORED_MODES[mode]
                fixture = base if case in ('fresh', 'force') else dict(base, **CAPTURED_MODE_RESUME[mode, case])
                plans = [f'-p coverage-probe --lib --run-ignored {mode}']
                self.assertEqual(self.harness(root, fixture).execute(make_args(root, plan=plans,
                    resume='1', force='1' if case == 'force' else '0')), 0)
                directory, proof = self.proof(root, plans)
                executable = {'ordinary'} if mode == 'default' else {'opt_in'} if mode == 'only' else {'opt_in', 'ordinary'}
                resumed = executable & set(credit) if case != 'force' else set()
                for category, names in (('executed-passed', executable - resumed), ('resumed-passed', resumed),
                                        ('ignored', {'opt_in', 'ordinary'} - executable)):
                    self.assertEqual(proof['categories'][category], [['coverage-probe', name] for name in sorted(names)])
                self.assertTrue(proof['complete'])
                frozen[directory] = self.snapshot(directory)
                shortcut = self.harness(root, base, count=0)
                self.assertEqual(shortcut.execute(make_args(root, plan=plans, resume='1')), 0)
                self.assertEqual(shortcut.run_commands, [])
                for old, snapshot in frozen.items():
                    self.assertEqual(self.snapshot(old), snapshot)

    def test_actual_ignored_metadata_and_frames_complete_and_shortcut(self):
        for case, plans in product(('full', 'filtered'), ([], ['-p coverage-probe --lib'],
                                                            ['-p coverage-probe --lib', '-p coverage-probe'])):
            with self.subTest(case=case, plans=plans), tempfile.TemporaryDirectory() as temp:
                root = Path(temp)
                fixture = CAPTURED_NEXTEST[case]
                harness = self.harness(root, fixture, count=len(plans) or 1)
                self.assertEqual(harness.execute(make_args(root, plan=plans)), 0)
                directory, proof = self.proof(root, plans)
                self.assertTrue(proof['complete'])
                passed = ['filtered', 'flaky', 'passes'] if case == 'full' else ['passes']
                self.assertEqual(proof['categories']['executed-passed'], [['coverage-probe', t] for t in passed])
                self.assertEqual(proof['categories']['ignored'], [['coverage-probe', 'ignored']])
                self.assertEqual(proof['inactive_filtered'], [] if case == 'full' else
                                 [['coverage-probe', t] for t in ['filtered', 'flaky']])
                frozen = self.snapshot(directory)
                shortcut = self.harness(root, fixture, count=0)
                self.assertEqual(shortcut.execute(make_args(root, plan=plans, resume='1')), 0)
                self.assertEqual(shortcut.run_commands, [])
                _, resumed = self.proof(root, plans)
                self.assertEqual(resumed['categories']['resumed-passed'], proof['categories']['executed-passed'])
                self.assertEqual(self.snapshot(directory), frozen)

    def test_actual_cancellation_junit_retains_raw_pass_without_completion(self):
        for plans in ([], ['-p coverage-probe --lib']):
            with self.subTest(plans=plans), tempfile.TemporaryDirectory() as temp:
                root = Path(temp)
                fixture = CAPTURED_NEXTEST['interrupted']
                first = self.harness(root, fixture, interrupted=True)
                with contextlib.redirect_stderr(io.StringIO()):
                    self.assertEqual(first.execute(make_args(root, plan=plans)), 143)
                directory, proof = self.proof(root, plans)
                receipt = json.loads((directory / 'run.json').read_text())
                self.assertEqual(receipt['results'][0]['native_exit_code'], 100)
                self.assertIsNone(receipt['results'][0]['exit_code'])
                self.assertFalse(proof['complete'])
                self.assertFalse((self.scope(root, plans) / 'complete').exists())
                self.assertEqual(proof['categories']['executed-passed'], [['coverage-probe', 'a_pass']])
                self.assertEqual(proof['categories']['failed'], [['coverage-probe', 'b_wait']])
                frozen = self.snapshot(directory)
                successor = dict(fixture, events=event('ok', 'coverage-probe::coverage_probe$b_wait'),
                    junit='<testsuites><testsuite name="coverage-probe"><testcase name="b_wait"/></testsuite></testsuites>')
                second = self.harness(root, successor)
                self.assertEqual(second.execute(make_args(root, plan=plans, resume='1')), 0)
                _, proof = self.proof(root, plans)
                self.assertTrue(proof['complete'])
                self.assertEqual(proof['categories']['executed-passed'], [['coverage-probe', 'b_wait']])
                self.assertEqual(proof['categories']['resumed-passed'], [['coverage-probe', 'a_pass']])
                self.assertEqual(self.snapshot(directory), frozen)


class TimeoutMultiplierTests(unittest.TestCase):
    """`make test` / `test-changed` / `test-select` default
    INTENTD_TEST_TIMEOUT_MULTIPLIER to 3; the runner shows the value and never
    lets a pass at one multiplier resume a run at another."""

    def test_display_factor_follows_the_test_support_rules(self):
        # Mirrors timeout.rs's tests: unset/malformed -> 1, never below 1, capped.
        # Inputs Python's float()/strip() accept but Rust's trim().parse::<f64>()
        # rejects must also mean 1: digit separators, non-ASCII digits, and the
        # separators U+001C..U+001F that Python treats as whitespace.
        cases = {None: 1.0, "": 1.0, "bogus": 1.0, "NaN": 1.0, "inf": 1.0, "1_0": 1.0,
                 "\uff13": 1.0, "\x1f3": 1.0, "3\x1c": 1.0, "0x3": 1.0,
                 "3": 3.0, " 3 ": 3.0, "\u30003\u2003": 3.0, "\t3\n": 3.0, "+3": 3.0,
                 "3.": 3.0, ".5e1": 5.0, "1.5": 1.5, "0": 1.0, "0.1": 1.0, "-1": 1.0,
                 "-inf": 1.0, "Infinity": 1.0, "1e300": 20.0, "20": 20.0}
        for setting, expected in cases.items():
            with self.subTest(setting=setting):
                self.assertEqual(gate.timeout_multiplier(setting), expected)

    def test_description_names_the_factor_and_the_raw_setting(self):
        name = gate.TIMEOUT_MULTIPLIER_ENV
        self.assertEqual(gate.timeout_description({}), f"test time limits x1 ({name} unset)")
        self.assertEqual(gate.timeout_description({name: "3"}), f"test time limits x3 ({name}=3)")
        self.assertEqual(gate.timeout_description({name: "1.5"}), f"test time limits x1.5 ({name}=1.5)")
        self.assertEqual(gate.timeout_description({name: ""}), f"test time limits x1 ({name}='')")
        self.assertEqual(gate.timeout_description({name: "1e9"}), f"test time limits x20 ({name}=1e9)")
        self.assertEqual(gate.timeout_description({name: "\uff13"}), f"test time limits x1 ({name}='\uff13')")

    def test_each_multiplier_keeps_separate_resume_credit(self):
        name = gate.TIMEOUT_MULTIPLIER_ENV
        with tempfile.TemporaryDirectory() as directory, mock.patch.object(
            gate, "worktree_tree", return_value="tree"
        ), mock.patch.object(gate, "submodule_heads", return_value=[]), mock.patch.object(
            gate, "required_hash", return_value="hash"
        ), mock.patch.object(gate, "run", return_value="version"), mock.patch.object(
            gate, "build_settings", return_value={}
        ):
            root = Path(directory)
            # Grouped by the stretch the tests actually apply.
            groups = {1.0: ("unset", "1", "", "0", "bogus", "\uff13"), 3.0: ("3", "3.0", " 3 "),
                      2.0: ("2",), 20.0: ("20", "1e9")}
            keys, inputs = {}, {}
            for factor, settings in groups.items():
                for setting in settings:
                    env = {} if setting == "unset" else {name: setting}
                    with mock.patch.dict(os.environ, env, clear=True):
                        keys[setting] = gate.tree_key(root, root)
                        inputs[setting] = gate.tree_inputs(root, root)
                    self.assertEqual(keys[setting], keys[settings[0]], (setting, settings[0]))
                    if factor == 1.0:
                        # x1 runs (direct runner callers, an explicit 1, and every
                        # record made before the make default) keep their key.
                        self.assertNotIn("test-timeout", inputs[setting])
                    else:
                        self.assertEqual(inputs[setting]["test-timeout"], {"multiplier": factor})
            self.assertEqual(len({keys[settings[0]] for settings in groups.values()}), len(groups), keys)
            # The key follows the environment the tests actually receive.
            with mock.patch.dict(os.environ, {}, clear=True):
                self.assertEqual(gate.tree_key(root, root, child_env={name: "3"}), keys["3"])

    def test_run_prints_and_records_the_multiplier(self):
        name = gate.TIMEOUT_MULTIPLIER_ENV
        for setting in (None, "3", "1"):
            with self.subTest(setting=setting), tempfile.TemporaryDirectory() as temporary, \
                    mock.patch.object(gate, "callback_fixture_identity", return_value=None), \
                    mock.patch.object(gate, "transfer_fixture_identity", return_value=None), \
                    mock.patch.dict(os.environ, {} if setting is None else {name: setting}):
                root = Path(temporary)
                args = make_args(root)
                harness = PlannedRunHarness(root, [([event("ok", "alpha::one$passes")], 0)
                                                   for _ in gate.split_plans(args.plan)])
                self.assertEqual(harness.execute(args), 0)
                description = gate.timeout_description({} if setting is None else {name: setting})
                self.assertIn(f"[{args.label}] {description}", harness.output_lines)
                record_dir = root / "cache" / KEY / "changed" / gate.plan_key(gate.split_plans(args.plan))
                attempt = latest_attempt(record_dir)
                summary = (attempt / "summary.txt").read_text()
                self.assertTrue(summary.endswith(f"; {description}\n"), summary)
                self.assertIn(summary.rstrip("\n"), harness.output_lines)
                self.assertEqual(json.loads((attempt / "run.json").read_text())["test_timeout_multiplier"], setting)
                self.assertEqual({env.get(name) for env in harness.run_environments}, {setting})



OLD = "0" * 16
NEW = "1" * 16


class StaleExecutableTests(unittest.TestCase):
    """A gate keeps only the newest build of each listed test executable."""

    def gate_root(self, root):
        owner = hashlib.sha256(os.fsencode((root / "intentd").resolve())).hexdigest()
        return root / "target" / "intent-gates" / owner

    def output_args(self, gate_root, build_root=None):
        build = json.dumps(str(build_root or gate_root))
        return ["--target-dir", str(gate_root), "--config", f"build.build-dir={build}"]

    def unit(self, profile, package, name, digest, kind="test-integration-test", body=b"x" * 64):
        deps = profile / "deps"
        deps.mkdir(parents=True, exist_ok=True)
        (profile / ".cargo-lock").touch()
        fingerprint = profile / ".fingerprint" / f"{package}-{digest}"
        fingerprint.mkdir(parents=True, exist_ok=True)
        target = name.replace("_", "-") if kind == "bin" else name
        (fingerprint / f"{kind}-{target}").write_text("0")
        (fingerprint / f"{kind}-{target}.json").write_text("{}")
        (fingerprint / f"dep-{kind}-{target}").write_text("")
        executable = deps / f"{name}-{digest}"
        executable.write_bytes(body)
        executable.chmod(0o755)
        (deps / f"{name}-{digest}.d").write_text(f"{executable}: src/lib.rs\n")
        return executable

    def listing(self, *paths):
        suites = {}
        for path in paths:
            name = path.name.rsplit("-", 1)[0]
            suites[f"alpha::{name}"] = {
                "package-name": "alpha", "binary-name": name, "binary-id": f"alpha::{name}",
                "kind": "test", "binary-path": str(path), "testcases": {},
            }
        return json.dumps({"rust-suites": suites})

    def prune(self, output_args, *paths, open_paths=frozenset()):
        out = io.StringIO()
        with mock.patch.object(gate, "open_paths", return_value=set(map(str, open_paths))), \
                contextlib.redirect_stdout(out):
            freed = gate.prune_stale_executables(output_args, [self.listing(*paths)], None, "gate")
        return freed, out.getvalue()

    def test_superseded_test_executables_and_companions_are_removed(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            gate_root = self.gate_root(root)
            profile = gate_root / "debug"
            stale = self.unit(profile, "alpha", "one", OLD)
            (stale.parent / f"one-{OLD}.dwp").write_text("dwarf")
            (stale.parent / f"one-{OLD}.dSYM" / "Contents").mkdir(parents=True)
            current = self.unit(profile, "alpha", "one", NEW)
            unlisted = self.unit(profile, "alpha", "other", "3" * 16)
            freed, output = self.prune(self.output_args(gate_root), current)
            self.assertFalse(stale.exists())
            for suffix in (".d", ".dwp", ".dSYM"):
                self.assertFalse((stale.parent / f"one-{OLD}{suffix}").exists(), suffix)
            self.assertTrue(current.exists())
            self.assertTrue((current.parent / f"one-{NEW}.d").exists())
            self.assertTrue(unlisted.exists())
            self.assertEqual(freed, 64 + len(f"{stale}: src/lib.rs\n") + len("dwarf"))
            self.assertIn("removed 1 superseded test executable", output)

    def test_separate_build_dir_is_pruned_inside_its_owned_child(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            gate_root = self.gate_root(root)
            build_root = root / "build" / "intent-gates" / gate_root.name
            stale = self.unit(build_root / "debug", "alpha", "one", OLD)
            current = self.unit(build_root / "debug", "alpha", "one", NEW)
            gate_root.mkdir(parents=True)
            self.prune(self.output_args(gate_root, build_root), current)
            self.assertFalse(stale.exists())
            self.assertTrue(current.exists())

    def test_non_test_units_with_the_same_name_are_kept(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            profile = self.gate_root(root) / "debug"
            real_binary = self.unit(profile, "alpha", "two_bin", OLD, kind="bin")
            unknown = profile / "deps" / f"two_bin-{'2' * 16}"
            unknown.write_bytes(b"no fingerprint")
            current = self.unit(profile, "alpha", "two_bin", NEW, kind="test-bin")
            self.prune(self.output_args(self.gate_root(root)), current)
            self.assertTrue(real_binary.exists())
            self.assertTrue(unknown.exists())

    def test_hardlinked_or_open_stale_executables_are_kept(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            profile = self.gate_root(root) / "debug"
            linked = self.unit(profile, "alpha", "one", OLD)
            os.link(linked, profile / "one-copy")
            running = self.unit(profile, "alpha", "two", OLD)
            current = [self.unit(profile, "alpha", "one", NEW), self.unit(profile, "alpha", "two", NEW)]
            self.prune(self.output_args(self.gate_root(root)), *current, open_paths={running})
            self.assertTrue(linked.exists())
            self.assertTrue(running.exists())

    @unittest.skipUnless(Path("/proc/self/fd").is_dir(), "needs /proc")
    def test_proc_scan_sees_files_this_process_has_open(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "held"
            path.write_text("x")
            with path.open() as handle:
                self.assertIn(str(path.resolve()), gate.open_paths([path]))
            del handle

    def test_nothing_is_removed_when_open_files_cannot_be_checked(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            profile = self.gate_root(root) / "debug"
            stale = self.unit(profile, "alpha", "one", OLD)
            current = self.unit(profile, "alpha", "one", NEW)
            out = io.StringIO()
            with mock.patch.object(gate, "open_paths", return_value=None), contextlib.redirect_stdout(out):
                self.assertEqual(gate.prune_stale_executables(
                    self.output_args(self.gate_root(root)), [self.listing(current)], None, "gate"), 0)
            self.assertTrue(stale.exists())
            self.assertIn("cannot check which files are open", out.getvalue())

    def test_held_cargo_lock_or_another_gate_skips_pruning(self):
        import fcntl
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            gate_root = self.gate_root(root)
            profile = gate_root / "debug"
            stale = self.unit(profile, "alpha", "one", OLD)
            current = self.unit(profile, "alpha", "one", NEW)
            with (profile / ".cargo-lock").open("a") as cargo_lock:
                fcntl.flock(cargo_lock, fcntl.LOCK_EX)
                _, output = self.prune(self.output_args(gate_root), current)
            self.assertTrue(stale.exists())
            self.assertIn("Cargo build lock", output)
            other_gate = gate.acquire_gate_lock(self.output_args(gate_root))
            try:
                _, output = self.prune(self.output_args(gate_root), current)
            finally:
                os.close(other_gate)
            self.assertTrue(stale.exists())
            self.assertIn("another gate", output)
            self.prune(self.output_args(gate_root), current)
            self.assertFalse(stale.exists())

    def test_executables_outside_the_owned_gate_folder_are_never_touched(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            normal = root / "target" / "debug"
            stale = self.unit(normal, "alpha", "one", OLD)
            current = self.unit(normal, "alpha", "one", NEW)
            gate_root = self.gate_root(root)
            gate_root.mkdir(parents=True)
            self.assertEqual(self.prune(self.output_args(gate_root), current)[0], 0)
            self.assertEqual(self.prune(self.output_args(root / "target"), current)[0], 0)
            self.assertEqual(self.prune([], current)[0], 0)
            self.assertTrue(stale.exists())

    def gate_run(self, root, plan, setup=None, pruning=None):
        harness = PlannedRunHarness(root, [([event("ok", "alpha::one$passes")], 0)])
        profile = self.gate_root(root) / "debug"
        oldest = self.unit(profile, "alpha", "one", OLD)
        previous = self.unit(profile, "alpha", "one", "2" * 16)
        os.utime(oldest, (1, 1))
        current = self.unit(profile, "alpha", "one", NEW)
        listing = json.loads(LISTING)
        listing["rust-suites"]["alpha::one"].update(kind="test", **{"binary-path": str(current)})
        listing["rust-suites"]["alpha::one"]["testcases"] = {"passes": {}}
        harness.listing = json.dumps(listing)
        args = make_args(root, plan=plan, label=gate.DEFAULT_LABEL) if plan is None else make_args(root, plan=plan)
        stderr = io.StringIO()
        with mock.patch.object(gate, "transfer_fixture_identity", return_value=None), \
                mock.patch.object(gate, "callback_fixture_identity", return_value=None), \
                mock.patch.object(gate, "open_paths", return_value=set()), \
                contextlib.ExitStack() as stack, contextlib.redirect_stderr(stderr):
            if pruning is not None:
                stack.enter_context(mock.patch.object(gate, "prune_stale_executables", side_effect=pruning))
            if setup is not None:
                stack.enter_context(setup)
            status = harness.execute(args)
        return status, harness, stderr.getvalue(), (oldest, previous, current)

    def test_whole_workspace_gate_run_removes_every_stale_copy(self):
        with tempfile.TemporaryDirectory() as temporary:
            status, harness, _, (oldest, previous, current) = self.gate_run(Path(temporary), None)
            self.assertEqual(status, 0)
            self.assertFalse(oldest.exists())
            self.assertFalse(previous.exists())
            self.assertTrue(current.exists())
            self.assertFalse(any("ERROR" in line for line in harness.output_lines), harness.output_lines)

    def test_package_scoped_gate_run_keeps_the_newest_other_build(self):
        # -p selections resolve features differently from --workspace, so the
        # full suite's build of the same target must survive a test-changed run.
        with tempfile.TemporaryDirectory() as temporary:
            status, _, _, (oldest, previous, current) = self.gate_run(Path(temporary), ["-p alpha --test one"])
            self.assertEqual(status, 0)
            self.assertFalse(oldest.exists())
            self.assertTrue(previous.exists())
            self.assertTrue(current.exists())
        self.assertTrue(gate.whole_workspace([["--workspace", "-E", "test(x)"]]))
        self.assertFalse(gate.whole_workspace([["--workspace", "-p", "alpha"]]))
        self.assertFalse(gate.whole_workspace([["--workspace"], ["--package=alpha", "--workspace"]]))
        # Extra features build other executables: keep the default build's copies.
        for selection in (["--workspace", "--features", "a/b", "-E", "all()"],
                          ["--workspace", "--features=a/b"], ["--workspace", "-F", "a/b"],
                          ["--workspace", "--all-features"]):
            with self.subTest(selection=selection):
                self.assertFalse(gate.whole_workspace([selection]))

    def test_pruning_failure_or_interrupt_never_changes_the_recorded_run(self):
        for failure in (RuntimeError("symlink loop"), KeyboardInterrupt(), gate.Terminated("SIGTERM")):
            with self.subTest(failure=type(failure).__name__), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                status, harness, stderr, (oldest, _, _) = self.gate_run(root, None, pruning=failure)
                self.assertEqual(status, 0)
                self.assertTrue(oldest.exists())
                self.assertIn("stale executables kept", stderr)
                self.assertTrue(any(line.startswith(f"[{gate.DEFAULT_LABEL}] record: ") for line in harness.output_lines))
                attempt = latest_attempt(root / "cache" / KEY)
                receipt = json.loads((attempt / "run.json").read_text())
                self.assertEqual(receipt["exit_code"], 0)
                self.assertIsNotNone(receipt["finished_at"])
                self.assertTrue((root / "cache" / KEY / "complete").is_file())

    def test_unusable_gate_folder_means_no_lock_and_no_pruning(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            blocker = root / "target" / "intent-gates"
            blocker.parent.mkdir(parents=True)
            blocker.write_text("not a directory")
            self.assertIsNone(gate.acquire_gate_lock(self.output_args(blocker / ("a" * 64))))
            failing = mock.patch.object(gate, "acquire_gate_lock", return_value=None)
            (root / "elsewhere").mkdir()
            status, _, _, (oldest, previous, _) = self.gate_run(root / "elsewhere", None, setup=failing)
            self.assertEqual(status, 0)
            self.assertTrue(oldest.exists())
            self.assertTrue(previous.exists())


class PostgresReportTests(unittest.TestCase):
    """A Postgres run that never ran its Postgres tests must say so (intentd#4594)."""

    IDENTITIES = {
        "executed-passed": [["intentd-server::replica_two_process_e2e", "router_takeover::takes_over"],
                            ["intent-store", "postgres::lease::claims"],
                            ["intent-store::postgres_backend_lint", "lint"],
                            ["intent-core", "postgres::not_the_store"],
                            ["intent-repo-engine::postgres_engine", "repo_engine_round_trip_against_real_postgres"]],
        "resumed-passed": [["intent-store::postgres_backend", "parity::notes"]],
        "failed": [["intentd-router::routing", "routes"],
                   ["intentd-repos::postgres_e2e", "repos_round_trip"]],
        "ignored": [["intent-accounts::sign_in", "slow"]],
        "unfinished": [["intent-store::postgres_neki", "branches"]],
    }

    def test_counts_the_gated_tests_and_those_that_ran_against_postgres(self):
        cases = (({gate.POSTGRES_URL_ENV: "postgres://scratch"}, {"on": True, "need": 8, "ran": 5},
                  "[test-select] postgres: on (8 tests need it, 5 ran)"),
                 ({gate.POSTGRES_URL_ENV: ""}, {"on": False, "need": 8, "ran": 0},
                  "[test-select] postgres: off (8 tests need it, 0 ran)"),
                 ({}, {"on": False, "need": 8, "ran": 0},
                  "[test-select] postgres: off (8 tests need it, 0 ran)"))
        for env, expected, line in cases:
            with self.subTest(env=env):
                report = gate.postgres_report(self.IDENTITIES, env)
                self.assertEqual(report, expected)
                self.assertEqual(gate.postgres_line("test-select", report), line)


if __name__ == "__main__":
    unittest.main()
