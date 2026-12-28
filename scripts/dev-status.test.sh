#!/usr/bin/env bash

set -euo pipefail

repo_root=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)
script="$repo_root/scripts/dev-status.sh"
temp_dir=$(mktemp -d)
state_dir="$temp_dir/state"
bin_dir="$temp_dir/bin"
mkdir -p "$state_dir" "$bin_dir"
trap 'rm -rf "$temp_dir"' EXIT

fail() {
  echo "dev-status test failed: $*" >&2
  exit 1
}

write_live_state() {
  python3 - "$1" "$2" <<'PY'
import json
import os
import subprocess
import sys

path, pid = sys.argv[1], int(sys.argv[2])
stat_path = f"/proc/{pid}/stat"
if os.path.exists(stat_path):
    with open(stat_path, encoding="utf-8") as handle:
        fields = handle.read().rsplit(")", 1)[1].split()
    with open(f"/proc/{pid}/cmdline", "rb") as handle:
        command = handle.read().rstrip(b"\0").replace(b"\0", b" ").decode(errors="replace")
    start_time = f"proc:{fields[19]}"
else:
    output = subprocess.check_output(
        ["ps", "-o", "lstart=", "-o", "command=", "-p", str(pid)], text=True
    ).strip()
    fields = output.split(None, 5)
    start_time, command = f"ps:{' '.join(fields[:5])}", fields[5]
state = {
    "mode": "ui", "pid": pid, "pidStartTime": start_time, "pidCommandLine": command,
    "devPort": 6958, "tcpPort": 6959, "url": "http://127.0.0.1:1/",
    "daemonLocalhostUrl": "http://daemon.localhost:6958/", "socket": None,
    "intentdSource": "none", "startedAt": "2026-09-03T00:00:00Z",
    "readyAt": "2026-09-03T00:00:01Z", "warm": {"ok": True, "ms": 10},
    "supervisor": {"kind": "workspace-service", "id": "fixture"},
}
with open(path, "w", encoding="utf-8") as handle:
    json.dump(state, handle, separators=(",", ":"))
    handle.write("\n")
PY
}

for command in bash cksum date dirname git grep head python3 sed awk; do
  ln -s "$(command -v "$command")" "$bin_dir/$command"
done

# Exercise the interpreter boundary on every test host, without requiring an
# old Python installation. The real reporter runs with an injected version;
# unsupported versions must stop before importing helpers or probing the host.
python3 - "$script" <<'PYTEST' || fail "unsupported Python did not get actionable guidance"
from pathlib import Path
import re
import subprocess
import sys

source = Path(sys.argv[1]).read_text()
code = re.search(r"<<'PY'\n(.*?)\nPY(?:\n|\Z)", source, re.DOTALL).group(1)
for version in [(3, 8, 20), (3, 7, 17)]:
    for json_output in ["0", "1"]:
        result = subprocess.run(
            [sys.executable, "-c", "import sys; sys.version_info = " + repr(version)
             + "; exec(compile(" + repr(code) + ", '<status>', 'exec'))",
             "/nonexistent-status-fixture", json_output],
            capture_output=True, text=True,
        )
        assert result.returncode != 0, result
        assert result.stdout == "", result.stdout
        assert "Python 3.9+ required" in result.stderr, result.stderr
        assert "found " + ".".join(map(str, version)) in result.stderr, result.stderr
        assert "PATH" in result.stderr, result.stderr
        assert "Traceback" not in result.stderr, result.stderr
PYTEST

# Every probe budget in dev-status.sh must come from a knob so the suite can
# raise it under load; a numeric literal reintroduces a fixed wall-clock budget.
# The embedded Python is parsed with `ast`, so any spelling of a numeric
# `timeout` keyword argument, parameter default, or assignment (`timeout = 3`,
# `timeout=.4`, `timeout=(3)`, `timeout=-1`) fails while comments and strings
# never count.
python3 - "$script" <<'PY' || fail "dev-status.sh has a numeric timeout literal; use DEV_STATUS_PORT_TIMEOUT or DEV_STATUS_PROBE_TIMEOUT"
import ast
import re
import sys

source = open(sys.argv[1], encoding="utf-8").read()
match = re.search(r"<<'PY'\n(.*?)\nPY(?:\n|\Z)", source, re.DOTALL)
assert match, "embedded Python heredoc not found"
tree = ast.parse(match.group(1), filename=sys.argv[1])


def numeric_literal(node):
    while isinstance(node, ast.UnaryOp):
        node = node.operand
    return (
        isinstance(node, ast.Constant)
        and isinstance(node.value, (int, float, complex))
        and not isinstance(node.value, bool)
    )


def parameter_defaults(arguments):
    positional = arguments.posonlyargs + arguments.args
    yield from zip(positional[len(positional) - len(arguments.defaults):], arguments.defaults)
    yield from zip(arguments.kwonlyargs, arguments.kw_defaults)


literals = []
for node in ast.walk(tree):
    if isinstance(node, ast.Call):
        candidates = [(keyword.arg, keyword.value) for keyword in node.keywords]
    elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
        candidates = [(argument.arg, default) for argument, default in parameter_defaults(node.args)]
    elif isinstance(node, (ast.Assign, ast.AnnAssign)):
        targets = node.targets if isinstance(node, ast.Assign) else [node.target]
        candidates = [(target.id, node.value) for target in targets if isinstance(target, ast.Name)]
    else:
        continue
    for name, value in candidates:
        if name == "timeout" and numeric_literal(value):
            literals.append(f"line {value.lineno}: {ast.unparse(value)}")
for literal in literals:
    print(f"numeric timeout literal at heredoc {literal}", file=sys.stderr)
sys.exit(1 if literals else 0)
PY

# Exercise the component contract in disposable repos, with injected failures
# restricted to the git executable used by the copied reporter.
python3 - "$script" <<'PYTEST' || fail "component Git reporting regressions"
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

SCRIPT = Path(sys.argv[1])
REAL_GIT = shutil.which("git")
# Wall-clock limit for one reporter run. A full report took up to ~22 s at load
# average ~270 on a 32-core host, so a 20 s limit timed out healthy runs.
REPORT_TIMEOUT = 60
# Seconds an injected timeout:<command> probe sleeps. Above REPORT_TIMEOUT, so a
# reporter that does not bound the probe fails the run instead of finishing late.
INJECTED_SLEEP = 120
# Elapsed-time bound for a report with one injected timeout: about twice the
# slowest loaded-host run measured. It sits below REPORT_TIMEOUT so a report
# that finishes late but inside the run limit still fails; a probe with no
# deadline at all sleeps past REPORT_TIMEOUT and fails the run instead.
TIMEOUT_REPORT_BOUND = 45


