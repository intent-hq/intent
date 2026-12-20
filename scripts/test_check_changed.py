"""Exercise `make check-changed` and scripts/check_changed.py against fixture repos."""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import check_changed  # noqa: E402
from intentd_checkout import skip_unless_intentd  # noqa: E402
from make_fixture_env import fixture_env  # noqa: E402

GIT_ENV = {
    "GIT_AUTHOR_NAME": "test",
    "GIT_AUTHOR_EMAIL": "test@example.invalid",
    "GIT_COMMITTER_NAME": "test",
    "GIT_COMMITTER_EMAIL": "test@example.invalid",
    "GIT_CONFIG_GLOBAL": os.devnull,
    "GIT_CONFIG_NOSYSTEM": "1",
}

EDGES_STUB = """#!/usr/bin/env bash
printf '%s\\n' "$*" >>"$EDGES_LOG"
if [[ -n "${EDGES_STUB_EXIT-}" ]]; then
  echo "stubbed edges error" >&2
  exit "$EDGES_STUB_EXIT"
fi
printf '%b' "${EDGES_STUB_OUTPUT-}"
"""

CARGO_STUB = f"#!{sys.executable} -S\n" + r'''
import json, os, sys
args = sys.argv[1:]
with open(os.environ["CARGO_LOG"], "a") as handle:
    handle.write(json.dumps({
        "cwd": os.getcwd(),
        "args": args,
        "compact": os.environ.get("COMPACT"),
        "incremental": os.environ.get("CARGO_INCREMENTAL"),
    }) + "\n")
if args[:1] == ["fmt"] and os.environ.get("CARGO_FMT_EXIT"):
    sys.exit(int(os.environ["CARGO_FMT_EXIT"]))
if args[:1] == ["clippy"] and os.environ.get("CARGO_CLIPPY_EXIT"):
    sys.exit(int(os.environ["CARGO_CLIPPY_EXIT"]))
if (
    args[:1] == ["clippy"]
    and os.environ.get("CARGO_FEATURE_CLIPPY_EXIT")
    and "--features" in args
):
    sys.exit(int(os.environ["CARGO_FEATURE_CLIPPY_EXIT"]))
'''

MAKE_STUB = """#!/usr/bin/env bash
printf '%s\\n' "INTENTD_TREE_CHECKED=${INTENTD_TREE_CHECKED-}" >>"$MAKE_STUB_LOG"
printf '%s\\n' "$@" >>"$MAKE_STUB_LOG"
"""

DEFAULT_EDGES = (
    "mid-lib\tcore-lib\n"
    "cycle-a\tmid-lib\n"
    "cycle-b\tmid-lib\n"
    "cycle-a\tcycle-b\n"
    "cycle-b\tcycle-a\n"
    "leaf-bin\tmid-lib\n"
    "intentd\tintent-store\n"
    "intentd-server\tintent-store\n"
    "intentd-router\tintent-store\n"
)


