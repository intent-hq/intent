"""Real root/component launchers with fake Cargo children; no Rust build needed.

The component must be initialized for integration cases. The shell-tests CI job
runs this file directly (and requires the component); test-scripts can still run
in a submodule-free checkout, and PR python-tests checks intentd out and requires
it when a file these cases read changes (scripts/intentd_checkout.py).
"""
import json
import os
import re
import shlex
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
import unittest.mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import rust_test_policy_manifest  # noqa: E402
from intentd_checkout import skip_unless_intentd  # noqa: E402
from make_fixture_env import fixture_env  # noqa: E402
from postgres_clippy_crates import (  # noqa: E402
    add_makefile_postgres_clippy_crate,
    extract_makefile_clippy_passes,
)

COMPONENT = ROOT / "packages/intentd"
POLICY = "INTENTD_ASSERT_BOUND_CALLER"
TIMEOUT = "INTENTD_TEST_TIMEOUT_MULTIPLIER"
# make clippy: the workspace pass, then intentd with repository-test-fixtures.
WORKSPACE_CLIPPY_CALLS = 2


@skip_unless_intentd("scripts/with-test-policy.sh", "initialize intentd for real launcher integration")
class RustTestPolicyTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="policy gate's ")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name) / "mono"
        self.component = self.root / "packages/intentd"
        self.bin = Path(temporary.name) / "bin"
        self.bin.mkdir()
        self.log = Path(temporary.name) / "commands.jsonl"
        self.cache = Path(temporary.name) / "gate records"
        self.fixture = Path(temporary.name) / "callback fixture"
        self.fixture.mkdir()
        (self.fixture / "valid").touch()
        # These tests model a local run: no caller or CI runner setting reaches
        # the launchers (intent#8303 failed only in the merge queue, where
        # GITHUB_ACTIONS=true changed a launcher's stderr handling).
        self.env = fixture_env()
        self.env.update(PATH=str(self.bin) + os.pathsep + os.environ["PATH"],
                        HOME=temporary.name, POLICY_LOG=str(self.log),
                        GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1",
                        GIT_AUTHOR_NAME="test", GIT_AUTHOR_EMAIL="test@example.invalid",
                        GIT_COMMITTER_NAME="test", GIT_COMMITTER_EMAIL="test@example.invalid",
                        INTENT_ACP_CALLBACK_ADAPTER_FIXTURE=str(self.fixture),
                        INTENTD_TEST_TIMEOUT_MULTIPLIER="7", RUSTFLAGS="--cfg caller",
                        # HERMETIC defaults from the host (Linux + working bwrap):
                        # pin the unwrapped mode so every host runs the same argv.
                        HERMETIC="0")
        (self.component / "scripts").mkdir(parents=True)
        (self.root / "scripts").mkdir()
        # Derived, not hand-kept: every monorepo helper the test/gate recipes
        # reach (rust_test_policy_manifest.monorepo_files), so a new one such as
        # intent#10698's source_lint_selection.py is copied as it lands. Copied
        # before the stubs below so they win.
        for relative in rust_test_policy_manifest.monorepo_files(ROOT):
            source, target = ROOT / relative, self.root / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            if source.is_dir():
                shutil.copytree(source, target, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
            else:
                shutil.copy(source, target)
        # Keep real check/gate recipes through recursive make. Only unrelated
        # contract and shell checks are stubs; make -o does not propagate.
        (self.root / "packages/cloudlands-fe/.git").mkdir(parents=True)
        shell_check = self.root / "scripts/lint-fixed-sleeps.sh"
        shell_check.write_text('#!/bin/sh\nexit 0\n')
        shell_check.chmod(0o755)
        node = self.bin / "node"
        node.write_text('#!/bin/sh\nexit 0\n')
        node.chmod(0o755)
        self.fixtures = self.root / "docs/protocol/fixtures/transfer-selection"
        shutil.copytree(ROOT / "docs/protocol/fixtures/transfer-selection", self.fixtures)
        shutil.copy(ROOT / "scripts/check-transfer-selection-contract.mjs", self.root / "scripts")
        # Other make contract checks are synthetic; this checker is always real.
        (self.bin / "node").write_text(
            '#!/bin/sh\ncase "$1" in *check-transfer-selection-contract.mjs) exec '
            + shlex.quote(shutil.which("node")) + ' "$@";; esac\n')
        shutil.copy(ROOT / "Makefile", self.root)
        shutil.copy(COMPONENT / "Makefile", self.component)
        # Derived, not hand-kept: the launchers and every intentd script they
        # reference (scripts/rust_test_policy_manifest.py), so a new helper
        # such as intentd#2896's ci-killed-rustc-retry.sh is copied as it lands.
        for relative in rust_test_policy_manifest.component_files(COMPONENT, ROOT):
            if relative != "Makefile":
                shutil.copy(COMPONENT / relative, self.component / relative)
        # Isolate policy/wrapper behavior from the Linux-only fixture payload.
        # Canonical inventory validation is exercised in CallbackValidatorTests.
        (self.component / "scripts/prepare-acp-callback-fixture.py").write_text('''
import os
from pathlib import Path
DEFAULT_DESCRIPTOR = Path(__file__)
class InvalidFixture(Exception):
    pass
def platform_check():
    # Mirror the component: host NODE_OPTIONS injection is refused.
    if os.environ.get("NODE_OPTIONS"):
        raise InvalidFixture("NODE_OPTIONS injection is not supported")
def configuration(path):
    return {"manifest": {"sha256": "verified"}}, {}
def validate_fixture(root, descriptor, manifest):
    if not (root / "valid").is_file():
        raise InvalidFixture("invalid synthetic fixture")
def environment(work):
    return {}
def node_tool(descriptor, work, env):
    return Path(__file__)
def digest(path):
    return "verified"
def main():
    import json, sys
    args = sys.argv[1:]
    log = os.environ.get("PREPARE_LOG")
    if log:
        with open(log, "a") as handle:
            handle.write(json.dumps({"args": args, "node_options": os.environ.get("NODE_OPTIONS")}) + "\\n")
    try:
        if args[:1] != ["--offline"] or args[1:2] != ["--cache-dir"] or len(args) != 3:
            raise InvalidFixture("synthetic prepare supports only --offline --cache-dir DIR")
        platform_check()
        ready = Path(args[2]) / "callback-fixture-v1-linux-x64-verified" / "fixture"
        if not ready.is_dir():
            raise InvalidFixture("verified fixture cache missing; supply --bundle or --build-from-source")
        validate_fixture(ready, None, None)
    except InvalidFixture as error:
        print(f"callback fixture: {error}", file=sys.stderr)
        return 1
    print(ready.resolve())
    return 0
if __name__ == "__main__":
    raise SystemExit(main())
''')
        for name, content in {
            "Cargo.toml": '[workspace]\n', "Cargo.lock": "lock\n",
            "rust-toolchain.toml": "toolchain\n", ".config/nextest.toml": "",
            "crates/alpha/Cargo.toml": '[package]\nname="alpha"\n',
            "crates/alpha/src/lib.rs": "", "crates/alpha/tests/one.rs": "",
            # A file that a mistakenly unquoted source-lint glob would expand.
            "accidental_lint": "",
        }.items():
            path = self.component / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content)
        self.git(self.component, "init", "-q")
        self.git(self.component, "add", "-A")
        self.git(self.component, "commit", "-qm", "base")
        self.git(self.component, "update-ref", "refs/remotes/origin/main", "HEAD")
        (self.root / ".gitmodules").write_text(
            '[submodule "packages/intentd"]\npath = packages/intentd\nurl = https://example.invalid/intentd\n')
        self.git(self.root, "init", "-q")
        self.git(self.root, "-c", "advice.addEmbeddedRepo=false", "add", "-A")
        self.git(self.root, "commit", "-qm", "base")
        (self.component / "crates/alpha/tests/one.rs").write_text("// changed\n")
        cargo = self.bin / "cargo"
        cargo.write_text(f"#!{sys.executable} -S\n" + r'''
import json, os, sys
args = sys.argv[1:]
is_test = args[:1] == ['test'] or args[:2] == ['nextest', 'run'] or (args[:1] == ['llvm-cov'] and 'nextest' in args)
with open(os.environ['POLICY_LOG'], 'a') as log:
    log.write(json.dumps({'args': args, 'cwd': os.getcwd(), 'policy': os.environ.get('INTENTD_ASSERT_BOUND_CALLER'),
                         'fixture': os.environ.get('INTENT_ACP_CALLBACK_ADAPTER_FIXTURE'),
                         'timeout': os.environ.get('INTENTD_TEST_TIMEOUT_MULTIPLIER'),
                         'incremental': os.environ.get('CARGO_INCREMENTAL'),
                         'rustflags': os.environ.get('RUSTFLAGS'), 'test': is_test,
                         'transfer_fixture': os.environ.get('TRANSFER_SELECTION_FIXTURE_ROOT'),
                         'stdin': sys.stdin.read() if is_test else None}) + '\n')
if args[:1] == ['metadata']:
    print(json.dumps({'target_directory': os.path.join(os.getcwd(), 'target')}))
elif args[:2] == ['nextest', 'list']:
    print(json.dumps({'rust-suites': {'alpha::one': {'package-name': 'alpha', 'binary-name': 'one',
          'binary-id': 'alpha::one', 'testcases': {'passes': {}}}}}))
elif args[:2] == ['nextest', 'run']:
    print(json.dumps({'type': 'test', 'event': 'ok', 'name': 'alpha::one$passes'}))
elif args[:2] == ['shear', '--version']:
    version = os.environ.get('SHEAR_STUB_VERSION', '1.14.0')
    if not version:
        sys.exit(101)
    print('Version: ' + version)
elif '--version' in args or args == ['-V']:
    print('stub 1.0')
if is_test:
    if os.environ.get('TEST_STDERR'): print(os.environ['TEST_STDERR'], file=sys.stderr)
    sys.exit(int(os.environ.get('TEST_EXIT', '0')))
''')
        cargo.chmod(0o755)
        for name in ("cargo-nextest", "cargo-llvm-cov", "rustc", "rustup"):
            path = self.bin / name
            path.write_text('#!/bin/sh\necho "stub 1.0 llvm-tools"\n')
            path.chmod(0o755)
        # Avoid host Python startup instrumentation in every real runner child.
        path = self.bin / "python3"
        path.write_text(f'#!/bin/sh\nexec "{sys.executable}" -S -B "$@"\n')
        path.chmod(0o755)

    def clippy_postgres_passes(self):
        return extract_makefile_clippy_passes((self.root / "Makefile").read_text())

    def git(self, cwd, *args):
        subprocess.run(["git", *args], cwd=cwd, env=self.env, check=True,
                       capture_output=True, text=True, timeout=10)

    def make(self, target, *, policy=None, override=None, forwarded=False, compact=False,
             extra=(), input="", env=None):
        self.log.unlink(missing_ok=True)
        child_env = {**self.env, **(env or {})}
        if policy is not None:
            child_env[POLICY] = policy
        args = ["make", "--no-print-directory", target, f"CARGO_BIN_DIR={self.bin}",
                "RUSTUP_CARGO=", f"GATE_CACHE_DIR={self.cache}", "BUILD_JOBS=2", "TEST_THREADS=1",
                f"COMPACT={int(compact)}", *extra]
        if override is not None:
            args.append(f"{POLICY}={override}")
        result = subprocess.run(args, cwd=self.component if forwarded else self.root,
                                env=child_env, capture_output=True, text=True, input=input, timeout=20)
        calls = [json.loads(line) for line in self.log.read_text().splitlines()] if self.log.exists() else []
        return result, calls

    def assert_policy(self, calls, *, inherited=None, compact=False, fixture=None):
        tests = [call for call in calls if call['test']]
        self.assertTrue(tests, calls)
        for call in tests:
            self.assertEqual(call['policy'], '1', call)
            self.assertEqual(call['fixture'], str(self.fixture) if fixture is None else fixture, call)
            self.assertEqual(call['rustflags'], '--cfg caller', call)
            coverage = call['args'][0] == 'llvm-cov'
            self.assertEqual(call['timeout'], '3' if coverage else '7', call)
            self.assertEqual(call['incremental'], '0' if compact else None, call)
            if call['args'][0] == 'test':
                self.assertEqual(call['args'][call['args'].index('--test') + 1], '*_lint', call)
        # Compilation, formatting and coverage maintenance are production-like
        # children outside the test boundary. They must keep the caller's env.
        for call in calls:
            if call['args'][0] in {'clippy', 'fmt', 'build', 'run'} or call['args'][:2] in (
                    ['llvm-cov', 'clean'], ['llvm-cov', 'report']):
                self.assertEqual(call['policy'], inherited, call)
                self.assertEqual(call['timeout'], '7', call)

    def test_all_root_routes_and_forwarding_enforce_policy(self):
        routes = [(target, False) for target in (
            'test', 'test-intentd', 'test-changed', 'gate', 'lint-sources', 'check',
            'coverage-changed', 'coverage-e2e', 'coverage-all', 'lint-repo-slug',
            'lint-event-types', 'lint-fixed-sleeps', 'lint-raw-child')]
        routes += [(target, True) for target in (
            'test', 'test-changed', 'gate', 'lint-sources', 'check', 'coverage-changed')]
        for target, forwarded in routes:
            for policy in (None, '1', '', '0', 'false'):
                with self.subTest(target=target, forwarded=forwarded, policy=policy):
                    result, calls = self.make(target, policy=policy, forwarded=forwarded)
                    self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                    self.assert_policy(calls, inherited=policy)
            with self.subTest(target=target, forwarded=forwarded, command_line=True):
                result, calls = self.make(target, policy='1', override='0', forwarded=forwarded)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assert_policy(calls, inherited='0')

    def test_select_route_enforces_policy_compact_fixtures_and_resumes(self):
        expression = "test(/^pass(es)?$/) | test(=it's)"
        for compact in (False, True):
            for policy in (None, '0', 'false'):
                with self.subTest(compact=compact, policy=policy):
                    shutil.rmtree(self.cache, ignore_errors=True)
                    result, calls = self.make('test-select', policy=policy, compact=compact,
                                              extra=(f'E={expression}',))
                    self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                    self.assert_policy(calls, inherited=policy, compact=compact)
                    runs = [c['args'] for c in calls if c['args'][:2] == ['nextest', 'run']]
                    self.assertEqual([run[2:5] for run in runs], [['--workspace', '-E', expression]])
                    self.assertTrue(all(c['transfer_fixture'] for c in calls if c['test']), calls)
                    self.assertIn('[test-select] record:', result.stdout)
                    result, calls = self.make('test-select', policy=policy, compact=compact,
                                              extra=(f'E={expression}', 'RESUME=1'))
                    self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                    self.assertIn('resumed: skipped 1 tests', result.stdout)
                    self.assertFalse(any(c['test'] for c in calls))

    def test_local_test_routes_default_timeout_multiplier_to_three(self):
        """Fixed test budgets time out on busy shared hosts, so the local test
        routes stretch them 3x like coverage CI unless the caller chose a value
        (environment or make command line, including 1 and empty)."""
        self.env.pop(TIMEOUT, None)
        routes = [(target, False) for target in ('test', 'test-intentd', 'test-changed', 'test-select', 'gate')]
        routes += [(target, True) for target in ('test', 'test-changed', 'test-select', 'gate')]
        settings = ((None, None, '3'), ('1', None, '1'), ('', None, ''), (None, '1', '1'), ('5', '2', '2'))
        for target, forwarded in routes:
            selection = ('E=test(/passes/)',) if target == 'test-select' else ()
            for inherited, command_line, expected in settings:
                with self.subTest(target=target, forwarded=forwarded, inherited=inherited,
                                  command_line=command_line):
                    shutil.rmtree(self.cache, ignore_errors=True)
                    env = {} if inherited is None else {TIMEOUT: inherited}
                    extra = selection + (() if command_line is None else (f'{TIMEOUT}={command_line}',))
                    result, calls = self.make(target, forwarded=forwarded, extra=extra, env=env)
                    self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                    # gate's check phase runs the source lints (`cargo test --test
                    # '*_lint'`); like compilation, it keeps the caller's environment.
                    lints = [call for call in calls if call['args'][:1] == ['test']]
                    tests = [call for call in calls if call['test'] and call not in lints]
                    self.assertTrue(tests, calls)
                    self.assertEqual({call['timeout'] for call in tests}, {expected}, tests)
                    if command_line is None:
                        for call in calls:
                            if call in lints or call['args'][0] in {'clippy', 'fmt', 'build'}:
                                self.assertEqual(call['timeout'], inherited, call)
        (self.component / 'Cargo.lock').write_text('changed lock\n')
        for forwarded in (False, True):
            with self.subTest(fallback=True, forwarded=forwarded):
                result, calls = self.make('test-changed', forwarded=forwarded)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertIn("falling back to the full 'make test'", result.stdout)
                tests = [call for call in calls if call['test']]
                self.assertTrue(any(c['args'][:3] == ['nextest', 'run', '--workspace'] for c in tests), calls)
                self.assertEqual({call['timeout'] for call in tests}, {'3'}, tests)

    def test_resume_never_mixes_timeout_multipliers(self):
        self.env.pop(TIMEOUT, None)
        for target in ('test', 'test-changed', 'test-select'):
            selection = ('E=test(/passes/)',) if target == 'test-select' else ()
            with self.subTest(target=target):
                shutil.rmtree(self.cache, ignore_errors=True)
                result, calls = self.make(target, extra=selection)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertIn(f'test time limits x3 ({TIMEOUT}=3)', result.stdout)
                # A pass at the 3x default is not evidence for the strict budgets.
                result, calls = self.make(target, extra=selection + ('RESUME=1', f'{TIMEOUT}=1'))
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertIn(f'test time limits x1 ({TIMEOUT}=1)', result.stdout)
                self.assertNotIn('resumed: skipped', result.stdout)
                self.assertEqual({c['timeout'] for c in calls if c['test']}, {'1'})
                # Each multiplier still resumes its own passes.
                for setting in ((), (f'{TIMEOUT}=1',)):
                    result, calls = self.make(target, extra=selection + ('RESUME=1',) + setting)
                    self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                    self.assertIn('resumed: skipped 1 tests', result.stdout)
                    self.assertFalse(any(c['test'] for c in calls))

    def test_recursive_fallback_compact_and_make_override(self):
        (self.component / 'Cargo.lock').write_text('changed lock\n')
        for forwarded in (False, True):
            for compact in (False, True):
                with self.subTest(forwarded=forwarded, compact=compact):
                    result, calls = self.make('test-changed', policy='false', override='0',
                                              forwarded=forwarded, compact=compact)
                    self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                    self.assertIn("falling back to the full 'make test'", result.stdout)
                    self.assert_policy(calls, inherited='0', compact=compact)
                    self.assertTrue(any(c['args'][:3] == ['nextest', 'run', '--workspace'] for c in calls))

    def test_compact_gate_stdin_stderr_and_exit(self):
        for target in ('test', 'lint-sources', 'test-changed', 'coverage-changed', 'coverage-e2e', 'coverage-all'):
            with self.subTest(target=target):
                result, calls = self.make(target, policy='0', compact=not target.startswith('coverage'),
                                          input="input with 'quotes'\n", env={'TEST_STDERR': 'child diagnostic', 'TEST_EXIT': '37'})
                self.assertNotEqual(result.returncode, 0)
                self.assertIn('Error 37', result.stderr)
                self.assertIn('child diagnostic', result.stderr)
                self.assert_policy(calls, inherited='0', compact=not target.startswith('coverage'))
                self.assertEqual([c['stdin'] for c in calls if c['test']], ["input with 'quotes'\n"])
        result, calls = self.make('gate', override='false', compact=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assert_policy(calls, inherited='false', compact=True)

    def test_direct_records_cannot_credit_canonical_armed_verification(self):
        for target in ('test', 'test-changed'):
            for policy in (None, '', '0', 'false', '1'):
                with self.subTest(target=target, policy=policy):
                    shutil.rmtree(self.cache, ignore_errors=True)
                    self.log.unlink(missing_ok=True)
                    env = self.env.copy()
                    if policy is not None:
                        env[POLICY] = policy
                    args = [str(self.bin / 'python3'), 'scripts/resumable_nextest.py',
                            '--repo-root', str(self.root), '--intentd-dir', 'packages/intentd',
                            '--cache-dir', str(self.cache), '--build-jobs', '2', '--test-threads', '1']
                    if target == 'test-changed':
                        args += ['--plan', '-p alpha --test one', '--base', 'origin/main',
                                 '--label', 'test-changed']
                    direct = subprocess.run(args, cwd=self.root, env=env, input='',
                                            capture_output=True, text=True, timeout=20)
                    self.assertEqual(direct.returncode, 0, direct.stdout + direct.stderr)
                    calls = [json.loads(line) for line in self.log.read_text().splitlines()]
                    self.assertEqual([c['policy'] for c in calls if c['test']], [policy])
                    result, calls = self.make(target, override='0', extra=('RESUME=1',))
                    self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                    if policy == '1':
                        self.assertIn('resumed: skipped 1 tests', result.stdout)
                        self.assertFalse(any(c['test'] for c in calls))
                    else:
                        self.assert_policy(calls, inherited='0')
                        self.assertNotIn('resumed: skipped', result.stdout)
                    result, calls = self.make(target, override='false', extra=('RESUME=1',))
                    self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                    self.assertIn('resumed: skipped 1 tests', result.stdout)
                    self.assertFalse(any(c['test'] for c in calls))

    def test_non_test_child_after_gate_keeps_parent_policy(self):
        for value in (None, '0', 'false'):
            with self.subTest(policy=value):
                result, calls = self.make('check', policy=value)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assert_policy(calls, inherited=value)
                child_env = self.env.copy()
                if value is not None:
                    child_env[POLICY] = value
                subprocess.run([str(self.bin / 'cargo'), 'run', '--bin', 'intentd'],
                               env=child_env, cwd=self.component, check=True,
                               capture_output=True, text=True, timeout=10)
                production = json.loads(self.log.read_text().splitlines()[-1])
                self.assertEqual(production['policy'], value)
                self.assertFalse(production['test'])

    def test_canonical_resume_survives_disabling_inherited_values(self):
        for target in ('test', 'test-changed'):
            with self.subTest(target=target):
                result, calls = self.make(target, policy='0')
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assert_policy(calls, inherited='0')
                result, calls = self.make(target, policy='false', override='', extra=('RESUME=1',))
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertIn('resumed: skipped 1 tests', result.stdout)
                self.assertFalse(any(c['test'] for c in calls))

    def test_fixture_preflight_blocks_armed_resume_before_compilation(self):
        result, calls = self.make('test', policy='0')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assert_policy(calls, inherited='0')
        for target in ('test', 'gate'):
            with self.subTest(target=target, fixture='missing'):
                result, calls = self.make(target, override='0', extra=('RESUME=1',),
                                          env={'INTENT_ACP_CALLBACK_ADAPTER_FIXTURE': ''})
                self.assertNotEqual(result.returncode, 0)
                self.assertIn('callback fixture:', result.stderr)
                # make test checks tool availability before entering the runner;
                # no metadata, listing, compilation or test invocation may run.
                self.assertEqual([c['args'] for c in calls],
                                 [['nextest', '--version']] if target == 'test' else [])
                self.assertNotIn('resumed: skipped', result.stdout)
        (self.fixture / 'valid').unlink()
        result, calls = self.make('test', override='0', extra=('RESUME=1',))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('invalid synthetic fixture', result.stderr)
        self.assertEqual([c['args'] for c in calls], [['nextest', '--version']])
        self.assertNotIn('resumed: skipped', result.stdout)

    def cached_fixture(self):
        ready = (Path(self.env["HOME"]) / ".cache/intent/acp-callback-fixture"
                 / "callback-fixture-v1-linux-x64-verified" / "fixture")
        ready.mkdir(parents=True)
        (ready / "valid").touch()
        return ready.resolve()

    def change_callback_crate(self):
        path = self.component / "crates/intent-acp/src/lib.rs"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("// changed\n")

    def injected_node_options(self):
        # Like the host's Datadog preload: harmless for Node children that keep it.
        # NODE_OPTIONS splits on spaces, so keep this path out of the spaced HOME.
        directory = tempfile.TemporaryDirectory(prefix="dd-trace-")
        self.addCleanup(directory.cleanup)
        preload = Path(directory.name) / "init.js"
        preload.write_text("")
        return "--require " + str(preload)

    def test_verified_cache_is_prepared_offline_despite_node_options(self):
        ready = self.cached_fixture()
        self.change_callback_crate()
        prepare_log = Path(self.env["HOME"]) / "prepare.jsonl"
        env = {"INTENT_ACP_CALLBACK_ADAPTER_FIXTURE": "", "PREPARE_LOG": str(prepare_log),
               "NODE_OPTIONS": self.injected_node_options()}
        for target in ("test-changed", "test", "gate"):
            with self.subTest(target=target):
                prepare_log.unlink(missing_ok=True)
                result, calls = self.make(target, override="0", env=env)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertIn("prepared offline from verified cache", result.stderr)
                runs = [c for c in calls if c["args"][:2] == ["nextest", "run"]]
                self.assertTrue(runs, calls)
                # gate's source-lint tests need no fixture and inherit the unset value.
                for call in runs if target == "gate" else [c for c in calls if c["test"]]:
                    self.assertEqual(call["fixture"], str(ready), call)
                    self.assertEqual(call["policy"], "1", call)
                prepared = [json.loads(line) for line in prepare_log.read_text().splitlines()]
                self.assertTrue(prepared, result.stderr)
                for call in prepared:
                    self.assertEqual(call["args"][:2], ["--offline", "--cache-dir"], call)
                    self.assertIsNone(call["node_options"], call)

    def test_explicit_fixture_passes_preflight_despite_node_options(self):
        result, calls = self.make("test", override="0",
                                  env={"NODE_OPTIONS": self.injected_node_options()})
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assert_policy(calls, inherited="0")

    def test_missing_cache_build_failure_is_one_error_and_recipe_clears_node_options(self):
        self.change_callback_crate()
        env = {"INTENT_ACP_CALLBACK_ADAPTER_FIXTURE": "", "NODE_OPTIONS": self.injected_node_options()}
        for target in ("test-changed", "test"):
            with self.subTest(target=target):
                result, calls = self.make(target, override="0", env=env)
                self.assertNotEqual(result.returncode, 0)
                # The synthetic prepare script refuses --build-from-source.
                self.assertIn("could not be built from source", result.stderr)
                self.assertEqual(result.stderr.count("ERROR: callback fixture:"), 1, result.stderr)
                self.assertIn("env -u NODE_OPTIONS", result.stderr)
                self.assertIn("NODE_OPTIONS is set in this shell", result.stderr)
                self.assertNotIn("prepared offline", result.stderr)
                self.assertFalse(any(c["test"] for c in calls), calls)

    def test_mixed_gate_goals_preflight_before_cargo(self):
        for fixture in ('missing', 'invalid'):
            if fixture == 'invalid':
                (self.fixture / 'valid').unlink()
            env = {'INTENT_ACP_CALLBACK_ADAPTER_FIXTURE':
                   '' if fixture == 'missing' else str(self.fixture)}
            for forwarded in (False, True):
                for goals in (('gate', 'check'), ('check', 'gate')):
                    for parallel in ((), ('-j4',)):
                        with self.subTest(fixture=fixture, forwarded=forwarded,
                                          goals=goals, parallel=parallel):
                            result, calls = self.make(
                                goals[0], forwarded=forwarded, override='0',
                                extra=(goals[1], *parallel), env=env)
                            self.assertNotEqual(result.returncode, 0)
                            self.assertIn('callback fixture:', result.stderr)
                            self.assertEqual(calls, [], result.stdout + result.stderr)

    def test_standalone_check_remains_fixture_free(self):
        for forwarded in (False, True):
            with self.subTest(forwarded=forwarded):
                result, calls = self.make(
                    'check', forwarded=forwarded, override='0', extra=('-j4',),
                    env={'INTENT_ACP_CALLBACK_ADAPTER_FIXTURE': ''})
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assert_policy(calls, inherited='0', fixture='')

    def test_check_runs_cargo_shear_in_intentd_like_ci(self):
        """intentd CI's check job runs cargo shear --deny-warnings (unused
        dependencies and unlinked files, intentd#3021); make check runs the
        same command in the component, after a preflight that names
        make bootstrap-dev-host when cargo-shear is missing or too old."""
        for forwarded in (False, True):
            with self.subTest(forwarded=forwarded, version='ready'):
                result, calls = self.make('check', forwarded=forwarded)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                shear = [c for c in calls if c['args'] == ['shear', '--deny-warnings']]
                self.assertEqual(len(shear), 1, calls)
                self.assertEqual(Path(shear[0]['cwd']).resolve(), self.component.resolve())
                commands = [c['args'][0] for c in calls if c['args'][:1] != ['metadata']]
                self.assertLess(commands.index('shear'), commands.index('clippy'), commands)
        for version in ('', '1.7.2'):
            with self.subTest(version=version):
                result, calls = self.make('check', env={'SHEAR_STUB_VERSION': version})
                self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertIn('[missing]  cargo-shear >= 1.8.0', result.stderr)
                self.assertIn('run make bootstrap-dev-host', result.stderr)
                self.assertNotIn(['shear', '--deny-warnings'], [c['args'] for c in calls])
                self.assertNotIn('clippy', [c['args'][0] for c in calls])

    def test_check_lints_the_postgres_store_tests_like_store_postgres_ci(self):
        """The workspace Clippy builds intent-store without its postgres
        feature, so the Postgres store tests compile to empty binaries there;
        an unused doc comment on a parity_test! call passed make check and
        failed CI store-postgres (intentd#3672). intentd-server and
        intentd-router build only with that feature too: an orchestrator test
        stopped compiling and failed the queue after make check passed
        (intentd#3855), and intentd-router was missed locally during
        intentd#4501. intent-accounts joined them with its account API. make
        check runs every one of store-postgres-clippy's Clippy steps in the
        component."""
        passes = self.clippy_postgres_passes()
        self.assertEqual(passes[0].crate, 'intent-store', passes)
        for forwarded in (False, True):
            with self.subTest(forwarded=forwarded):
                result, calls = self.make('check', forwarded=forwarded)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                clippy = [c for c in calls if c['args'][:1] == ['clippy']]
                self.assertEqual(len(clippy), WORKSPACE_CLIPPY_CALLS + len(passes), calls)
                fixtures = clippy[1]['args']
                self.assertEqual(fixtures[:5], ['clippy', '-p', 'intentd', '--tests', '--features'], fixtures)
                self.assertEqual(fixtures[5], 'repository-test-fixtures', fixtures)
                self.assertEqual(fixtures[fixtures.index('--') + 1:], ['-D', 'warnings'])
                for idx, (call, expected) in enumerate(zip(clippy[2:], passes)):
                    args = call['args']
                    self.assertEqual(args[:3], ['clippy', '-p', expected.crate], args)
                    self.assertEqual('--no-default-features' in args, expected.no_default_features, args)
                    if expected.features:
                        self.assertIn('--features', args)
                        self.assertEqual(
                            tuple(sorted(args[args.index('--features') + 1].replace(',', ' ').split())),
                            expected.features,
                            args,
                        )
                    for target_flag in expected.targets:
                        self.assertIn(target_flag, args)
                    if idx > 0:
                        self.assertIn('--no-deps', args)
                    self.assertNotIn('--workspace', args)
                    self.assertEqual(args[args.index('--') + 1:], ['-D', 'warnings'])
                    self.assertEqual(Path(call['cwd']).resolve(), self.component.resolve())
        result, calls = self.make('clippy-postgres')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual([c['args'][:3] for c in calls if c['args'][:1] == ['clippy']],
                         [['clippy', '-p', p.crate] for p in passes])

    def test_check_follows_a_crate_added_to_clippy_postgres(self):
        """Adding a crate to the Makefile's clippy-postgres target needs no
        edit here: the expectations above come from the Makefile they run
        (intent#11783 had to edit literal counts and lists)."""
        makefile = self.root / 'Makefile'
        makefile.write_text(add_makefile_postgres_clippy_crate(makefile.read_text(), 'intent-fixture-extra'))
        passes = self.clippy_postgres_passes()
        self.assertEqual(passes[-1].crate, 'intent-fixture-extra', passes)
        self.test_check_lints_the_postgres_store_tests_like_store_postgres_ci()
        self.test_valid_mixed_gate_goals_preserve_policy_without_duplicate_checks()

    def test_valid_mixed_gate_goals_preserve_policy_without_duplicate_checks(self):
        for forwarded in (False, True):
            for goals in (('gate', 'check'), ('check', 'gate')):
                with self.subTest(forwarded=forwarded, goals=goals):
                    result, calls = self.make(goals[0], forwarded=forwarded,
                                              override='0', extra=(goals[1], '-j4'))
                    self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                    self.assert_policy(calls, inherited='0')
                    clippy = WORKSPACE_CLIPPY_CALLS + len(self.clippy_postgres_passes())
                    for command, count in (('fmt', 1), ('clippy', clippy), ('test', 1)):
                        self.assertEqual(sum(c['args'][0] == command for c in calls), count, calls)


@skip_unless_intentd("scripts/with-test-policy.sh", "initialize intentd for real launcher integration")
class RunnerEnvironmentTests(unittest.TestCase):
    """The queue failure of intent#8303, reproduced on any host: the routes
    behave as locally even when the caller runs on a CI runner."""
    git = RustTestPolicyTests.git
    make = RustTestPolicyTests.make
    assert_policy = RustTestPolicyTests.assert_policy

    def setUp(self):
        summary = tempfile.NamedTemporaryFile(prefix="step summary ", delete=False)
        summary.close()
        self.addCleanup(os.unlink, summary.name)
        runner = {"GITHUB_ACTIONS": "true", "CI": "true", "GITHUB_STEP_SUMMARY": summary.name,
                  "RUNNER_TEMP": tempfile.gettempdir(), "GITHUB_WORKSPACE": str(ROOT)}
        with unittest.mock.patch.dict(os.environ, runner):
            RustTestPolicyTests.setUp(self)
        self.summary = Path(summary.name)

    def test_coverage_routes_keep_child_stderr_under_a_ci_runner(self):
        for target in ("coverage-e2e", "coverage-all", "coverage-changed"):
            with self.subTest(target=target):
                result, calls = self.make(target, policy="0", input="stdin\n",
                                          env={"TEST_STDERR": "child diagnostic", "TEST_EXIT": "37"})
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("Error 37", result.stderr)
                self.assertIn("child diagnostic", result.stderr)
                self.assertNotIn("child diagnostic", result.stdout)
                self.assert_policy(calls, inherited="0")
        self.assertEqual(self.summary.read_text(), "")


class ManifestTests(unittest.TestCase):
    """The fake checkout's intentd copy list follows the launchers' references."""

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name) / "mono"
        self.component = self.root / "packages/intentd"
        self.files({
            "Makefile": "test-scripts:\n\tpython3 scripts/make-only.py\n",
            "scripts/with-test-policy.sh": 'exec "$@"\n',
            "scripts/changed-tests.sh": (
                'repo_root=$(cd "$(dirname "$0")/.." && pwd)\n'
                'retry=("$BASH" "$repo_root/scripts/new-helper.sh")\n'
                '# Prose mentions such as scripts/commented.sh are not launches.\n'
                'python3 "$repo_root/scripts/missing.py"\n'),
            "scripts/coverage-all.sh": 'bash scripts/new-helper.sh bash scripts/with-test-policy.sh\n',
            "scripts/new-helper.sh": '. "$(dirname "$0")/../scripts/nested.sh"\n',
            "scripts/nested.sh": "python3 scripts/prepare-acp-callback-fixture.py\n",
            "scripts/make-only.py": "",
            "scripts/commented.sh": "",
            "scripts/unrelated.sh": "",
            "scripts/root-launched.sh": "",
            "scripts/prepare-acp-callback-fixture.py": "",
        })
        (self.root / "Makefile").write_text(
            'X := bash "$(INTENTD_DIR)/scripts/root-launched.sh"\n'
            'Y := python3 $(INTENTD_DIR)/scripts/prepare-acp-callback-fixture.py\n'
            '# $(INTENTD_DIR)/scripts/unrelated.sh is only mentioned here.\n')

    def files(self, files):
        for relative, content in files.items():
            path = self.component / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content)

    def test_follows_references_transitively(self):
        self.assertEqual(rust_test_policy_manifest.component_files(self.component, self.root), [
            "Makefile", "scripts/changed-tests.sh", "scripts/coverage-all.sh",
            "scripts/make-only.py", "scripts/nested.sh", "scripts/new-helper.sh",
            "scripts/root-launched.sh", "scripts/with-test-policy.sh"])

    def test_watch_list_names_missing_entrypoints(self):
        watched = rust_test_policy_manifest.watched_files(self.component, self.root)
        self.assertIn("scripts/coverage-e2e.sh", watched)
        self.assertIn("scripts/new-helper.sh", watched)
        self.assertNotIn("scripts/prepare-acp-callback-fixture.py", watched)
        self.assertNotIn("scripts/unrelated.sh", watched)

    def test_deleted_but_referenced_helper_stays_watched(self):
        # Deleting a helper a launcher still calls must select the test, so the
        # dangling reference is watched though there is nothing to copy.
        (self.component / "scripts/new-helper.sh").unlink()
        self.assertNotIn("scripts/new-helper.sh",
                         rust_test_policy_manifest.component_files(self.component, self.root))
        watched = rust_test_policy_manifest.watched_files(self.component, self.root)
        self.assertIn("scripts/new-helper.sh", watched)
        self.assertIn("scripts/missing.py", watched)
        self.assertNotIn("scripts/commented.sh", watched)

    def test_globs_and_expansions_are_not_references(self):
        self.files({"scripts/coverage-e2e.sh": 'for t in scripts/test-*; do bash "scripts/run-$t.sh"; done\n'})
        watched = rust_test_policy_manifest.watched_files(self.component, self.root)
        self.assertEqual([path for path in watched if not path[-1].isalnum()], [])
        self.assertNotIn("scripts/test-", watched)

    def test_follows_script_directory_relative_references(self):
        # The styles intentd's own scripts use (publish-channel-manifest.sh,
        # render-sitter-homebrew-formula.sh): relative to the script's directory.
        self.files({
            "scripts/with-test-policy.sh": (
                'script_dir=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)\n'
                '"$script_dir/dir-helper.sh"\n'
                'python3 "$(dirname "${BASH_SOURCE[0]}")/dirname-helper.py"\n'
                '"${script_dir}/gone.sh"\n'
                'exec "$@"\n'),
            "scripts/dir-helper.sh": "",
            "scripts/dirname-helper.py": "",
        })
        files = rust_test_policy_manifest.component_files(self.component, self.root)
        self.assertIn("scripts/dir-helper.sh", files)
        self.assertIn("scripts/dirname-helper.py", files)
        self.assertNotIn("scripts/gone.sh", files)
        self.assertIn("scripts/gone.sh", rust_test_policy_manifest.watched_files(self.component, self.root))

    def test_cli_prints_one_path_per_line(self):
        for flag, expected in (((), rust_test_policy_manifest.component_files),
                               (("--watched",), rust_test_policy_manifest.watched_files)):
            with self.subTest(flag=flag):
                result = subprocess.run(
                    [sys.executable, "-I", "-B", str(ROOT / "scripts/rust_test_policy_manifest.py"),
                     "--component", str(self.component), "--repo-root", str(self.root), *flag],
                    capture_output=True, text=True, timeout=20)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout.splitlines(), expected(self.component, self.root))
        result = subprocess.run(
            [sys.executable, "-I", "-B", str(ROOT / "scripts/rust_test_policy_manifest.py"),
             "--component", str(self.root / "missing")], capture_output=True, text=True, timeout=20)
        self.assertEqual(result.returncode, 1)
        self.assertIn("is not a directory", result.stderr)

    @skip_unless_intentd("scripts/with-test-policy.sh", "initialize intentd to read its pinned helpers")
    @unittest.skipUnless((COMPONENT / "scripts/ci-killed-rustc-retry.sh").is_file(),
                         "the pinned intentd predates intentd#2896")
    def test_pinned_component_copies_the_coverage_retry_helper(self):
        # intentd#2896 added this helper; the hand-kept list missed it (intent#8277).
        self.assertIn("scripts/ci-killed-rustc-retry.sh",
                      rust_test_policy_manifest.component_files(COMPONENT, ROOT))