class ComponentGitStatus(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.component = self.root / "packages/intentd"
        scripts = self.root / "scripts"
        scripts.mkdir()
        shutil.copy(SCRIPT, scripts / SCRIPT.name)
        shutil.copy(SCRIPT.parent / "github_readiness.py", scripts)
        for name, output in [("bootstrap-dev-host.sh", ""), ("dev-ports.sh", "DEV_PORT=1234"),
                             ("dev-sandbox.sh", "[]")]:
            stub = scripts / name
            stub.write_text("#!/bin/sh\nprintf '%s\\n' '" + output + "'\n")
            stub.chmod(0o755)
        self.bin = self.root / "bin"
        self.bin.mkdir()
        gh = self.bin / "gh"
        gh.write_text("#!/bin/sh\nexit 1\n")
        gh.chmod(0o755)
        wrapper = self.bin / "git"
        wrapper.write_text("#!" + sys.executable + r"""
import json, os, sys, time
INJECTED_SLEEP = """ + repr(INJECTED_SLEEP) + r"""
args = sys.argv[1:]
with open(os.environ["PROBE_LOG"], "a") as log:
    log.write(json.dumps([args, os.environ.get("GIT_OPTIONAL_LOCKS")]) + "\n")
command = args[2] if args[:1] == ["-C"] else args[0]
mode = os.environ.get("FAIL_PROBE")
if mode == command or mode == "timeout:" + command:
    if mode.startswith("timeout:"):
        # The reporter kills the probe at its deadline, so this sleep only runs
        # out when the deadline is not enforced.
        # timing-guard: deliberately exceed the reporter's configured probe deadline.
        time.sleep(INJECTED_SLEEP)
    os.write(2, b"\x1b[31mfatal:\x1b[0m injected\r\n\t" + b"x" * 1000 + b"\x00\x7f" + (b"\xff" if os.environ.get("INVALID_DIAGNOSTIC") else b""))
    sys.exit(128)
os.execv(os.environ["REAL_GIT"], [os.environ["REAL_GIT"], *args])
""")
        wrapper.chmod(0o755)
        self.env = dict(os.environ, PATH=str(self.bin) + os.pathsep + os.environ["PATH"],
                        REAL_GIT=REAL_GIT, PROBE_LOG=str(self.root / "probes.jsonl"),
                        DEV_STATUS_PROBE_TIMEOUT="5", GIT_OPTIONAL_LOCKS="1")
        self.env.pop("STATUS_JSON", None)
        self.git(self.root, "init", "-q", "-b", "main")
        self.component.mkdir(parents=True)
        self.git(self.component, "init", "-q", "-b", "main")
        (self.component / "tracked").write_text("base\n")
        self.git(self.component, "add", "tracked")
        self.git(self.component, "commit", "-qm", "component base")
        self.head = self.git(self.component, "rev-parse", "HEAD")
        self.git(self.root, "update-index", "--add", "--cacheinfo",
                 "160000," + self.head + ",packages/intentd")
        self.git(self.root, "commit", "-qm", "parent base")

    def git_command(self, path, *args):
        # Disable auto-maintenance so fixture commits never detach
        # `git maintenance run --auto` and race with `.git/objects/maintenance.lock`
        # during the read-only metadata snapshot check.
        return [REAL_GIT, "-C", str(path), "-c", "user.name=Fixture",
                "-c", "user.email=fixture@example.invalid",
                "-c", "gc.auto=0", "-c", "maintenance.auto=false", *args]

    def git(self, path, *args):
        return subprocess.check_output(self.git_command(path, *args),
                                       text=True, stderr=subprocess.PIPE).strip()

    def report(self, human=False, failure=None):
        env = dict(self.env)
        if failure:
            env["FAIL_PROBE"] = failure
        result = subprocess.run(["bash", str(self.root / "scripts/dev-status.sh"),
                                 *([] if human else ["--json"])], env=env,
                                capture_output=True, text=True, timeout=REPORT_TIMEOUT)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")
        return result.stdout if human else json.loads(result.stdout)["repos"]["intentd"]

    def assert_error(self, repo, probe):
        self.assertEqual(repo["gitState"], "error", repo)
        errors = {error["probe"]: error["detail"] for error in repo["gitErrors"]}
        self.assertIn(probe, errors)
        for detail in errors.values():
            self.assertTrue(0 < len(detail) <= 240, detail)
            self.assertTrue(all(c.isprintable() for c in detail), repr(detail))
            self.assertNotIn("[31m", detail)

    def assert_human_error(self, failure=None):
        text = self.report(human=True, failure=failure)
        line = next(line for line in text.splitlines() if line.startswith("Repo       intentd:"))
        self.assertIn("Git state unavailable", line)
        self.assertNotIn("uninitialized", line)
        self.assertNotIn(" detached@", line)

    def test_broken_markers_and_stale_worktree(self):
        metadata = self.component / ".git"
        saved = self.root / "component-git"
        metadata.rename(saved)
        for case in ("broken-gitdir", "dangling-marker", "empty-gitdir", "stale-worktree"):
            with self.subTest(case=case):
                if case == "broken-gitdir":
                    metadata.write_text("gitdir: /nonexistent/dev-status-fixture\n")
                elif case == "dangling-marker":
                    metadata.symlink_to(self.root / "missing")
                elif case == "empty-gitdir":
                    metadata.mkdir()
                else:
                    metadata.write_text("gitdir: " + str(saved) + "\n")
                    self.git(self.root, "--git-dir=" + str(saved), "config", "core.worktree",
                             str(self.root / "missing-worktree"))
                try:
                    repo = self.report()
                    self.assertIsNone(repo["initialized"], repo)
                    self.assertIsNone(repo["dirty"], repo)
                    self.assertIsNone(repo["gitlinkDirty"], repo)
                    self.assertEqual(repo["pin"], self.head[:7])
                    self.assert_error(repo, "initialization")
                    self.assert_human_error()
                finally:
                    if metadata.is_dir():
                        metadata.rmdir()
                    else:
                        metadata.unlink()

    def test_required_probe_failures_preserve_known_fields(self):
        for command, probe in [("status", "status"), ("rev-parse", "head"),
                               ("ls-tree", "pin"), ("branch", "branch")]:
            with self.subTest(probe=probe):
                # Fail HEAD alone, leaving initialization readable.
                wrapper = self.bin / "git"
                original = wrapper.read_text()
                if probe == "head":
                    wrapper.write_text(original.replace('if mode == command or mode == "timeout:" + command:',
                        'if command == "rev-parse" and args[-1] == "HEAD":'))
                try:
                    repo = self.report(failure=command)
                    self.assertIs(repo["initialized"], True, repo)
                    self.assertIs(repo["dirty"], None if probe == "status" else False, repo)
                    self.assertIs(repo["gitlinkDirty"], None if probe in ("head", "pin") else False, repo)
                    self.assertEqual(repo["pin"], None if probe == "pin" else self.head[:7])
                    self.assert_error(repo, probe)
                    self.assert_human_error(failure=command)
                finally:
                    wrapper.write_text(original)

    def test_invalid_diagnostic_bytes(self):
        self.env["INVALID_DIAGNOSTIC"] = "1"
        self.assert_error(self.report(failure="status"), "status")

    def test_status_timeout(self):
        # Only the injected status probe may miss the deadline. Every other probe
        # runs through the Python git wrapper, whose startup alone exceeded a
        # 0.2 s budget on a loaded host, so the budget is generous and the
        # injected sleep is far above it.
        self.env["DEV_STATUS_PROBE_TIMEOUT"] = "2"
        start = time.monotonic()
        repo = self.report(failure="timeout:status")
        self.assertLess(time.monotonic() - start, TIMEOUT_REPORT_BOUND)
        self.assertIsNone(repo["dirty"], repo)
        self.assertIs(repo["initialized"], True, repo)
        self.assertIs(repo["gitlinkDirty"], False, repo)
        self.assert_error(repo, "status")
        self.assertIn("Git probe timed out after 2s", repo["gitErrors"][0]["detail"])
        self.assert_human_error(failure="timeout:status")

    def test_monorepo_probe_failure_keeps_protocol_warning(self):
        docs = self.root / "docs/protocol"
        docs.mkdir(parents=True)
        (docs / "agent-workers.md").write_text("contract v2\n")
        self.git(self.root, "add", "docs/protocol/agent-workers.md")
        tree = self.git(self.root, "write-tree")
        upstream = self.git(self.root, "commit-tree", tree, "-p", "HEAD", "-m", "upstream protocol")
        self.git(self.root, "rm", "-q", "--cached", "docs/protocol/agent-workers.md")
        (docs / "agent-workers.md").unlink()
        self.git(self.root, "update-ref", "refs/remotes/origin/main", upstream)
        env = dict(self.env, FAIL_PROBE="status")
        run = lambda *args: subprocess.run(
            ["bash", str(self.root / "scripts/dev-status.sh"), *args], env=env,
            capture_output=True, text=True, timeout=REPORT_TIMEOUT)
        result = run("--json")
        self.assertEqual(result.returncode, 0, result.stderr)
        monorepo = json.loads(result.stdout)["repos"]["monorepo"]
        self.assertEqual(monorepo["gitState"], "error", monorepo)
        self.assertIsNone(monorepo["dirty"], monorepo)
        self.assertIn("status", {error["probe"] for error in monorepo["gitErrors"]})
        self.assertEqual([monorepo["behindOriginMain"], monorepo["protocolDocsStale"],
                          monorepo["protocolDocsChanged"]],
                         [1, True, ["docs/protocol/agent-workers.md"]], monorepo)
        lines = run().stdout.splitlines()
        row = next(i for i, line in enumerate(lines) if line.startswith("Repo       monorepo:"))
        self.assertIn("Git state unavailable behind-origin/main=1 protocol-docs=stale", lines[row])
        self.assertTrue(any("WARNING: docs/protocol changed on origin/main" in line
                            for line in lines[row + 1:row + 4]), lines)

    def test_monorepo_without_merge_base_is_not_compared(self):
        orphan = self.git(self.root, "commit-tree", self.git(self.root, "write-tree"),
                          "-m", "unrelated history")
        self.git(self.root, "update-ref", "refs/remotes/origin/main", orphan)
        result = subprocess.run(["bash", str(self.root / "scripts/dev-status.sh"), "--json"],
                                env=self.env, capture_output=True, text=True, timeout=REPORT_TIMEOUT)
        monorepo = json.loads(result.stdout)["repos"]["monorepo"]
        self.assertEqual(monorepo["gitState"], "readable", monorepo)
        self.assertEqual(monorepo["behindOriginMain"], 1, monorepo)
        self.assertIsNone(monorepo["protocolDocsStale"], monorepo)
        self.assertEqual(monorepo["protocolDocsChanged"], [], monorepo)
        human = subprocess.run(["bash", str(self.root / "scripts/dev-status.sh")],
                               env=self.env, capture_output=True, text=True, timeout=REPORT_TIMEOUT).stdout
        self.assertIn("behind-origin/main=1 protocol-docs=-", human)
        self.assertIn("docs/protocol could not be compared", human)

    def test_absent_and_failed_parent_pin(self):
        shutil.rmtree(self.component)
        repo = self.report()
        self.assertEqual(repo["gitState"], "absent", repo)
        self.assertEqual(repo["gitErrors"], [])
        self.assertIs(repo["initialized"], False)
        self.assertIs(repo["dirty"], False)
        self.assertIs(repo["gitlinkDirty"], False)
        self.assertIn("Repo       intentd: uninitialized", self.report(human=True))
        failed = self.report(failure="ls-tree")
        self.assert_error(failed, "pin")
        self.assertIs(failed["initialized"], False)
        self.assertIsNone(failed["gitlinkDirty"])
        self.assert_human_error(failure="ls-tree")

    def test_readable_states_and_no_optional_index_writes(self):
        def snapshot():
            return {str(p): (p.read_bytes(), p.stat().st_mtime_ns)
                    for metadata in (self.root / ".git", self.component / ".git")
                    for p in metadata.rglob("*") if p.is_file()}
        # Touch a tracked file without changing its content to tempt index refresh.
        tracked = self.component / "tracked"
        os.utime(tracked, ns=(1_000_000_000, 1_000_000_000))
        before = snapshot()
        repo = self.report()
        self.assertEqual(snapshot(), before, "report modified repository metadata/index")
        self.assertEqual(repo["gitState"], "readable", repo)
        self.assertEqual(repo["gitErrors"], [])
        self.assertIs(repo["dirty"], False)
        self.assertIs(repo["gitlinkDirty"], False)
        self.assertEqual(repo["branch"], "main")
        self.assertIsNone(repo["behindOriginMain"])
        self.assertIsNone(repo["ahead"])
        self.assertIn("main clean", self.report(human=True))
        for args, locks in map(json.loads, (self.root / "probes.jsonl").read_text().splitlines()):
            self.assertEqual(locks, "0", args)
            self.assertIn(args[2], {"ls-tree", "rev-parse", "branch", "status", "rev-list"})
        tracked.write_text("changed\n")
        self.assertIs(self.report()["dirty"], True)
        self.assertIs(self.report(failure="ls-tree")["dirty"], True)
        self.git(self.component, "add", "tracked")
        self.git(self.component, "commit", "-qm", "advance")
        self.git(self.component, "checkout", "--detach", "-q")
        repo = self.report()
        self.assertIs(repo["gitlinkDirty"], True)
        self.assertIs(self.report(failure="status")["gitlinkDirty"], True)
        self.assertIsNone(repo["branch"])
        self.assertTrue(repo["head"])
        self.assertIn("detached@", self.report(human=True))
        # A successful parent lookup with no gitlink is an independent clone.
        self.git(self.root, "update-index", "--force-remove", "packages/intentd")
        self.git(self.root, "commit", "-qm", "remove gitlink")
        repo = self.report()
        self.assertEqual(repo["gitState"], "readable")
        self.assertIsNone(repo["pin"])
        self.assertIs(repo["gitlinkDirty"], False)

    def test_fixture_git_disables_auto_maintenance(self):
        (self.component / "tracked").write_text("probe-commit\n")
        self.git(self.component, "add", "tracked")
        result = subprocess.run(
            self.git_command(self.component, "commit", "-qm", "fixture commit"),
            env=dict(os.environ, GIT_TRACE="1"),
            capture_output=True, text=True, check=True,
        )
        self.assertNotIn("git maintenance", result.stderr, result.stderr)
        self.assertNotIn("git gc", result.stderr, result.stderr)


unittest.main(argv=[sys.argv[0]], verbosity=2)
PYTEST

# The port probe budget is generous here so a loaded host never empties
# `ports`, and the probe budget (doctor, sandbox, git, gh) likewise never
# empties `sandboxes`. The knobs bound each call, not the report: with `gh`
# absent the no-gh run still executes the doctor probe, the port probe and the
# sandbox probe serially (git calls share the probe budget but are fast on the
# real repo), so the wall-clock bound is port + 2 × probe plus 3 s of slack
# (the historical 5000 ms at the former 2 s port default) and still catches a
# missing `gh` hanging the report.
export DEV_STATUS_PORT_TIMEOUT="${DEV_STATUS_PORT_TIMEOUT:-30}"
export DEV_STATUS_PROBE_TIMEOUT="${DEV_STATUS_PROBE_TIMEOUT:-30}"
no_gh_budget_ms=$(python3 -c 'import os; print(int((float(os.environ["DEV_STATUS_PORT_TIMEOUT"]) + 2 * float(os.environ["DEV_STATUS_PROBE_TIMEOUT"])) * 1000) + 3000)')

started_ms=$(python3 -c 'import time; print(time.monotonic_ns() // 1000000)')
PATH="$bin_dir" SANDBOX_STATE_DIR="$state_dir" STATUS_JSON=1 \
  bash "$script" >"$temp_dir/empty.json"
finished_ms=$(python3 -c 'import time; print(time.monotonic_ns() // 1000000)')
elapsed_ms=$((finished_ms - started_ms))
[[ "$elapsed_ms" -lt "$no_gh_budget_ms" ]] || fail "no-gh status took ${elapsed_ms}ms (expected under ${no_gh_budget_ms}ms)"
python3 - "$temp_dir/empty.json" <<'PY' || fail "empty JSON report shape was incorrect"
import json
import sys
report = json.load(open(sys.argv[1], encoding="utf-8"))
assert set(report) == {"setup", "host", "ports", "sandboxes", "repos", "docs"}
assert set(report["setup"]) == {"running", "markers"}
assert isinstance(report["setup"]["running"], bool)
assert isinstance(report["setup"]["markers"], list)
assert report["setup"]["running"] is bool(report["setup"]["markers"])
assert set(report["host"]) == {"doctorOk", "gaps", "coverageTooling", "github"}
assert report["host"]["github"]["state"] == "missing_cli"
assert isinstance(report["host"]["doctorOk"], bool)
assert isinstance(report["host"]["gaps"], list)
coverage = report["host"]["coverageTooling"]
assert set(coverage) == {"ready", "detail"}
assert isinstance(coverage["ready"], bool) and isinstance(coverage["detail"], str)
assert coverage["detail"].startswith("cargo-llvm-cov: "), coverage
assert {"DEV_PORT", "DEV_TCP_PORT", "BRIDGE_PORT", "CDP_PORT"} <= set(report["ports"])
assert report["sandboxes"] == []
assert set(report["repos"]) == {"monorepo", "intentd", "cloudlands-fe", "intent-apps", "intent-os"}
assert list(report["repos"])[0] == "monorepo"
monorepo = report["repos"]["monorepo"]
assert {"gitState", "gitErrors", "branch", "dirty", "ahead", "behind", "behindOriginMain",
        "protocolDocsStale", "protocolDocsChanged"} <= set(monorepo), monorepo
assert monorepo["gitState"] in {"readable", "error"}
assert monorepo["behindOriginMain"] is None or isinstance(monorepo["behindOriginMain"], int)
assert monorepo["protocolDocsStale"] in {None, True, False}
assert isinstance(monorepo["protocolDocsChanged"], list)
assert bool(monorepo["protocolDocsChanged"]) is (monorepo["protocolDocsStale"] is True)
for name, repo in report["repos"].items():
    assert repo["overlappingPrs"] is None, (name, repo)
    if name == "monorepo":
        continue
    assert {"branch", "dirty", "ahead", "behind", "pin", "gitlinkDirty", "behindOriginMain"} <= set(repo)
    assert repo["pin"] is None or isinstance(repo["pin"], str)
    assert repo["gitState"] in {"absent", "readable", "error"}
    assert isinstance(repo["gitErrors"], list)
    for field in ("initialized", "dirty", "gitlinkDirty"):
        assert repo[field] is None or isinstance(repo[field], bool)
    assert repo["behindOriginMain"] is None or isinstance(repo["behindOriginMain"], int)
    assert "pr" not in repo
assert report["docs"]["remoteHost"] == "AGENTS.md#developing-on-a-remote-host"
PY

cat >"$bin_dir/gh" <<'SH'
#!/usr/bin/env bash
printf '%s\n' "$*" >>"$GH_TEST_LOG"
exit 1
SH
chmod +x "$bin_dir/gh"
export GH_TEST_LOG="$temp_dir/gh.log"

# The doctor probes cargo from $CARGO_HOME/bin regardless of PATH, so an empty
# CARGO_HOME with cargo off PATH is how absence is simulated (never uninstall).
mkdir -p "$temp_dir/no-cargo"
CARGO_HOME="$temp_dir/no-cargo" PATH="$bin_dir" SANDBOX_STATE_DIR="$state_dir" STATUS_JSON=1 \
  bash "$script" >"$temp_dir/no-coverage.json"
python3 - "$temp_dir/no-coverage.json" <<'PY' || fail "coverageTooling did not report cargo-llvm-cov as absent"
import json
import sys
coverage = json.load(open(sys.argv[1], encoding="utf-8"))["host"]["coverageTooling"]
assert coverage["ready"] is False, coverage
assert coverage["detail"].startswith("cargo-llvm-cov: not installed"), coverage
PY
grep -q '^Coverage   cargo-llvm-cov not installed$' \
  <(CARGO_HOME="$temp_dir/no-cargo" PATH="$bin_dir" SANDBOX_STATE_DIR="$state_dir" bash "$script") \
  || fail "human status did not report cargo-llvm-cov as not installed"

# With the host PATH restored, coverageTooling.ready must match whether this
# host can actually run cargo-llvm-cov with llvm-tools-preview on the pinned
# toolchain: the doctor probes the channel from packages/intentd/
# rust-toolchain.toml (honoring INTENTD_DIR), which may differ from the rustup
# default; without a readable pin it falls back to the active toolchain.
host_path="${CARGO_HOME:-$HOME/.cargo}/bin:$PATH"
pinned_toolchain=$(sed -n 's/^[[:space:]]*channel[[:space:]]*=[[:space:]]*"\([^"]*\)".*/\1/p' \
  "${INTENTD_DIR:-$repo_root/packages/intentd}/rust-toolchain.toml" 2>/dev/null || true)
component_list=(rustup component list --installed)
if [[ -n "$pinned_toolchain" ]]; then
  component_list+=(--toolchain "$pinned_toolchain")
fi
expected_coverage_ready=false
if PATH="$host_path" cargo llvm-cov --version >/dev/null 2>&1 \
  && PATH="$host_path" "${component_list[@]}" 2>/dev/null | grep '^llvm-tools' >/dev/null; then
  expected_coverage_ready=true
fi

write_live_state "$state_dir/ui.json" "$$"
PATH="$bin_dir:$PATH" SANDBOX_STATE_DIR="$state_dir" STATUS_JSON=1 \
  bash "$script" >"$temp_dir/populated.json"
python3 - "$temp_dir/populated.json" "$expected_coverage_ready" <<'PY' || fail "populated sandbox report was incorrect"
import json
import sys
report = json.load(open(sys.argv[1], encoding="utf-8"))
expected_ready = sys.argv[2] == "true"
assert len(report["sandboxes"]) == 1
sandbox = report["sandboxes"][0]
assert sandbox["mode"] == "ui"
assert sandbox["supervisor"] == {"kind": "workspace-service", "id": "fixture"}
assert sandbox["health"] is None
coverage = report["host"]["coverageTooling"]
assert coverage["ready"] is expected_ready, coverage
assert coverage["detail"].startswith("cargo-llvm-cov: "), coverage
assert ("with llvm-tools-preview" in coverage["detail"]) is expected_ready, coverage
PY
if [[ "$expected_coverage_ready" == true ]]; then
  coverage_line='^Coverage   cargo-llvm-cov ready$'
else
  coverage_line='^Coverage   cargo-llvm-cov \(not installed\|installed, llvm-tools-preview missing\)$'
fi
grep -q "$coverage_line" <(PATH="$bin_dir:$PATH" SANDBOX_STATE_DIR="$state_dir" bash "$script") \
  || fail "human status did not print the Coverage line"
[[ -f "$state_dir/ui.json" ]] || fail "status removed a live fixture state file"

# Degraded probe budget: a budget too small for dev-sandbox.sh status empties
# `sandboxes` (the live fixture is still on disk) but the report exits 0.
DEV_STATUS_PROBE_TIMEOUT=0.001 PATH="$bin_dir:$PATH" SANDBOX_STATE_DIR="$state_dir" STATUS_JSON=1 \
  bash "$script" >"$temp_dir/degraded.json" || fail "status exited non-zero under a tiny DEV_STATUS_PROBE_TIMEOUT"
python3 - "$temp_dir/degraded.json" <<'PY' || fail "degraded probe budget did not empty sandboxes"
import json
import sys
report = json.load(open(sys.argv[1], encoding="utf-8"))
assert report["sandboxes"] == [], report["sandboxes"]
PY

# Rejected knob values (not a number; finite but too large for the subprocess
# and socket timeout APIs) are ignored with exactly one warning naming the
# fallback, and the report is still a complete, exit-0 JSON document. The
# probes then run under the fixed production default, so nothing here asserts
# that a live probe finished within it.
for rejected in abc 1e20; do
  DEV_STATUS_PROBE_TIMEOUT="$rejected" PATH="$bin_dir:$PATH" SANDBOX_STATE_DIR="$state_dir" STATUS_JSON=1 \
    bash "$script" >"$temp_dir/invalid-probe.json" 2>"$temp_dir/invalid-probe.err" \
    || fail "status exited non-zero under DEV_STATUS_PROBE_TIMEOUT=$rejected"
  grep -q "ignoring DEV_STATUS_PROBE_TIMEOUT='$rejected' .*; using 10\$" "$temp_dir/invalid-probe.err" \
    || fail "DEV_STATUS_PROBE_TIMEOUT=$rejected was not reported on stderr with the default: $(cat "$temp_dir/invalid-probe.err")"
  [[ "$(grep -c 'ignoring DEV_STATUS_PROBE_TIMEOUT' "$temp_dir/invalid-probe.err")" == 1 ]] \
    || fail "DEV_STATUS_PROBE_TIMEOUT=$rejected warning was not printed exactly once"
  python3 - "$temp_dir/invalid-probe.json" <<'PY' || fail "report under DEV_STATUS_PROBE_TIMEOUT=$rejected was not a complete JSON document"
import json
import sys
report = json.load(open(sys.argv[1], encoding="utf-8"))
assert set(report) == {"setup", "host", "ports", "sandboxes", "repos", "docs"}, set(report)
assert isinstance(report["sandboxes"], list), report["sandboxes"]
PY
done

cat >"$state_dir/stale.json" <<'JSON'
{"mode":"ui","pid":99999999}
JSON
PATH="$bin_dir:$PATH" SANDBOX_STATE_DIR="$state_dir" STATUS_JSON=1 \
  bash "$script" >/dev/null
[[ -f "$state_dir/stale.json" ]] || fail "read-only status removed stale sandbox state"
grep -q '^api graphql ' "$GH_TEST_LOG" || fail "gh readiness was not checked"
! grep -q '^pr ' "$GH_TEST_LOG" || fail "PR lookup ran without authenticated gh"

# Gitlink fixture: a throwaway monorepo with real submodule checkouts, so the
# pin / gitlinkDirty / behindOriginMain fields are asserted for in-sync, moved,
# lagging behind origin/main, moved HEAD with a different lag than the pin,
# missing origin/main, and uninitialized.
fixture="$temp_dir/fixture"
git_in() {
  local dir=$1
  shift
  git -c gc.auto=0 -c maintenance.auto=false -C "$dir" "$@"
}
git_fixture() { git_in "$fixture" -c protocol.file.allow=always "$@"; }
export GIT_AUTHOR_NAME=test GIT_AUTHOR_EMAIL=test@example.invalid
export GIT_COMMITTER_NAME=test GIT_COMMITTER_EMAIL=test@example.invalid
mkdir -p "$fixture/scripts"
cp "$script" "$fixture/scripts/dev-status.sh"
cp "$repo_root/scripts/github_readiness.py" "$fixture/scripts/github_readiness.py"
git init -q -b main "$fixture"
for name in intentd cloudlands-fe intent-apps intent-os; do
  git init -q -b main "$temp_dir/src-$name"
  git_in "$temp_dir/src-$name" commit -q --allow-empty -m "$name base"
  git_fixture submodule add -q "$temp_dir/src-$name" "packages/$name"
done
git_fixture commit -q -m "fixture base"
intentd_pin=$(git_fixture rev-parse --short=7 HEAD:packages/intentd)

fixture_status() {
  PATH="$bin_dir:$PATH" SANDBOX_STATE_DIR="$state_dir" STATUS_JSON=1 \
    bash "$fixture/scripts/dev-status.sh" | python3 -c '
import json, sys
repos = json.load(sys.stdin)["repos"]
print(json.dumps({k: [v["initialized"], v["pin"], v["gitlinkDirty"], v["behindOriginMain"]] for k, v in repos.items() if k != "monorepo"}, sort_keys=True))'
}
fixture_human_status() {
  PATH="$bin_dir:$PATH" SANDBOX_STATE_DIR="$state_dir" bash "$fixture/scripts/dev-status.sh"
}

in_sync=$(fixture_status)
[[ "$in_sync" == "{\"cloudlands-fe\": [true, \"$(git_fixture rev-parse --short=7 HEAD:packages/cloudlands-fe)\", false, 0], \"intent-apps\": [true, \"$(git_fixture rev-parse --short=7 HEAD:packages/intent-apps)\", false, 0], \"intent-os\": [true, \"$(git_fixture rev-parse --short=7 HEAD:packages/intent-os)\", false, 0], \"intentd\": [true, \"$intentd_pin\", false, 0]}" ]] \
  || fail "in-sync fixture reported $in_sync"

git_in "$fixture/packages/intentd" commit -q --allow-empty -m "moved off the pin"
moved=$(fixture_status)
python3 - "$moved" "$intentd_pin" <<'PY' || fail "moved gitlink fixture reported $moved"
import json, sys
repos, pin = json.loads(sys.argv[1]), sys.argv[2]
assert repos["intentd"] == [True, pin, True, 0], repos
assert repos["cloudlands-fe"][2] is False, repos
PY
grep -q "^Repo *intentd: .* gitlink=moved(pin $intentd_pin)" <(fixture_human_status) \
  || fail "human status did not flag the moved gitlink"

# Lagging: the file remote gains commits and the submodule clone fetches them,
# so its pin sits behind the (already fetched) origin/main without any fetch
# by the status script itself.
for n in 1 2 3; do
  git_in "$temp_dir/src-cloudlands-fe" commit -q --allow-empty -m "upstream $n"
done
git_in "$fixture/packages/cloudlands-fe" -c protocol.file.allow=always fetch -q origin
lagging=$(fixture_status)
python3 - "$lagging" <<'PY' || fail "lagging fixture reported $lagging"
import json, sys
repos = json.loads(sys.argv[1])
assert repos["cloudlands-fe"][3] == 3, repos
assert repos["cloudlands-fe"][2] is False, repos
assert repos["intentd"][3] == 0, repos
PY
fixture_human_status >"$temp_dir/lagging.txt"
grep -q '^Repo *cloudlands-fe: .* behind-origin/main=3' "$temp_dir/lagging.txt" \
  || fail "human status did not print the cloudlands-fe lag token"
grep -q '^Repo *intentd: .* behind-origin/main=0' "$temp_dir/lagging.txt" \
  || fail "human status did not print behind-origin/main=0 for the in-sync intentd"
grep -A1 '^Repo *cloudlands-fe: ' "$temp_dir/lagging.txt" \
  | grep '^ *checked-out HEAD is 3 commit(s) behind origin/main — branch component work from origin/main' >/dev/null \
  || fail "human status did not print the lag hint under cloudlands-fe"
[[ "$(grep -c 'commit(s) behind origin/main' "$temp_dir/lagging.txt")" == 1 ]] \
  || fail "lag hint count was not exactly one in: $(cat "$temp_dir/lagging.txt")"

# Moved HEAD: the submodule checks out one of the fetched commits, so the count
# follows the checked-out HEAD (2 behind) rather than the recorded pin (3 behind).
cloudlands_pin=$(git_fixture rev-parse --short=7 HEAD:packages/cloudlands-fe)
git -C "$fixture/packages/cloudlands-fe" checkout -q --detach refs/remotes/origin/main~2
moved_head=$(fixture_status)
python3 - "$moved_head" "$cloudlands_pin" <<'PY' || fail "moved HEAD fixture reported $moved_head"
import json, sys
repos, pin = json.loads(sys.argv[1]), sys.argv[2]
assert repos["cloudlands-fe"] == [True, pin, True, 2], repos
PY
fixture_human_status >"$temp_dir/moved-head.txt"
grep -q "^Repo *cloudlands-fe: .* gitlink=moved(pin $cloudlands_pin) behind-origin/main=2" "$temp_dir/moved-head.txt" \
  || fail "human status did not print the moved gitlink with the HEAD-relative lag"
grep -A1 '^Repo *cloudlands-fe: ' "$temp_dir/moved-head.txt" \
  | grep '^ *checked-out HEAD is 2 commit(s) behind origin/main — branch component work from origin/main' >/dev/null \
  || fail "human status did not print the HEAD-relative lag hint under cloudlands-fe"
git_fixture submodule update -q --checkout packages/cloudlands-fe

# Missing ref: without refs/remotes/origin/main the count is unknown (null),
# rendered as "-", and the script still exits 0.
git -C "$fixture/packages/intentd" update-ref -d refs/remotes/origin/main
missing_ref=$(fixture_status)
python3 - "$missing_ref" <<'PY' || fail "missing origin/main fixture reported $missing_ref"
import json, sys
repos = json.loads(sys.argv[1])
assert repos["intentd"][3] is None, repos
assert repos["cloudlands-fe"][3] == 3, repos
PY
grep -q '^Repo *intentd: .* behind-origin/main=-' <(fixture_human_status) \
  || fail "human status did not print behind-origin/main=- for the missing ref"

git_fixture submodule deinit -q -f packages/cloudlands-fe
deinit=$(fixture_status)
python3 - "$deinit" <<'PY' || fail "uninitialized fixture reported $deinit"
import json, sys
repos = json.loads(sys.argv[1])
assert repos["cloudlands-fe"][0] is False and repos["cloudlands-fe"][2] is False, repos
assert isinstance(repos["cloudlands-fe"][1], str), repos
assert repos["cloudlands-fe"][3] is None, repos
PY

# Monorepo root: the checkout itself is compared with its already-fetched
# origin/main, and protocolDocsStale flags docs/protocol paths main changed since
# the merge-base (stale contract docs misled a review in workspace any-detect).
# The branch's own protocol edits never count.
fixture_monorepo() {
  PATH="$bin_dir:$PATH" SANDBOX_STATE_DIR="$state_dir" STATUS_JSON=1 \
    bash "$fixture/scripts/dev-status.sh" | python3 -c '
import json, sys
m = json.load(sys.stdin)["repos"]["monorepo"]
assert m["gitState"] == "readable" and m["branch"] == "main", m
print(json.dumps([m["behindOriginMain"], m["protocolDocsStale"], m["protocolDocsChanged"]]))'
}
monorepo_human() {
  fixture_human_status >"$temp_dir/monorepo.txt"
  grep -A1 '^Repo *monorepo: ' "$temp_dir/monorepo.txt"
}
expect_monorepo() {
  local got
  got=$(fixture_monorepo)
  [[ "$got" == "$1" ]] || fail "monorepo fixture ($2) reported $got, expected $1"
}
warning_re='WARNING: docs/protocol changed on origin/main since this checkout'
hint_re='monorepo checkout is [0-9]* commit(s) behind origin/main'

expect_monorepo '[null, null, []]' "missing origin/main"
monorepo_human | grep '^Repo *monorepo: main .* behind-origin/main=- protocol-docs=-$' >/dev/null \
  || fail "human status did not print the unknown monorepo lag: $(cat "$temp_dir/monorepo.txt")"
! grep -Eq "$warning_re|$hint_re" "$temp_dir/monorepo.txt" || fail "unknown lag printed a monorepo hint"

base=$(git_fixture rev-parse HEAD)
git_fixture update-ref refs/remotes/origin/main "$base"
expect_monorepo '[0, false, []]' "in sync"
monorepo_human | tail -n1 | grep '^Repo *intentd: ' >/dev/null \
  || fail "in-sync monorepo row was not followed by the intentd row: $(cat "$temp_dir/monorepo.txt")"
! grep -Eq "$warning_re|$hint_re" "$temp_dir/monorepo.txt" \
  || fail "in-sync monorepo printed a hint: $(cat "$temp_dir/monorepo.txt")"
grep -q '^Repo *monorepo: main .* behind-origin/main=0 protocol-docs=current$' "$temp_dir/monorepo.txt" \
  || fail "human status did not print the in-sync monorepo row"

git_fixture switch -q -c upstream
git_fixture commit -q --allow-empty -m "upstream unrelated"
unrelated=$(git_fixture rev-parse HEAD)
mkdir -p "$fixture/docs/protocol"
printf 'contract v2\n' >"$fixture/docs/protocol/agent-workers.md"
git_fixture add docs/protocol/agent-workers.md
git_fixture commit -q -m "upstream protocol change"
protocol=$(git_fixture rev-parse HEAD)
git_fixture switch -q main
git_fixture branch -q -D upstream

git_fixture update-ref refs/remotes/origin/main "$unrelated"
expect_monorepo '[1, false, []]' "behind without protocol changes"
monorepo_human | tail -n1 | grep '^ *monorepo checkout is 1 commit(s) behind origin/main — read docs from origin/main' >/dev/null \
  || fail "human status did not print the monorepo lag hint: $(cat "$temp_dir/monorepo.txt")"
! grep -q "$warning_re" "$temp_dir/monorepo.txt" || fail "unchanged protocol docs printed the stale warning"

git_fixture update-ref refs/remotes/origin/main "$protocol"
expect_monorepo '[2, true, ["docs/protocol/agent-workers.md"]]' "behind with a protocol change"
monorepo_human >/dev/null
grep -q '^Repo *monorepo: main .* behind-origin/main=2 protocol-docs=stale$' "$temp_dir/monorepo.txt" \
  || fail "human status did not flag stale protocol docs: $(cat "$temp_dir/monorepo.txt")"
grep -A1 '^Repo *monorepo: ' "$temp_dir/monorepo.txt" | tail -n1 \
  | grep -F "$warning_re (1 file(s): docs/protocol/agent-workers.md) — read the contract with 'git show origin/main:docs/protocol/<file>' or update the branch ('git merge origin/main')" >/dev/null \
  || fail "human status did not print the stale protocol warning: $(cat "$temp_dir/monorepo.txt")"
! grep -q "$hint_re" "$temp_dir/monorepo.txt" || fail "stale protocol docs printed the plain lag hint too"
[[ "$(grep -c "$warning_re" "$temp_dir/monorepo.txt")" == 1 ]] || fail "stale warning was not printed exactly once"

# Branch-local protocol edits are intentional, not staleness.
mkdir -p "$fixture/docs/protocol"
printf 'local draft\n' >"$fixture/docs/protocol/local.md"
git_fixture add docs/protocol/local.md
git_fixture commit -q -m "branch protocol edit"
git_fixture update-ref refs/remotes/origin/main "$unrelated"
expect_monorepo '[1, false, []]' "branch-local protocol edit"
git_fixture update-ref refs/remotes/origin/main "$protocol"
expect_monorepo '[2, true, ["docs/protocol/agent-workers.md"]]' "branch-local edit with upstream change"
git_fixture update-ref -d refs/remotes/origin/main

# Setup marker: the daemon keeps <worktree>/.intent/setup-<uuid>.sh in place
# only while the workspace setup script runs, so its presence flags the whole
# report as provisional; unrelated .intent files never trigger it.
fixture_setup() {
  PATH="$bin_dir:$PATH" SANDBOX_STATE_DIR="$state_dir" STATUS_JSON=1 \
    bash "$fixture/scripts/dev-status.sh" | python3 -c 'import json, sys; print(json.dumps(json.load(sys.stdin)["setup"], sort_keys=True))'
}
banner='^SETUP SCRIPT STILL RUNNING — status below is provisional'
mkdir -p "$fixture/.intent"
printf '{}\n' >"$fixture/.intent/config.json"
printf '#!/bin/sh\n' >"$fixture/.intent/setup-wrapper-0123456789abcdef0123456789abcdef.cmd"
idle=$(fixture_setup)
[[ "$idle" == '{"markers": [], "running": false}' ]] || fail "idle setup fixture reported $idle"
fixture_human_status >"$temp_dir/idle.txt"
! grep -q "$banner" "$temp_dir/idle.txt" || fail "human status printed the provisional banner without a setup marker"
[[ "$(head -n1 "$temp_dir/idle.txt")" == "Intent worktree status" ]] \
  || fail "human status did not start with the header when idle: $(head -n1 "$temp_dir/idle.txt")"

marker=".intent/setup-0123456789abcdef0123456789abcdef.sh"
printf '#!/bin/sh\nsleep 60\n' >"$fixture/$marker"
running=$(fixture_setup)
[[ "$running" == "{\"markers\": [\"$marker\"], \"running\": true}" ]] || fail "running setup fixture reported $running"
fixture_human_status >"$temp_dir/running.txt"
[[ "$(head -n1 "$temp_dir/running.txt")" == "SETUP SCRIPT STILL RUNNING — status below is provisional ($marker)" ]] \
  || fail "human status did not lead with the provisional banner: $(head -n1 "$temp_dir/running.txt")"
grep -q '^Intent worktree status$' "$temp_dir/running.txt" || fail "provisional status dropped the regular report"

rm "$fixture/$marker"
after=$(fixture_setup)
[[ "$after" == '{"markers": [], "running": false}' ]] || fail "setup fixture after marker removal reported $after"
! grep -q "$banner" <(fixture_human_status) || fail "human status kept the provisional banner after the marker was removed"

# Overlapping open PRs: with gh signed in, each repo whose branch changes
# files versus origin/main (commits, worktree edits, untracked files) lists the
# other open PRs into main that edit one of them (cloudlands-fe#5331 was ejected
# from the merge queue behind #5332, which edited the same files). The fixture's
# intentd and monorepo have no origin/main and cloudlands-fe is uninitialized,
# so they stay unchecked (null).
gh_ready_bin="$temp_dir/gh-ready"
export GH_PR_FIXTURES="$temp_dir/gh-prs" GH_READY_LOG="$temp_dir/gh-ready.log"
mkdir -p "$gh_ready_bin" "$GH_PR_FIXTURES"
cat >"$gh_ready_bin/gh" <<'SH'
#!/usr/bin/env bash
printf '%s|%s\n' "$(basename "$PWD")" "$*" >>"$GH_READY_LOG"
case "$1 $2" in
  "api user") printf 'HTTP/2.0 200 OK\n\n{"login":"fixture"}\n' ;;
  "api graphql")
    if [[ " $* " == *"ListOpenPrFiles"* ]]; then
      if [[ -f "$GH_PR_FIXTURES/$(basename "$PWD").no-mq" && " $* " == *"isInMergeQueue"* ]]; then
        printf "GraphQL: Field 'isInMergeQueue' doesn't exist on type 'PullRequest'\n" >&2
        exit 1
      fi
      cat "$GH_PR_FIXTURES/$(basename "$PWD").json" || exit 1
    else
      printf 'HTTP/2.0 200 OK\n\n{"data":{"viewer":{"login":"fixture"}}}\n'
    fi ;;
  "pr list")
    if [[ " $* " == *" --head "* ]]; then
      head=$(sed -E 's/.* --head ([^ ]+) .*/\1/' <<<" $* ")
      cat "$GH_PR_FIXTURES/head-${head//\//_}.json" 2>/dev/null || echo '[]'
    else
      exit 1
    fi ;;
  *) exit 1 ;;