class CheckChangedFixture(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        # Path with a space and an apostrophe proves recipe quoting holds.
        self.base_tmp = Path(os.path.realpath(temporary.name))
        self.root = self.base_tmp / "mono's root"
        self.intentd = self.root / "packages" / "intentd"
        (self.root / "scripts").mkdir(parents=True)
        (self.intentd / "scripts").mkdir(parents=True)

        shutil.copy(ROOT / "Makefile", self.root / "Makefile")
        for name in ("check_changed.py", "gate_storage.py", "intentd_tree_preflight.py", "resumable_nextest.py", "shared_build_dir.py"):
            shutil.copy(ROOT / "scripts" / name, self.root / "scripts" / name)
        shutil.copytree(
            ROOT / "scripts" / "_vendor",
            self.root / "scripts" / "_vendor",
            ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
        )

        edges_script = self.intentd / "scripts" / "changed-tests.sh"
        edges_script.write_text(EDGES_STUB)
        edges_script.chmod(0o755)

        files = {
            "Cargo.toml": '[workspace]\nmembers = ["crates/*"]\n',
            "Cargo.lock": "# lock\n",
            "rust-toolchain.toml": '[toolchain]\nchannel = "1.96.0"\n',
            "README.md": "# intentd\n",
            "scripts/helper.sh": "#!/bin/sh\n",
            "crates/core-lib/Cargo.toml": '[package]\nname = "core-lib"\n',
            "crates/core-lib/src/lib.rs": "pub fn core() {}\n",
            "crates/core-lib/tests/t.rs": "#[test] fn t() {}\n",
            "crates/mid-lib/Cargo.toml": '[package]\nname = "mid-lib"\n',
            "crates/mid-lib/src/lib.rs": "pub fn mid() {}\n",
            "crates/mid-lib/src/main.rs": "fn main() {}\n",
            "crates/mid-lib/src/bin/tool.rs": "fn main() {}\n",
            "crates/mid-lib/tests/t.rs": "#[test] fn t() {}\n",
            "crates/cycle-a/Cargo.toml": '[package]\nname = "cycle-a"\n',
            "crates/cycle-a/src/lib.rs": "pub fn a() {}\n",
            "crates/cycle-b/Cargo.toml": '[package]\nname = "cycle-b"\n',
            "crates/cycle-b/src/lib.rs": "pub fn b() {}\n",
            "crates/leaf-bin/Cargo.toml": '[package]\nname = "leaf-bin"\n',
            "crates/leaf-bin/src/main.rs": "fn main() {}\n",
            "crates/sitter-like/Cargo.toml": '[package]\nname = "sitter-like"\n',
            "crates/sitter-like/src/lib.rs": "pub fn sitter() {}\n",
            "crates/sitter-like/src/main.rs": "fn main() {}\n",
            "crates/sitter-like/tests/t.rs": "#[test] fn t() {}\n",
            "crates/intent-store/Cargo.toml": '[package]\nname = "intent-store"\n[features]\npostgres = []\n',
            "crates/intent-store/src/lib.rs": "pub fn store() {}\n",
            "crates/intent-store/src/postgres/mod.rs": "pub fn pg() {}\n",
            "crates/intent-store/tests/pg.rs": "#[test] fn pg_test() {}\n",
            "crates/intentd-server/Cargo.toml": '[package]\nname = "intentd-server"\n[features]\npostgres = []\n',
            "crates/intentd-server/src/main.rs": "fn main() {}\n",
            "crates/intentd-router/Cargo.toml": '[package]\nname = "intentd-router"\n[features]\npostgres = []\n',
            "crates/intentd-router/src/main.rs": "fn main() {}\n",
            "crates/intentd/Cargo.toml": '[package]\nname = "intentd"\n[features]\nrepository-test-fixtures = []\n',
            "crates/intentd/src/main.rs": "fn main() {}\n",
            "crates/intentd/tests/e2e_wss_gitlab_auth.rs": "#[test] fn auth() {}\n",
        }
        for relative, content in files.items():
            path = self.intentd / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content)

        self.bin = self.base_tmp / "bin"
        self.bin.mkdir()
        cargo = self.bin / "cargo"
        cargo.write_text(CARGO_STUB)
        cargo.chmod(0o755)
        make_stub = self.bin / "make-stub"
        make_stub.write_text(MAKE_STUB)
        make_stub.chmod(0o755)
        self.make_stub = make_stub

        self.cargo_log = self.base_tmp / "cargo.jsonl"
        self.edges_log = self.base_tmp / "edges.log"
        self.make_stub_log = self.base_tmp / "make-stub.log"

        self.env = fixture_env(
            **GIT_ENV,
            CARGO_LOG=str(self.cargo_log),
            EDGES_LOG=str(self.edges_log),
            MAKE_STUB_LOG=str(self.make_stub_log),
            EDGES_STUB_OUTPUT=DEFAULT_EDGES,
        )

        self.git(self.intentd, "init", "-q", "-b", "main")
        self.git(self.intentd, "add", "-A")
        self.git(self.intentd, "commit", "-q", "-m", "base")
        self.git(self.intentd, "update-ref", "refs/remotes/origin/main", "HEAD")

        self.git(self.root, "init", "-q", "-b", "main")
        self.git(self.root, "-c", "advice.addEmbeddedRepo=false", "add", "packages/intentd")
        self.git(self.root, "commit", "-q", "-m", "pin")

    def git(self, repo: Path, *args: str) -> str:
        run = subprocess.run(
            ["git", "-C", str(repo), *args],
            env=self.env, text=True, capture_output=True, check=True,
        )
        return run.stdout.strip()

    def run_make(self, *args: str, env: dict[str, str] | None = None):
        for log_file in (self.cargo_log, self.edges_log, self.make_stub_log):
            log_file.unlink(missing_ok=True)
        run = subprocess.run(
            ["make", "--no-print-directory", "-C", str(self.root), "check-changed",
             *args, f"CARGO_BIN_DIR={self.bin}", "RUSTUP_CARGO="],
            env={**self.env, **(env or {})},
            text=True, capture_output=True, timeout=60,
        )
        cargo_calls = (
            [json.loads(line) for line in self.cargo_log.read_text().splitlines()]
            if self.cargo_log.exists() else []
        )
        edges_calls = self.edges_log.read_text().splitlines() if self.edges_log.exists() else []
        make_calls = self.make_stub_log.read_text().splitlines() if self.make_stub_log.exists() else []
        return run, cargo_calls, edges_calls, make_calls