class MonorepoHelperManifestTests(unittest.TestCase):
    """intent#10698: test-select started calling scripts/source_lint_selection.py
    and the fixture's hand-kept copy list and the ci.yml pathspec both missed it."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.write({
            "Makefile": (
                "CHECKS := shear lint\n"
                "# scripts/commented.py is only mentioned.\n"
                "check: $(CHECKS)\n"
                "shear:\n"
                "\t@scripts/prereq-via-variable.sh\n"
                "lint:\n"
                "\t@python3 \"$(CURDIR)/scripts/curdir.py\"\n"
                "gate: check\n"
                "\t$(MAKE) --no-print-directory -C . test-select E=all\n"
                "test-select: | fixture\n"
                "\t@$(SELECTION) || exit $$?\n"
                "\tbash \"$(INTENTD_DIR)/scripts/with-test-policy.sh\" \"$$INTENTD_DIR/scripts/also-intentd.sh\"\n"
                "fixture:\n"
                "\tbash scripts/order-only.sh scripts/data.txt\n"
                "\tnode scripts/node-check.mjs\n"
                "$(GATES): tree-preflight\n"
                "GATES := test-select\n"
                "tree-preflight:\n"
                "\tpython3 scripts/preflight.py\n"
                "check gate: export PAGER ?= cat\n"
                "SELECTION = python3 scripts/selection.py \\\n"
                "\t--then scripts/continued.sh\n"
                "define RECIPE\n"
                "python3 scripts/defined.py\n"
                "endef\n"
                "coverage-all:\n"
                "\t$(RECIPE)\n"
                "unrelated:\n"
                "\tpython3 scripts/unrelated.py\n"),
            "scripts/prereq-via-variable.sh": 'bash "$SCRIPT_DIR/sibling.sh"\n# see prereq-via-variable.test.sh\n',
            "scripts/sibling.sh": "",
            "scripts/curdir.py": "",
            "scripts/order-only.sh": "",
            "scripts/data.txt": "",
            "scripts/node-check.mjs": "",
            "scripts/preflight.py": "",
            "scripts/selection.py": "import os\nimport imported\nfrom _vendor import tomli\n",
            "scripts/imported.py": "",
            "scripts/_vendor/tomli/__init__.py": "",
            "scripts/continued.sh": "",
            "scripts/defined.py": "",
            "scripts/unrelated.py": "",
            "scripts/commented.py": "",
            "scripts/prereq-via-variable.test.sh": "",
        })

    def write(self, files):
        for relative, content in files.items():
            path = self.root / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content)

    def test_follows_targets_variables_and_imports(self):
        self.assertEqual(rust_test_policy_manifest.monorepo_files(self.root), [
            "scripts/_vendor", "scripts/continued.sh", "scripts/curdir.py", "scripts/defined.py",
            "scripts/imported.py", "scripts/order-only.sh", "scripts/preflight.py",
            "scripts/prereq-via-variable.sh", "scripts/selection.py", "scripts/sibling.sh"])

    def test_a_new_helper_call_needs_no_list_edit(self):
        makefile = self.root / "Makefile"
        makefile.write_text(makefile.read_text().replace(
            "\t@$(SELECTION) || exit $$?\n", "\t@$(SELECTION) || exit $$?\n\t@python3 scripts/brand_new.py\n"))
        self.assertNotIn("scripts/brand_new.py", rust_test_policy_manifest.monorepo_files(self.root))
        self.assertIn("scripts/brand_new.py", rust_test_policy_manifest.monorepo_watched(self.root))
        self.write({"scripts/brand_new.py": "import imported\n"})
        self.assertIn("scripts/brand_new.py", rust_test_policy_manifest.monorepo_files(self.root))

    def test_deleted_but_called_helper_stays_watched(self):
        (self.root / "scripts/imported.py").unlink()
        (self.root / "scripts/selection.py").unlink()
        watched = rust_test_policy_manifest.monorepo_watched(self.root)
        self.assertIn("scripts/selection.py", watched)
        self.assertNotIn("scripts/selection.py", rust_test_policy_manifest.monorepo_files(self.root))

    def test_deleted_imported_helper_stays_watched(self):
        # #10741 review: an import-only dependency (resumable_nextest.py ->
        # gate_storage.py, _vendor) dropped out of the watch list on deletion,
        # so a PR deleting it did not select the test.
        (self.root / "scripts/imported.py").unlink()
        shutil.rmtree(self.root / "scripts/_vendor")
        watched = rust_test_policy_manifest.monorepo_watched(self.root)
        self.assertIn("scripts/imported.py", watched)
        self.assertIn("scripts/_vendor", watched)
        files = rust_test_policy_manifest.monorepo_files(self.root)
        self.assertNotIn("scripts/imported.py", files)
        self.assertNotIn("scripts/_vendor", files)
        # Standard-library imports name no helper.
        self.assertNotIn("scripts/os.py", watched)
        self.assertNotIn("scripts/os", watched)

    def test_recipe_forms_make_allows(self):
        # #10741 review: forms GNU make accepts that the first walk missed.
        makefile = self.root / "Makefile"
        makefile.write_text(makefile.read_text().replace("fixture:\n", (
            "fixture:\n"
            "\t@echo start \\\n"
            "  && bash scripts/untabbed-continuation.sh\n"
            "ifeq ($(X),1)\n"
            "\t@echo x\n"
            "else\n"
            "\t@echo y\n"
            "endif\n"
            "\t@./scripts/dot-slash.sh \"$(CURDIR)\"/scripts/quoted-curdir.sh\n"
            "\t$(MAKE) $(QUIET) \"MODE=a b\" first second\n"
            "\tpython3 scripts/relative_import.py\n"
            "first:\n\tbash scripts/first.sh\n"
            "second:\n\tbash scripts/second.sh\n")))
        self.write({"scripts/untabbed-continuation.sh": "", "scripts/dot-slash.sh": "",
                    "scripts/quoted-curdir.sh": "", "scripts/first.sh": "", "scripts/second.sh": "",
                    "scripts/relative_import.py": "try:\n    from . import relative_dep\nexcept ImportError:\n    pass\n",
                    "scripts/relative_dep.py": ""})
        files = rust_test_policy_manifest.monorepo_files(self.root)
        for path in ("scripts/untabbed-continuation.sh", "scripts/dot-slash.sh", "scripts/quoted-curdir.sh",
                     "scripts/first.sh", "scripts/second.sh", "scripts/relative_dep.py",
                     "scripts/order-only.sh"):
            self.assertIn(path, files)

    def test_monorepo_targets_cover_the_targets_this_suite_runs(self):
        # MONOREPO_TARGETS is the one hand-kept input: every root target this
        # file drives must be in it or reached from it.
        source = Path(__file__).read_text()
        named = set()
        for call in re.findall(r"(?:self\.(?:make|launch)\(|for \w+ in |goals in )\(?([^:\n]*)", source):
            named |= set(re.findall(r"[\"']([a-z][\w-]*)[\"']", call))
        rules, _ = rust_test_policy_manifest._makefile((ROOT / "Makefile").read_text())
        driven = {name for name in named if name in rules}
        self.assertTrue({"test", "test-select", "test-changed", "gate"} <= driven, driven)
        reached = rust_test_policy_manifest.reachable_targets(
            (ROOT / "Makefile").read_text(), rust_test_policy_manifest.MONOREPO_TARGETS)
        self.assertEqual(sorted(driven - reached), [],
                         "add these to MONOREPO_TARGETS in scripts/rust_test_policy_manifest.py")

    def test_component_paths_prose_and_suites_are_not_helpers(self):
        watched = rust_test_policy_manifest.monorepo_watched(self.root)
        for path in ("scripts/with-test-policy.sh", "scripts/also-intentd.sh", "scripts/unrelated.py",
                     "scripts/commented.py", "scripts/prereq-via-variable.test.sh",
                     "scripts/data.txt", "scripts/node-check.mjs"):
            self.assertNotIn(path, watched)

    def test_cli_needs_no_component(self):
        result = subprocess.run(
            [sys.executable, "-I", "-B", str(ROOT / "scripts/rust_test_policy_manifest.py"),
             "--component", str(self.root / "missing"), "--repo-root", str(self.root), "--monorepo"],
            capture_output=True, text=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.splitlines(), rust_test_policy_manifest.monorepo_watched(self.root))

    def test_real_makefile_reaches_the_helpers_the_recipes_run(self):
        files = rust_test_policy_manifest.monorepo_files(ROOT)
        for path in ("scripts/resumable_nextest.py", "scripts/gate_storage.py", "scripts/check_watch_capacity.py",
                     "scripts/bootstrap-dev-host.sh", "scripts/intentd_tree_preflight.py",
                     "scripts/postgres_store_hint.py", "scripts/source_lint_selection.py", "scripts/_vendor"):
            self.assertIn(path, files)


@skip_unless_intentd("scripts/with-test-policy.sh", "initialize intentd for transfer launcher integration")
@unittest.skipUnless(shutil.which("node"), "install Node for transfer launcher integration")
class RustTransferFixtureTests(unittest.TestCase):
    git = RustTestPolicyTests.git
    make = RustTestPolicyTests.make

    def setUp(self):
        RustTestPolicyTests.setUp(self)
        self.env.pop("TRANSFER_SELECTION_FIXTURE_ROOT", None)
        detached = self.root.parent / "detached daemon's checkout"
        shutil.copytree(self.component, detached)
        self.component = detached
        service = self.component / "crates/intent-services"
        (service / "src").mkdir(parents=True)
        (service / "tests").mkdir()
        (service / "Cargo.toml").write_text('[package]\nname="intent-services"\n')
        (service / "src/lib.rs").write_text("// base\n")
        (service / "tests/one.rs").write_text("// base\n")
        self.git(self.component, "add", "-A")
        self.git(self.component, "commit", "-qm", "service baseline")
        self.git(self.component, "update-ref", "refs/remotes/origin/main", "HEAD")

    def launch(self, target="test", *, extra=(), env=None):
        return self.make(target, extra=(f"INTENTD_DIR={self.component}", *extra), env=env)

    def assert_rejected(self, result, calls):
        self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("transfer-selection fixture", result.stderr)
        self.assertIn("check-transfer-selection-contract", result.stderr)
        self.assertNotIn("resumed: skipped", result.stdout)
        # Make may probe nextest availability; no metadata, build or identity calls.
        self.assertTrue(all(c["args"] == ["nextest", "--version"] for c in calls), calls)

    def test_detached_full_changed_and_fallback_forward_default(self):
        for route in ("full", "changed", "fallback"):
            with self.subTest(route=route):
                if route == "changed":
                    (self.component / "crates/intent-services/src/lib.rs").write_text("// changed\n")
                if route == "fallback":
                    (self.component / "Cargo.lock").write_text("changed lock\n")
                result, calls = self.launch("test" if route == "full" else "test-changed")
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                tests = [c for c in calls if c["test"]]
                self.assertTrue(tests, calls)
                self.assertTrue(all(c["transfer_fixture"] == str(self.fixtures) for c in tests), tests)
                self.assertTrue(all(c["fixture"] == str(self.fixture) for c in tests), tests)

    def test_absolute_alias_override_is_forwarded_unchanged(self):
        alias = self.root.parent / "fixture alias with spaces"
        alias.symlink_to(self.fixtures, target_is_directory=True)
        value = str(alias) + "/"
        result, calls = self.launch(env={"TRANSFER_SELECTION_FIXTURE_ROOT": value})
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual([c["transfer_fixture"] for c in calls if c["test"]], [value])

    def parent_traversal_override(self):
        exterior = self.root.parent / "override exterior"
        exterior.mkdir()
        alias = exterior / "alias"
        alias.symlink_to(self.fixtures, target_is_directory=True)
        lexical = exterior / self.fixtures.name
        shutil.copytree(self.fixtures, lexical)
        value = str(alias / ".." / self.fixtures.name)
        self.assertEqual(Path(value).resolve(), self.fixtures.resolve())
        self.assertNotEqual(Path(os.path.normpath(value)), self.fixtures)
        return value, lexical

    def test_parent_traversal_valid_canonical_ignores_corrupt_lexical_sibling(self):
        value, lexical = self.parent_traversal_override()
        (lexical / "contract.json").write_text("{}")
        for target in ("test", "test-changed"):
            (self.component / "crates/intent-services/src/lib.rs").write_text(target)
            for attempt in ("cold", "resumed"):
                with self.subTest(target=target, attempt=attempt):
                    result, calls = self.launch(target, extra=("RESUME=1",),
                                                env={"TRANSFER_SELECTION_FIXTURE_ROOT": value})
                    self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                    if attempt == "cold":
                        self.assertEqual([c["transfer_fixture"] for c in calls if c["test"]], [value])
                    else:
                        self.assertIn("resumed: skipped", result.stdout)
                        self.assertFalse(any(c["test"] for c in calls))

    def test_parent_traversal_corrupt_canonical_rejects_valid_lexical_sibling(self):
        value, _ = self.parent_traversal_override()
        contract = self.fixtures / "contract.json"
        original = contract.read_bytes()
        for target in ("test", "test-changed"):
            contract.write_bytes(original)
            (self.component / "crates/intent-services/src/lib.rs").write_text(target)
            result, calls = self.launch(target, extra=("RESUME=1",),
                                        env={"TRANSFER_SELECTION_FIXTURE_ROOT": value})
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertEqual([c["transfer_fixture"] for c in calls if c["test"]], [value])
            contract.write_text("{}")
            # A broken checker records a pass for corrupt content on the first
            # attempt, then credits it on the second. Both must reject pre-Cargo.
            for attempt in ("cold corrupt", "resumed corrupt"):
                with self.subTest(target=target, attempt=attempt):
                    result, calls = self.launch(target, extra=("RESUME=1",),
                                                env={"TRANSFER_SELECTION_FIXTURE_ROOT": value})
                    self.assert_rejected(result, calls)

    def test_invalid_overrides_reject_before_cargo(self):
        foreign = self.root.parent / "another checkout fixtures"
        shutil.copytree(self.fixtures, foreign)
        for value in ("", "docs/protocol/fixtures/transfer-selection", str(foreign), str(foreign / "missing")):
            with self.subTest(value=value):
                result, calls = self.launch(env={"TRANSFER_SELECTION_FIXTURE_ROOT": value})
                self.assert_rejected(result, calls)

    def test_recovery_command_is_supported_and_quotes_checkout_path(self):
        result, calls = self.launch(env={"TRANSFER_SELECTION_FIXTURE_ROOT": ""})
        self.assert_rejected(result, calls)
        command = next(line.strip() for line in result.stderr.splitlines()
                       if line.startswith("  TRANSFER_SELECTION_FIXTURE_ROOT="))
        recovered = subprocess.run(["sh", "-c", command], cwd=self.root.parent,
                                   env=self.env, capture_output=True, text=True, timeout=20)
        self.assertEqual(recovered.returncode, 0, recovered.stdout + recovered.stderr)
        self.assertIn("integrity only; freshness not checked", recovered.stdout)

    def test_missing_and_corrupt_inputs_reject_before_cargo_and_cached_credit(self):
        result, _ = self.launch()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        result, calls = self.launch(extra=("RESUME=1",))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("resumed: skipped", result.stdout)
        for name in ("contract.json", "public-sessions.json", "public-sessions.desktop-control-v1.json"):
            path = self.fixtures / name
            original = path.read_bytes()
            for corrupt in (None, b"", b"{}", b"not json"):
                with self.subTest(file=name, corrupt=corrupt):
                    if corrupt is None:
                        path.unlink()
                    else:
                        path.write_bytes(corrupt)
                    result, calls = self.launch(extra=("RESUME=1",))
                    self.assert_rejected(result, calls)
                    path.write_bytes(original)

    def test_changed_and_fallback_reject_corruption_before_metadata(self):
        (self.fixtures / "contract.json").write_text("{}")
        for route in ("changed", "fallback"):
            with self.subTest(route=route):
                path = ("crates/intent-services/src/lib.rs" if route == "changed" else "Cargo.lock")
                (self.component / path).write_text("changed\n")
                result, calls = self.launch("test-changed", extra=("RESUME=1",))
                self.assert_rejected(result, calls)

    def test_valid_external_symlink_edit_invalidates_completed_credit(self):
        golden = self.fixtures / "public-sessions.json"
        external = self.root.parent / "external golden.json"
        golden.rename(external)
        golden.symlink_to(external)
        result, calls = self.launch(extra=("RESUME=1",))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertTrue(any(c["test"] for c in calls))
        result, calls = self.launch(extra=("RESUME=1",))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("resumed: skipped", result.stdout)
        # Valid JSON whitespace changes content without changing the Git tree
        # (only the symlink target is tracked). Existing passes must be ineligible.
        external.write_text(external.read_text() + "\n")
        result, calls = self.launch(extra=("RESUME=1",))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertTrue(any(c["test"] for c in calls), calls)
        self.assertNotIn("resumed: skipped", result.stdout)

    def test_spaced_detached_checkout_supports_gate_check_and_clippy(self):
        for target in ("gate", "check", "clippy", "lint-sources"):
            with self.subTest(target=target):
                result, calls = self.launch(target)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertTrue(calls, "the requested Cargo children never ran")
                if target == "gate":
                    tests = [c for c in calls if c["args"][:2] == ["nextest", "run"]]
                    self.assertEqual([c["transfer_fixture"] for c in tests], [str(self.fixtures)])

    def test_explicit_full_tests_order_parallel_check_before_any_cargo(self):
        (self.fixtures / "contract.json").unlink()
        for target in ("test", "test-intentd", "gate"):
            for goals in ((target, "check", "clippy"), ("check", "clippy", target)):
                with self.subTest(goals=goals):
                    # Use the ordinary source path so an unrelated quoting
                    # failure cannot conceal an early Cargo launch.
                    result, calls = self.make(goals[0], extra=("-j8", *goals[1:]))
                    self.assert_rejected(result, calls)
                    self.assertEqual(calls, [])

    def test_standalone_check_remains_fixture_free_with_spaced_checkout(self):
        shutil.rmtree(self.fixtures)
        result, calls = self.launch("check", extra=("-j8", "clippy"))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertTrue(any(c["args"][0] == "clippy" for c in calls), calls)

    def test_gate_orders_parallel_check_before_any_cargo(self):
        (self.fixtures / "contract.json").unlink()
        result, calls = self.launch("gate", extra=("-j8", "check", "clippy"))
        self.assert_rejected(result, calls)
        self.assertEqual(calls, [])

    def test_unrelated_dry_run_and_no_changes_need_no_fixtures(self):
        shutil.rmtree(self.fixtures)
        self.env["INTENT_ACP_CALLBACK_ADAPTER_FIXTURE"] = ""
        for route in ("no changes", "unrelated", "service integration", "dry run", "dry fallback"):
            with self.subTest(route=route):
                self.git(self.component, "reset", "--hard", "origin/main")
                if route == "unrelated":
                    (self.component / "crates/alpha/tests/one.rs").write_text("// changed\n")
                elif route == "service integration":
                    (self.component / "crates/intent-services/tests/one.rs").write_text("// changed\n")
                elif route == "dry run":
                    (self.component / "crates/intent-services/src/lib.rs").write_text("// changed\n")
                elif route == "dry fallback":
                    (self.component / "Cargo.lock").write_text("changed lock\n")
                result, calls = self.launch("test-changed", extra=("DRY_RUN=1",) if route.startswith("dry") else ())
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertTrue(all(c["transfer_fixture"] is None for c in calls), calls)

    def test_direct_runner_rejects_before_any_cargo(self):
        (self.fixtures / "contract.json").unlink()
        result = subprocess.run(
            [sys.executable, "-S", "-B", str(self.root / "scripts/resumable_nextest.py"),
             "--repo-root", str(self.root), "--intentd-dir", str(self.component),
             "--cache-dir", str(self.cache), "--build-jobs", "2", "--test-threads", "1",
             "--resume", "1", "--plan=-p intent-services --lib"],
            cwd=self.root.parent, env=self.env, capture_output=True, text=True, input="", timeout=20)
        self.assert_rejected(result, [])
        self.assertFalse(self.log.exists())

    def test_direct_runner_uses_repo_root_not_current_directory(self):
        result = subprocess.run(
            [sys.executable, "-S", "-B", str(self.root / "scripts/resumable_nextest.py"),
             "--repo-root", str(self.root), "--intentd-dir", str(self.component),
             "--cache-dir", str(self.cache), "--build-jobs", "2", "--test-threads", "1",
             "--plan=-p intent-services --lib"], cwd=self.root.parent, env=self.env,
            capture_output=True, text=True, input="", timeout=20)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        calls = [json.loads(line) for line in self.log.read_text().splitlines()]
        self.assertEqual([c["transfer_fixture"] for c in calls if c["test"]], [str(self.fixtures)])


if __name__ == '__main__':
    if not (COMPONENT / 'scripts/with-test-policy.sh').is_file():
        sys.exit('initialize intentd before running launcher policy integration')
    unittest.main()