esac
SH
chmod +x "$gh_ready_bin/gh"
overlap_status() {
  PATH="$gh_ready_bin:$bin_dir:$PATH" SANDBOX_STATE_DIR="$state_dir" STATUS_JSON=1 \
    bash "$fixture/scripts/dev-status.sh" | python3 -c '
import json, sys
repos = json.load(sys.stdin)["repos"]
print(json.dumps({k: v["overlappingPrs"] for k, v in repos.items()}, sort_keys=True))'
}
overlap_human() {
  PATH="$gh_ready_bin:$bin_dir:$PATH" SANDBOX_STATE_DIR="$state_dir" bash "$fixture/scripts/dev-status.sh"
}
cat >"$GH_PR_FIXTURES/intent-apps.json" <<'JSON'
{"data":{"repository":{"pullRequests":{"nodes":[
  {"number":12,"title":"lint once for ratchet suites","url":"https://example.invalid/12","headRefName":"ratchet","isCrossRepository":false,"isInMergeQueue":true,"mergeQueueEntry":{"position":1},"files":{"nodes":[{"path":"shared.txt"},{"path":"other.txt"}]}},
  {"number":11,"title":"\u001b[31mwip\u001b[0m edits","url":"https://example.invalid/11","headRefName":"wip","isCrossRepository":false,"isInMergeQueue":false,"mergeQueueEntry":null,"files":{"nodes":[{"path":"wip.txt"}]}},
  {"number":13,"title":"unrelated","url":"https://example.invalid/13","headRefName":"other","isCrossRepository":false,"isInMergeQueue":false,"mergeQueueEntry":null,"files":{"nodes":[{"path":"unrelated.txt"}]}},
  {"number":14,"title":"this branch","url":"https://example.invalid/14","headRefName":"feature","isCrossRepository":false,"isInMergeQueue":false,"mergeQueueEntry":null,"files":{"nodes":[{"path":"shared.txt"}]}},
  {"number":15,"title":"fork with the same branch name","url":"https://example.invalid/15","headRefName":"feature","isCrossRepository":true,"isInMergeQueue":true,"mergeQueueEntry":null,"files":{"nodes":[{"path":"shared.txt"}]}}
]}}}}
JSON
printf '{"data":{"repository":{"pullRequests":{"nodes":[{"number":20,"title":"elsewhere","url":"https://example.invalid/20","headRefName":"x","isCrossRepository":false,"isInMergeQueue":false,"mergeQueueEntry":null,"files":{"nodes":[{"path":"elsewhere.txt"}]}}]}}}}\n' \
  >"$GH_PR_FIXTURES/intent-os.json"