class CheckChangedTargetTests(CheckChangedFixture):
    def test_no_rust_changes_is_a_noop_without_cargo(self):
        (self.intentd / "README.md").write_text("# changed\n")
        (self.intentd / "scripts/helper.sh").write_text("#!/bin/sh\necho hi\n")
        run, cargo_calls, edges_calls, _ = self.run_make()
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertIn("nothing to check (no Rust crate changes vs origin/main)", run.stdout)
        self.assertEqual(cargo_calls, [])
        self.assertEqual(edges_calls, [])

    def test_standalone_crate_runs_fmt_and_compact_clippy_only_for_that_crate(self):
        (self.intentd / "crates/sitter-like/src/lib.rs").write_text("pub fn sitter() -> i32 { 1 }\n")
        run, cargo_calls, edges_calls, _ = self.run_make()
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertIn("[check-changed] changed crates: sitter-like", run.stdout)
        self.assertNotIn("dependents:", run.stdout)
        self.assertEqual(edges_calls, ["--print-edges"])
        self.assertEqual(len(cargo_calls), 2, cargo_calls)
        self.assertEqual(cargo_calls[0]["args"], ["fmt", "--check"])
        self.assertEqual(cargo_calls[0]["cwd"], str(self.intentd))
        clippy = cargo_calls[1]
        self.assertEqual(clippy["cwd"], str(self.intentd))
        self.assertEqual(clippy["incremental"], "0")
        self.assertEqual(
            clippy["args"][:7],
            ["clippy", "--no-deps", "-p", "sitter-like", "--all-targets", "--jobs", "-2"],
        )
        self.assertIn("--config", clippy["args"])
        self.assertEqual(clippy["args"][-3:], ["--", "-D", "warnings"])

    def test_compact_zero_runs_clippy_without_compact_overrides(self):
        (self.intentd / "crates/sitter-like/src/lib.rs").write_text("pub fn sitter() -> i32 { 2 }\n")
        run, cargo_calls, _, _ = self.run_make("COMPACT=0", "BUILD_JOBS=4")
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertEqual(len(cargo_calls), 2, cargo_calls)
        self.assertEqual(
            cargo_calls[1]["args"],
            ["clippy", "--no-deps", "-p", "sitter-like", "--all-targets",
             "--jobs", "4", "--", "-D", "warnings"],
        )
        self.assertNotIn("--config", cargo_calls[1]["args"])
        self.assertIsNone(cargo_calls[1]["incremental"])

    def test_test_only_and_bin_only_changes_do_not_propagate_to_dependents(self):
        for rel, crate in (
            ("crates/core-lib/tests/t.rs", "core-lib"),
            ("crates/mid-lib/src/main.rs", "mid-lib"),
            ("crates/mid-lib/src/bin/tool.rs", "mid-lib"),
        ):
            with self.subTest(path=rel):
                self.git(self.intentd, "checkout", "--", ".")
                (self.intentd / rel).write_text("// touched\n")
                run, cargo_calls, edges_calls, _ = self.run_make("DRY_RUN=1")
                self.assertEqual(run.returncode, 0, run.stderr)
                self.assertEqual(cargo_calls, [])
                self.assertEqual(edges_calls, [])
                self.assertIn(f"[check-changed] changed crates: {crate}", run.stdout)
                self.assertNotIn("dependents:", run.stdout)
                self.assertIn(
                    f"cargo clippy --no-deps -p {crate} --all-targets --jobs -2 -- -D warnings",
                    run.stdout,
                )

    def test_lib_change_propagates_transitively_and_handles_cycles(self):
        (self.intentd / "crates/core-lib/src/lib.rs").write_text("pub fn core() -> i32 { 1 }\n")
        run, cargo_calls, edges_calls, _ = self.run_make("DRY_RUN=1")
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertEqual(cargo_calls, [])
        self.assertEqual(edges_calls, ["--print-edges"])
        self.assertIn("[check-changed] changed crates: core-lib", run.stdout)
        self.assertIn(
            "[check-changed] dependents: cycle-a, cycle-b, leaf-bin, mid-lib", run.stdout
        )
        self.assertIn(
            "cargo clippy --no-deps -p core-lib -p cycle-a -p cycle-b -p leaf-bin -p mid-lib "
            "--all-targets --jobs -2 -- -D warnings",
            run.stdout,
        )
        self.assertNotIn("sitter-like", run.stdout)

    def test_untracked_file_under_crate_selects_that_crate(self):
        (self.intentd / "crates/leaf-bin/src/extra.rs").write_text("pub fn extra() {}\n")
        run, cargo_calls, edges_calls, _ = self.run_make("DRY_RUN=1")
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertEqual(cargo_calls, [])
        self.assertEqual(edges_calls, [])
        self.assertIn("-p leaf-bin", run.stdout)

    def test_fallback_paths_reenter_full_make_check_and_dry_run_skips_it(self):
        fallback_cases = (
            ("Cargo.toml", '# edited\n'),
            ("Cargo.lock", '# edited\n'),
            ("rust-toolchain.toml", '[toolchain]\nchannel = "1.97.0"\n'),
            ("rustfmt.toml", 'max_width = 100\n'),
            (".rustfmt.toml", 'max_width = 100\n'),
            ("clippy.toml", 'too-many-arguments-threshold = 8\n'),
            (".clippy.toml", 'too-many-arguments-threshold = 8\n'),
            (".cargo/config.toml", '[build]\n'),
            ("crates/core-lib/Cargo.toml", '[package]\nname = "core-lib"\n# edited\n'),
            ("crates/core-lib/build.rs", 'fn main() {}\n'),
        )
        for rel, content in fallback_cases:
            with self.subTest(path=rel):
                self.git(self.intentd, "checkout", "--", ".")
                self.git(self.intentd, "clean", "-fdq")
                path = self.intentd / rel
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(content)

                dry, cargo_calls, _, make_calls = self.run_make(
                    "DRY_RUN=1", f"MAKE={self.make_stub}"
                )
                self.assertEqual(dry.returncode, 0, dry.stderr)
                self.assertEqual(cargo_calls, [])
                self.assertEqual(make_calls, [])
                self.assertIn(f"  {rel}", dry.stderr)
                self.assertIn("DRY_RUN: would fall back to the full 'make check'", dry.stdout)

                real, cargo_calls, _, make_calls = self.run_make(f"MAKE={self.make_stub}")
                self.assertEqual(real.returncode, 0, real.stderr)
                self.assertEqual(cargo_calls, [])
                self.assertIn("falling back to the full 'make check'", real.stdout)
                self.assertEqual(
                    make_calls,
                    ["INTENTD_TREE_CHECKED=packages/intentd", "--no-print-directory", "check"],
                )

    def test_fmt_failure_stops_before_clippy_and_clippy_failure_propagates(self):
        (self.intentd / "crates/sitter-like/src/lib.rs").write_text("pub fn sitter() -> i32 { 3 }\n")

        fmt_fail, cargo_calls, _, _ = self.run_make(env={"CARGO_FMT_EXIT": "1"})
        self.assertNotEqual(fmt_fail.returncode, 0)
        self.assertEqual([c["args"][0] for c in cargo_calls], ["fmt"])

        clippy_fail, cargo_calls, _, _ = self.run_make(env={"CARGO_CLIPPY_EXIT": "101"})
        self.assertNotEqual(clippy_fail.returncode, 0)
        self.assertEqual([c["args"][0] for c in cargo_calls], ["fmt", "clippy"])

    def test_unknown_base_exits_nonzero_without_running_cargo(self):
        run, cargo_calls, _, _ = self.run_make("BASE=refs/does-not-exist")
        self.assertNotEqual(run.returncode, 0)
        self.assertIn("cannot resolve BASE 'refs/does-not-exist'", run.stderr)
        self.assertEqual(cargo_calls, [])

    def test_custom_base_selects_only_commits_after_base(self):
        (self.intentd / "crates/sitter-like/src/lib.rs").write_text("pub fn v1() {}\n")
        self.git(self.intentd, "add", "-A")
        self.git(self.intentd, "commit", "-q", "-m", "sitter change")
        self.git(self.intentd, "tag", "checkpoint")
        (self.intentd / "crates/leaf-bin/src/main.rs").write_text("fn main() { let _ = 1; }\n")
        self.git(self.intentd, "add", "-A")
        self.git(self.intentd, "commit", "-q", "-m", "leaf change")

        run, _, _, _ = self.run_make("BASE=checkpoint", "DRY_RUN=1")
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertIn("[check-changed] changed crates: leaf-bin", run.stdout)
        self.assertNotIn("sitter-like", run.stdout)

    def test_edges_scanner_failure_fails_closed(self):
        (self.intentd / "crates/core-lib/src/lib.rs").write_text("pub fn core() -> i32 { 3 }\n")
        run, cargo_calls, _, _ = self.run_make(env={"EDGES_STUB_EXIT": "2"})
        self.assertNotEqual(run.returncode, 0)
        self.assertIn("--print-edges failed", run.stderr)
        self.assertEqual(cargo_calls, [])

    def test_feature_gated_passes_run_only_for_matching_selected_crates(self):
        # Orchestrator binary edit: default pass + orchestrator postgres pass only.
        (self.intentd / "crates/intentd-server/src/main.rs").write_text("fn main() { let _ = 1; }\n")
        dry, cargo_calls, _, _ = self.run_make("DRY_RUN=1")
        self.assertEqual(dry.returncode, 0, dry.stderr)
        self.assertEqual(cargo_calls, [])
        self.assertIn(
            "cargo clippy --no-deps -p intentd-server --all-targets --jobs -2 -- -D warnings",
            dry.stdout,
        )
        self.assertIn(
            "cargo clippy --no-deps -p intentd-server --all-targets --features postgres --jobs -2 -- -D warnings",
            dry.stdout,
        )
        self.assertNotIn("repository-test-fixtures", dry.stdout)
        self.assertNotIn("-p intent-store", dry.stdout)

        # Real COMPACT=1 run wraps every clippy pass (including feature passes).
        real, cargo_calls, _, _ = self.run_make()
        self.assertEqual(real.returncode, 0, real.stderr)
        self.assertEqual([c["args"][0] for c in cargo_calls], ["fmt", "clippy", "clippy"])
        for clippy_call in cargo_calls[1:]:
            self.assertEqual(clippy_call["incremental"], "0")
            self.assertIn("--config", clippy_call["args"])
        self.assertIn("postgres", cargo_calls[2]["args"])

        # Router binary edit: default pass + router postgres pass only.
        self.git(self.intentd, "checkout", "--", ".")
        (self.intentd / "crates/intentd-router/src/main.rs").write_text("fn main() { let _ = 1; }\n")
        router_dry, cargo_calls, _, _ = self.run_make("DRY_RUN=1")
        self.assertEqual(router_dry.returncode, 0, router_dry.stderr)
        self.assertEqual(cargo_calls, [])
        self.assertIn(
            "cargo clippy --no-deps -p intentd-router --all-targets --jobs -2 -- -D warnings",
            router_dry.stdout,
        )
        self.assertIn(
            "cargo clippy --no-deps -p intentd-router --all-targets --features postgres --jobs -2 -- -D warnings",
            router_dry.stdout,
        )
        self.assertNotIn("repository-test-fixtures", router_dry.stdout)
        self.assertNotIn("-p intent-store", router_dry.stdout)
        self.assertNotIn("-p intentd-server", router_dry.stdout)

        # Store test-only edit: runs store postgres pass, not dependents' passes.
        self.git(self.intentd, "checkout", "--", ".")
        (self.intentd / "crates/intent-store/tests/pg.rs").write_text("#[test] fn pg_test() { assert!(true); }\n")
        store_test, cargo_calls, _, _ = self.run_make("COMPACT=0")
        self.assertEqual(store_test.returncode, 0, store_test.stderr)
        self.assertEqual(
            [c["args"] for c in cargo_calls],
            [
                ["fmt", "--check"],
                ["clippy", "--no-deps", "-p", "intent-store", "--all-targets", "--jobs", "-2", "--", "-D", "warnings"],
                ["clippy", "--no-deps", "-p", "intent-store", "--all-targets", "--features", "postgres", "--jobs", "-2", "--", "-D", "warnings"],
            ],
        )

        # Store postgres source edit propagates to intentd + intentd-router + intentd-server
        # and runs all four feature passes.
        self.git(self.intentd, "checkout", "--", ".")
        (self.intentd / "crates/intent-store/src/postgres/mod.rs").write_text("pub fn pg() -> i32 { 1 }\n")
        store_lib, cargo_calls, _, _ = self.run_make("COMPACT=0")
        self.assertEqual(store_lib.returncode, 0, store_lib.stderr)
        self.assertEqual(
            [c["args"] for c in cargo_calls],
            [
                ["fmt", "--check"],
                ["clippy", "--no-deps", "-p", "intent-store", "-p", "intentd", "-p", "intentd-router", "-p", "intentd-server",
                 "--all-targets", "--jobs", "-2", "--", "-D", "warnings"],
                ["clippy", "--no-deps", "-p", "intentd", "--tests", "--features", "repository-test-fixtures",
                 "--jobs", "-2", "--", "-D", "warnings"],
                ["clippy", "--no-deps", "-p", "intent-store", "--all-targets", "--features", "postgres",
                 "--jobs", "-2", "--", "-D", "warnings"],
                ["clippy", "--no-deps", "-p", "intentd-server", "--all-targets", "--features", "postgres",
                 "--jobs", "-2", "--", "-D", "warnings"],
                ["clippy", "--no-deps", "-p", "intentd-router", "--all-targets", "--features", "postgres",
                 "--jobs", "-2", "--", "-D", "warnings"],
            ],
        )

        # A failing feature pass stops before later passes and propagates its exit code.
        feat_fail, cargo_calls, _, _ = self.run_make("COMPACT=0", env={"CARGO_FEATURE_CLIPPY_EXIT": "101"})
        self.assertNotEqual(feat_fail.returncode, 0)
        self.assertEqual(len(cargo_calls), 3)
        self.assertIn("repository-test-fixtures", cargo_calls[2]["args"])

        # intentd test edit: runs repository-test-fixtures pass only, not postgres passes.
        self.git(self.intentd, "checkout", "--", ".")
        (self.intentd / "crates/intentd/tests/e2e_wss_gitlab_auth.rs").write_text("#[test] fn auth() { assert!(true); }\n")
        intentd_test, cargo_calls, _, _ = self.run_make("COMPACT=0")
        self.assertEqual(intentd_test.returncode, 0, intentd_test.stderr)
        self.assertEqual(
            [c["args"] for c in cargo_calls],
            [
                ["fmt", "--check"],
                ["clippy", "--no-deps", "-p", "intentd", "--all-targets", "--jobs", "-2", "--", "-D", "warnings"],
                ["clippy", "--no-deps", "-p", "intentd", "--tests", "--features", "repository-test-fixtures",
                 "--jobs", "-2", "--", "-D", "warnings"],
            ],
        )