: >"$GH_READY_LOG"
clean=$(overlap_status)
[[ "$clean" == '{"cloudlands-fe": null, "intent-apps": [], "intent-os": [], "intentd": null, "monorepo": null}' ]] \
  || fail "overlap fixture without changes reported $clean"
! grep -q '|api graphql .*ListOpenPrFiles' "$GH_READY_LOG" || fail "overlap check called gh for a branch without changes: $(cat "$GH_READY_LOG")"
! grep -q 'OVERLAP\|overlapping open PRs' <(overlap_human) || fail "human status printed an overlap without changes"

git_in "$fixture/packages/intent-apps" switch -q -c feature
printf 'shared\n' >"$fixture/packages/intent-apps/shared.txt"
git_in "$fixture/packages/intent-apps" add shared.txt
git_in "$fixture/packages/intent-apps" commit -q -m "edit shared"
printf 'wip\n' >"$fixture/packages/intent-apps/wip.txt"
printf 'solo\n' >"$fixture/packages/intent-os/solo.txt"
overlapping=$(overlap_status)
python3 - "$overlapping" <<'PY' || fail "overlap fixture reported $overlapping"
import json, sys
repos = json.loads(sys.argv[1])
assert repos["intent-os"] == [], repos
assert repos["intent-apps"] == [
    {"number": 11, "title": "wip edits", "url": "https://example.invalid/11", "files": ["wip.txt"], "isInMergeQueue": False, "mergeQueuePosition": None},
    {"number": 12, "title": "lint once for ratchet suites", "url": "https://example.invalid/12", "files": ["shared.txt"], "isInMergeQueue": True, "mergeQueuePosition": 1},
    {"number": 15, "title": "fork with the same branch name", "url": "https://example.invalid/15", "files": ["shared.txt"], "isInMergeQueue": True, "mergeQueuePosition": None},
], repos["intent-apps"]
PY
grep -q '^intent-apps|api graphql .*ListOpenPrFiles.*isInMergeQueue' "$GH_READY_LOG" || fail "overlap check did not query intent-apps open PRs via GraphQL"
overlap_human >"$temp_dir/overlap.txt"
grep -A4 '^Repo *intent-apps: ' "$temp_dir/overlap.txt" >"$temp_dir/overlap-apps.txt"
grep -q '^ *OVERLAP: 3 open PR(s) edit files this branch changes — rebase onto them, coordinate, or wait before enqueueing:$' "$temp_dir/overlap-apps.txt" \
  || fail "human status did not print the overlap header under intent-apps: $(cat "$temp_dir/overlap.txt")"