def _has_postgres_feature(feature_spec: str) -> bool:
    return any(
        token == "postgres" or token.endswith("/postgres")
        for token in re.split(r"[\s,]+", feature_spec.strip())
        if token
    )


def _extract_postgres_clippy_crates_from_command(command: str) -> list[str]:
    if "cargo" not in command or "clippy" not in command:
        return []
    lexer = shlex.shlex(command, posix=True, punctuation_chars=";&|")
    lexer.whitespace_split = True
    tokens = list(lexer)
    segments: list[list[str]] = []
    current: list[str] = []
    for token in tokens:
        if token in {"&&", "||", ";", "|", "&"}:
            if current:
                segments.append(current)
                current = []
        else:
            current.append(token)
    if current:
        segments.append(current)

    crates: list[str] = []
    for words in segments:
        if "cargo" not in words:
            continue
        cargo_idx = words.index("cargo")
        if "echo" in words[:cargo_idx]:
            continue
        subcommand_idx = next(
            (i for i in range(cargo_idx + 1, len(words)) if not words[i].startswith("+")),
            None,
        )
        if subcommand_idx is None or words[subcommand_idx] != "clippy":
            continue
        packages: list[str] = []
        features: list[str] = []
        i = subcommand_idx + 1
        while i < len(words) and words[i] != "--":
            word = words[i]
            if word in {"-p", "--package"} and i + 1 < len(words):
                packages.append(words[i + 1])
                i += 2
            elif word.startswith("--package="):
                packages.append(word.split("=", 1)[1])
                i += 1
            elif word in {"-F", "--features"} and i + 1 < len(words):
                features.append(words[i + 1])
                i += 2
            elif word.startswith("--features="):
                features.append(word.split("=", 1)[1])
                i += 1
            else:
                i += 1
        if any(_has_postgres_feature(spec) for spec in features):
            if not packages:
                raise AssertionError(
                    f"postgres clippy command has no -p/--package crate: {command!r}"
                )
            crates.extend(packages)
    return crates


def extract_ci_postgres_clippy_crates(workflow_text: str) -> list[str]:
    lines = workflow_text.splitlines()
    start = next(
        (i for i, line in enumerate(lines) if re.match(r"^  store-postgres-clippy:\s*(?:#.*)?$", line)),
        None,
    )
    if start is None:
        raise AssertionError("store-postgres-clippy job not found in intentd CI workflow")
    end = next(
        (
            i
            for i in range(start + 1, len(lines))
            if re.match(r"^  [A-Za-z0-9_-]+:\s*(?:#.*)?$", lines[i])
        ),
        len(lines),
    )
    job_lines = lines[start + 1 : end]

    crates: list[str] = []
    i = 0
    while i < len(job_lines):
        line = job_lines[i]
        match = re.match(r"^(\s*(?:-\s+)?)run:\s*(.*)$", line)
        if not match:
            i += 1
            continue
        key_col = line.index("run:")
        rest = match.group(2).strip()
        block_match = re.match(r"^([|>])[-+]?(?:\s+#.*)?$", rest)
        if block_match:
            style = block_match.group(1)
            block: list[str] = []
            i += 1
            while i < len(job_lines):
                sub = job_lines[i]
                if sub.strip() == "":
                    block.append("")
                    i += 1
                elif len(sub) - len(sub.lstrip(" ")) > key_col:
                    block.append(sub.strip())
                    i += 1
                else:
                    break
            if style == ">":
                folded = " ".join(s for s in block if s and not s.startswith("#"))
                crates.extend(_extract_postgres_clippy_crates_from_command(folded))
            else:
                joined = re.sub(r"\\\n", " ", "\n".join(block))
                for cmd_line in joined.splitlines():
                    crates.extend(_extract_postgres_clippy_crates_from_command(cmd_line))
        else:
            if len(rest) >= 2 and rest[0] == rest[-1] and rest[0] in {"'", '"'}:
                rest = rest[1:-1]
            crates.extend(_extract_postgres_clippy_crates_from_command(rest))
            i += 1

    if not crates:
        raise AssertionError("no postgres cargo clippy crates found in store-postgres-clippy job")
    return crates