grep -q '^ *#11 wip edits (1 shared: wip.txt)$' "$temp_dir/overlap-apps.txt" \
  || fail "human status did not keep unqueued PR #11 plain: $(cat "$temp_dir/overlap.txt")"
grep -q '^ *#12 \[in merge queue at position 1\] lint once for ratchet suites (1 shared: shared.txt)$' "$temp_dir/overlap-apps.txt" \
  || fail "human status did not list queued PR #12 with its position: $(cat "$temp_dir/overlap.txt")"
grep -q '^ *#15 \[in merge queue\] fork with the same branch name (1 shared: shared.txt)$' "$temp_dir/overlap-apps.txt" \
  || fail "human status did not list queued PR #15 without position: $(cat "$temp_dir/overlap.txt")"
! grep -q '#13\|#14' "$temp_dir/overlap.txt" || fail "human status listed a non-overlapping or own PR"
[[ "$(grep -c 'OVERLAP' "$temp_dir/overlap.txt")" == 1 ]] || fail "overlap header was not printed exactly once"

# Older GHES fallback: when the host rejects merge-queue fields, dev-status
# retries once without them and leaves queue fields null.
touch "$GH_PR_FIXTURES/intent-apps.no-mq"
cat >"$GH_PR_FIXTURES/intent-apps.json.saved" <"$GH_PR_FIXTURES/intent-apps.json"
cat >"$GH_PR_FIXTURES/intent-apps.json" <<'JSON'
{"data":{"repository":{"pullRequests":{"nodes":[
  {"number":12,"title":"lint once for ratchet suites","url":"https://example.invalid/12","headRefName":"ratchet","isCrossRepository":false,"files":{"nodes":[{"path":"shared.txt"}]}}
]}}}}
JSON
: >"$GH_READY_LOG"
fallback=$(overlap_status)
python3 - "$fallback" <<'PY' || fail "older-GHES overlap fallback reported $fallback"
import json, sys
apps = json.loads(sys.argv[1])["intent-apps"]
assert apps == [
    {"number": 12, "title": "lint once for ratchet suites", "url": "https://example.invalid/12", "files": ["shared.txt"], "isInMergeQueue": None, "mergeQueuePosition": None},
], apps
PY
[[ "$(grep -c '^intent-apps|api graphql .*ListOpenPrFiles' "$GH_READY_LOG")" == 2 ]] \
  || fail "older-GHES fallback did not retry once without merge-queue fields: $(cat "$GH_READY_LOG")"