def extract_makefile_postgres_clippy_crates(makefile_text: str) -> list[str]:
    lines = makefile_text.splitlines()
    found_target = False
    recipe_lines: list[str] = []
    i = 0
    while i < len(lines):
        if not re.match(r"^clippy-postgres\s*:(?!=)", lines[i]):
            i += 1
            continue
        found_target = True
        i += 1
        current = ""
        while i < len(lines):
            line = lines[i]
            if line.startswith("\t"):
                body = line[1:]
                if current:
                    body = body.lstrip()
                if body.endswith("\\"):
                    current += body[:-1].rstrip() + " "
                else:
                    recipe_lines.append(current + body)
                    current = ""
                i += 1
            elif current:
                body = line.lstrip()
                if body.endswith("\\"):
                    current += body[:-1].rstrip() + " "
                else:
                    recipe_lines.append(current + body)
                    current = ""
                i += 1
            elif line.strip() == "" or line.lstrip().startswith("#"):
                i += 1
            else:
                break
        if current:
            recipe_lines.append(current)
    if not found_target:
        raise AssertionError("clippy-postgres target not found in Makefile")

    crates: list[str] = []
    for raw in recipe_lines:
        cleaned = re.sub(r"^[\s@\-+]+", "", raw)
        crates.extend(_extract_postgres_clippy_crates_from_command(cleaned))
    if not crates:
        raise AssertionError("no postgres cargo clippy crates found in Makefile clippy-postgres target")
    return crates


def add_makefile_postgres_clippy_crate(makefile_text: str, crate: str) -> str:
    """Return the Makefile with one more clippy-postgres line, a copy of the
    target's last one linting `crate`, for tests that must follow the list."""
    lines = makefile_text.splitlines(keepends=True)
    start = next(i for i, line in enumerate(lines) if re.match(r"^clippy-postgres\s*:(?!=)", line))
    last = max(i for i in range(start + 1, len(lines))
               if lines[i].startswith("\t") and "cargo clippy -p " in lines[i]
               and all(line.startswith("\t") for line in lines[start + 1:i + 1]))
    added = re.sub(r"cargo clippy -p \S+", f"cargo clippy -p {crate}", lines[last])
    return "".join(lines[:last + 1] + [added] + lines[last + 1:])


def extract_planner_postgres_clippy_crates(
    passes: tuple[tuple[str, str, tuple[str, ...]], ...],
) -> list[str]:
    return [crate for crate, feature, _flags in passes if _has_postgres_feature(feature)]


# Crates whose Postgres Clippy pass intentd CI may run before the pinned
# monorepo Makefile and planner list it: a new crate's step lands in intentd
# first, and the Makefile cannot name a crate the pin lacks
# (check-makefile-targets). Self-expiring: once the Makefile lists the crate
# too, the parity check fails until it is removed here, and each entry
# carries a backstop date after which it fails anyway, so a finalize step
# that never happens cannot hide the drift for good.
PENDING_CI_ONLY: dict[str, str] = {}


def assert_postgres_clippy_parity(
    workflow_text: str,
    makefile_text: str,
    passes: tuple[tuple[str, str, tuple[str, ...]], ...],
    pending_ci_only: dict[str, str] | None = None,
    today: str | None = None,
) -> None:
    if pending_ci_only is None:
        pending_ci_only = PENDING_CI_ONLY
    if today is None:
        import datetime

        today = datetime.date.today().isoformat()
    ci_crates = extract_ci_postgres_clippy_crates(workflow_text)
    makefile_crates = extract_makefile_postgres_clippy_crates(makefile_text)
    planner_crates = extract_planner_postgres_clippy_crates(passes)

    for label, crates in (
        ("packages/intentd/.github/workflows/ci.yml store-postgres-clippy", ci_crates),
        ("Makefile clippy-postgres", makefile_crates),
        ("scripts/check_changed.py FEATURE_CLIPPY_PASSES", planner_crates),
    ):
        if len(crates) != len(set(crates)):
            raise AssertionError(f"duplicate postgres clippy crate in {label}: {crates}")

    ci_set = set(ci_crates)
    problems: list[str] = []
    for crate in sorted(set(pending_ci_only) & ci_set & set(makefile_crates)):
        problems.append(
            f"remove {crate} from PENDING_CI_ONLY: intentd CI and the Makefile both lint it now"
        )
    for crate, until in sorted(pending_ci_only.items()):
        if today > until:
            problems.append(
                f"PENDING_CI_ONLY entry {crate} expired on {until}: add its Makefile "
                "clippy-postgres line and FEATURE_CLIPPY_PASSES row and remove the entry"
            )
    for label, local_set in (
        ("Makefile clippy-postgres", set(makefile_crates)),
        ("scripts/check_changed.py FEATURE_CLIPPY_PASSES", set(planner_crates)),
    ):
        missing = sorted(ci_set - local_set - set(pending_ci_only))
        extra = sorted(local_set - ci_set)
        if missing:
            problems.append(f"{label} is missing CI crate(s): {', '.join(missing)}")
        if extra:
            problems.append(f"{label} has extra crate(s) not in CI: {', '.join(extra)}")
    if problems:
        raise AssertionError(
            "Postgres Clippy parity drift against packages/intentd/.github/workflows/ci.yml "
            f"(store-postgres-clippy: {ci_crates}):\n  - " + "\n  - ".join(problems)
        )