rm "$GH_PR_FIXTURES/intent-apps.no-mq"
mv "$GH_PR_FIXTURES/intent-apps.json.saved" "$GH_PR_FIXTURES/intent-apps.json"

rm "$GH_PR_FIXTURES/intent-os.json"
failed=$(overlap_status)
python3 - "$failed" <<'PY' || fail "failed overlap check reported $failed"
import json, sys
repos = json.loads(sys.argv[1])
assert repos["intent-os"] is None and len(repos["intent-apps"]) == 3, repos
PY
grep -A1 '^Repo *intent-os: ' <(overlap_human) | grep '^ *overlapping open PRs: check failed' >/dev/null \
  || fail "human status did not flag the failed overlap check under intent-os"

# Remote workspaces check out intent/agent-<uuid> tracking a differently named
# remote branch (here origin/feature, never fetched): the PR for that remote
# branch is this branch's PR, not an overlap, while a fork with the same name
# still overlaps. gh lists the newer same-named fork PR first; it is not ours.
# The local name matches only a fork PR, so the lookup falls through to the
# upstream name.
cat >"$GH_PR_FIXTURES/head-feature.json" <<'JSON'
[{"number":15,"url":"https://example.invalid/15","state":"OPEN","isCrossRepository":true,"statusCheckRollup":[]},
 {"number":14,"url":"https://example.invalid/14","state":"OPEN","isCrossRepository":false,"statusCheckRollup":[]}]