class PostgresClippyParityParserTests(unittest.TestCase):
    SAMPLE_CI = """jobs:
  other-job:
    steps:
      - name: Unrelated
        run: cargo clippy -p unrelated-crate --features postgres -- -D warnings
  store-postgres-clippy:
    steps:
      - name: Non-postgres step
        run: cargo clippy -p ignored-crate --all-targets -- -D warnings
      - name: Clippy (store)
        run: ./scripts/ci-lld-retry.sh cargo clippy -p intent-store --features postgres --all-targets -- -D warnings
      - name: Clippy (server)
        run: >-
          ./scripts/ci-lld-retry.sh cargo clippy
          --package=intentd-server --features postgres --all-targets --no-deps -- -D warnings
      - name: Clippy (router)
        run: |
          # comment mentioning cargo clippy -p fake --features postgres
          ./scripts/ci-lld-retry.sh cargo clippy -p intentd-router \\
            --features postgres --all-targets --no-deps -- -D warnings
  passkey:
    steps:
      - name: After job
        run: cargo clippy -p passkey-crate --features postgres -- -D warnings
"""

    SAMPLE_MAKEFILE = """clippy:
\tcd "$(INTENTD_DIR)" && cargo clippy -p ignored --features postgres -- -D warnings

clippy-postgres: export CARGO_TERM_PROGRESS_WHEN ?= never

clippy-postgres: ensure-intentd-submodule ## help
\t@$(SCCACHE_PREFLIGHT)
\tcd "$(INTENTD_DIR)" && $(SHARED_BUILD_CARGO) $(COMPACT_CARGO) cargo clippy -p intent-store --features postgres --all-targets --jobs $(BUILD_JOBS) -- -D warnings
\tcd "$(INTENTD_DIR)" && $(SHARED_BUILD_CARGO) $(COMPACT_CARGO) cargo clippy -p intentd-server \\
\t\t--features postgres --all-targets --no-deps --jobs $(BUILD_JOBS) -- -D warnings
\tcd "$(INTENTD_DIR)" && $(SHARED_BUILD_CARGO) $(COMPACT_CARGO) cargo clippy -p intentd-router --features postgres --all-targets --no-deps --jobs $(BUILD_JOBS) -- -D warnings

shear:
\tcd "$(INTENTD_DIR)" && cargo clippy -p after-target --features postgres -- -D warnings
"""

    SAMPLE_PASSES = (
        ("intentd", "repository-test-fixtures", ("--tests",)),
        ("intent-store", "postgres", ("--all-targets",)),
        ("intentd-server", "postgres", ("--all-targets",)),
        ("intentd-router", "postgres", ("--all-targets",)),
    )

    def test_extracts_single_and_multiline_ci_runs_and_makefile_recipes(self):
        self.assertEqual(
            extract_ci_postgres_clippy_crates(self.SAMPLE_CI),
            ["intent-store", "intentd-server", "intentd-router"],
        )
        self.assertEqual(
            extract_makefile_postgres_clippy_crates(self.SAMPLE_MAKEFILE),
            ["intent-store", "intentd-server", "intentd-router"],
        )
        assert_postgres_clippy_parity(self.SAMPLE_CI, self.SAMPLE_MAKEFILE, self.SAMPLE_PASSES)

    def test_detects_missing_or_extra_crates_in_makefile_or_planner(self):
        makefile_without_router = "\n".join(
            line for line in self.SAMPLE_MAKEFILE.splitlines() if "intentd-router" not in line
        ) + "\n"
        with self.assertRaisesRegex(AssertionError, r"Makefile clippy-postgres is missing CI crate\(s\): intentd-router"):
            assert_postgres_clippy_parity(
                self.SAMPLE_CI,
                makefile_without_router,
                self.SAMPLE_PASSES,
            )

        with self.assertRaisesRegex(AssertionError, r"duplicate postgres clippy crate in Makefile clippy-postgres"):
            assert_postgres_clippy_parity(
                self.SAMPLE_CI,
                self.SAMPLE_MAKEFILE.replace("-p intentd-router", "-p intentd-server"),
                self.SAMPLE_PASSES,
            )

        with self.assertRaisesRegex(AssertionError, r"FEATURE_CLIPPY_PASSES is missing CI crate\(s\): intentd-router"):
            assert_postgres_clippy_parity(
                self.SAMPLE_CI,
                self.SAMPLE_MAKEFILE,
                self.SAMPLE_PASSES[:-1],
            )

        with self.assertRaisesRegex(AssertionError, r"FEATURE_CLIPPY_PASSES has extra crate\(s\) not in CI: stale-crate"):
            assert_postgres_clippy_parity(
                self.SAMPLE_CI,
                self.SAMPLE_MAKEFILE,
                (*self.SAMPLE_PASSES, ("stale-crate", "postgres", ("--all-targets",))),
            )

    def test_pending_ci_only_crate_may_lead_in_ci_then_must_be_removed(self):
        pending = {"intent-accounts": "2999-12-31"}
        ci_with_accounts = self.SAMPLE_CI.replace(
            "  passkey:\n",
            "      - name: Clippy (account API)\n"
            "        run: ./scripts/ci-lld-retry.sh cargo clippy -p intent-accounts --features postgres --all-targets --no-deps -- -D warnings\n"
            "  passkey:\n",
        )
        self.assertIn("intent-accounts", extract_ci_postgres_clippy_crates(ci_with_accounts))
        # Before the pin has the crate: CI only, Makefile and planner without it.
        assert_postgres_clippy_parity(self.SAMPLE_CI, self.SAMPLE_MAKEFILE, self.SAMPLE_PASSES, pending)
        # After intentd adds the step: CI leads, still green.
        assert_postgres_clippy_parity(ci_with_accounts, self.SAMPLE_MAKEFILE, self.SAMPLE_PASSES, pending)
        # Without the allowance the same state is drift.
        with self.assertRaisesRegex(AssertionError, r"Makefile clippy-postgres is missing CI crate\(s\): intent-accounts"):
            assert_postgres_clippy_parity(ci_with_accounts, self.SAMPLE_MAKEFILE, self.SAMPLE_PASSES, {})
        # Finalized in the Makefile: the stale allowance fails until removed.
        makefile_with_accounts = self.SAMPLE_MAKEFILE.replace(
            "\nshear:",
            '\tcd "$(INTENTD_DIR)" && cargo clippy -p intent-accounts --features postgres --all-targets --no-deps -- -D warnings\n\nshear:',
        )
        passes_with_accounts = (*self.SAMPLE_PASSES, ("intent-accounts", "postgres", ("--all-targets",)))
        with self.assertRaisesRegex(AssertionError, r"remove intent-accounts from PENDING_CI_ONLY"):
            assert_postgres_clippy_parity(ci_with_accounts, makefile_with_accounts, passes_with_accounts, pending)
        assert_postgres_clippy_parity(ci_with_accounts, makefile_with_accounts, passes_with_accounts, {})
        # Past its backstop date the allowance fails even with CI alone.
        with self.assertRaisesRegex(AssertionError, r"PENDING_CI_ONLY entry intent-accounts expired on 2027-01-31"):
            assert_postgres_clippy_parity(
                ci_with_accounts, self.SAMPLE_MAKEFILE, self.SAMPLE_PASSES,
                {"intent-accounts": "2027-01-31"}, today="2027-02-01",
            )
        assert_postgres_clippy_parity(
            ci_with_accounts, self.SAMPLE_MAKEFILE, self.SAMPLE_PASSES,
            {"intent-accounts": "2027-01-31"}, today="2027-01-31",
        )
        # An allowance never hides a Makefile entry the CI lacks.
        with self.assertRaisesRegex(AssertionError, r"Makefile clippy-postgres has extra crate\(s\) not in CI: intent-accounts"):
            assert_postgres_clippy_parity(self.SAMPLE_CI, makefile_with_accounts, self.SAMPLE_PASSES, pending)

    def test_missing_job_target_or_crates_fails_loudly(self):
        with self.assertRaisesRegex(AssertionError, "store-postgres-clippy job not found"):
            extract_ci_postgres_clippy_crates("jobs:\n  other:\n    steps: []\n")
        with self.assertRaisesRegex(AssertionError, "no postgres cargo clippy crates found"):
            extract_ci_postgres_clippy_crates("jobs:\n  store-postgres-clippy:\n    steps:\n      - run: echo ok\n")
        with self.assertRaisesRegex(AssertionError, "clippy-postgres target not found"):
            extract_makefile_postgres_clippy_crates("clippy:\n\tcargo clippy\n")
        with self.assertRaisesRegex(AssertionError, "no postgres cargo clippy crates found"):
            extract_makefile_postgres_clippy_crates("clippy-postgres:\n\t@echo ok\n")


@skip_unless_intentd(".github/workflows/ci.yml", "initialize intentd to verify store-postgres-clippy parity")
class RealPostgresClippyParityTests(unittest.TestCase):
    def test_local_postgres_clippy_matches_intentd_ci(self):
        assert_postgres_clippy_parity(
            (ROOT / "packages" / "intentd" / ".github" / "workflows" / "ci.yml").read_text(),
            (ROOT / "Makefile").read_text(),
            check_changed.FEATURE_CLIPPY_PASSES,
        )


@skip_unless_intentd("scripts/changed-tests.sh", "initialize intentd to exercise real edge scanner")
class RealIntentdEdgesTests(unittest.TestCase):
    def test_real_changed_tests_print_edges_loads_known_workspace_edges(self):
        reverse_edges, code = check_changed.load_reverse_edges(ROOT / "packages" / "intentd")
        self.assertEqual(code, 0)
        self.assertIsNotNone(reverse_edges)
        assert reverse_edges is not None
        self.assertIn("intentd", reverse_edges.get("intentd-sitter", set()))
        self.assertIn("intent-services", reverse_edges.get("intent-core", set()))
        rdeps = check_changed.transitive_dependents({"intent-core"}, reverse_edges)
        self.assertIn("intentd", rdeps)
        self.assertNotIn("intentd-sitter", rdeps)


if __name__ == "__main__":
    unittest.main()