JSON
printf '[{"number":16,"url":"https://example.invalid/16","state":"OPEN","isCrossRepository":true,"statusCheckRollup":[]}]\n' \
  >"$GH_PR_FIXTURES/head-intent_agent-0123.json"
git -C "$fixture/packages/intent-apps" switch -q -c intent/agent-0123
git -C "$fixture/packages/intent-apps" config branch.intent/agent-0123.remote origin
git -C "$fixture/packages/intent-apps" config branch.intent/agent-0123.merge refs/heads/feature
: >"$GH_READY_LOG"
tracked=$(PATH="$gh_ready_bin:$bin_dir:$PATH" SANDBOX_STATE_DIR="$state_dir" STATUS_JSON=1 \
  bash "$fixture/scripts/dev-status.sh")
python3 - "$tracked" <<'PY' || fail "tracked-branch fixture reported $tracked"
import json, sys
apps = json.loads(sys.argv[1])["repos"]["intent-apps"]
assert apps["branch"] == "intent/agent-0123", apps
assert [pr["number"] for pr in apps["overlappingPrs"]] == [11, 12, 15], apps["overlappingPrs"]
assert apps["pr"]["number"] == 14, apps
PY
grep -q '^intent-apps|pr list --head intent/agent-0123 ' "$GH_READY_LOG" \
  || fail "PR lookup skipped the local branch name: $(cat "$GH_READY_LOG")"
grep -q '^intent-apps|pr list --head feature ' "$GH_READY_LOG" \
  || fail "PR lookup skipped the tracked upstream branch name: $(cat "$GH_READY_LOG")"
grep '^intent-apps|pr list --head ' "$GH_READY_LOG" | grep -v -- '--limit 20 .*isCrossRepository' \
  && fail "PR lookup can no longer skip fork PRs past the first row: $(cat "$GH_READY_LOG")"

# A fork upstream, or a branch cut from origin/main, must not claim the
# same-named origin PR as this branch's own, so #14 overlaps again, and the
# local name's fork-only match (#16) reports no PR.
for upstream in "fork feature" "origin main"; do
  read -r remote merge <<<"$upstream"
  git -C "$fixture/packages/intent-apps" config branch.intent/agent-0123.remote "$remote"
  git -C "$fixture/packages/intent-apps" config branch.intent/agent-0123.merge "refs/heads/$merge"
  : >"$GH_READY_LOG"
  other=$(PATH="$gh_ready_bin:$bin_dir:$PATH" SANDBOX_STATE_DIR="$state_dir" STATUS_JSON=1 \
    bash "$fixture/scripts/dev-status.sh")
  python3 - "$other" <<'PY' || fail "$upstream upstream fixture reported $other"
import json, sys
apps = json.loads(sys.argv[1])["repos"]["intent-apps"]
assert [pr["number"] for pr in apps["overlappingPrs"]] == [11, 12, 14, 15], apps["overlappingPrs"]
assert "pr" not in apps, apps
PY
  [[ "$(grep -c '^intent-apps|pr list --head ' "$GH_READY_LOG")" == 1 ]] \
    || fail "$upstream upstream queried more than the local branch: $(cat "$GH_READY_LOG")"
done

echo "dev-status tests passed (no-gh ${elapsed_ms}ms)"
