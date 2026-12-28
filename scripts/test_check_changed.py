"""Exercise `make check-changed` and scripts/check_changed.py against fixture repos."""
from __future__ import annotations

import json
import os
from pathlib import Path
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
from postgres_clippy_crates import (  # noqa: E402
    ClippyPass,
    NextestCrate,
    add_makefile_postgres_clippy_crate,
    assert_postgres_clippy_parity,
    assert_store_postgres_parity,
    extract_ci_postgres_clippy_crates,
    extract_ci_store_postgres_clippy_passes,
    extract_ci_store_postgres_nextest_crates,
    extract_makefile_clippy_passes,
    extract_makefile_postgres_clippy_crates,
)
import resumable_nextest  # noqa: E402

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
if args[:2] == ["shear", "--version"]:
    version = os.environ.get("SHEAR_STUB_VERSION", "1.14.0")
    if not version:
        sys.exit(101)
    print("Version: " + version)
    sys.exit(0)
if args[:1] == ["shear"] and os.environ.get("CARGO_SHEAR_EXIT"):
    sys.exit(int(os.environ["CARGO_SHEAR_EXIT"]))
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
        for name in (
            "bootstrap-dev-host.sh",
            "check_changed.py",
            "gate_storage.py",
            "intentd_tree_preflight.py",
            "resumable_nextest.py",
            "shared_build_dir.py",
        ):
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
            "crates/intent-services/Cargo.toml": '[package]\nname = "intent-services"\n[features]\nnats = []\n',
            "crates/intent-services/src/lib.rs": "pub fn services() {}\n",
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

        self.home = self.base_tmp / "home"
        self.home.mkdir()
        self.env = fixture_env(
            **GIT_ENV,
            HOME=str(self.home),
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

    def test_standalone_crate_runs_fmt_shear_and_compact_clippy_only_for_that_crate(self):
        (self.intentd / "crates/sitter-like/src/lib.rs").write_text("pub fn sitter() -> i32 { 1 }\n")
        run, cargo_calls, edges_calls, _ = self.run_make()
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertIn("[check-changed] changed crates: sitter-like", run.stdout)
        self.assertNotIn("dependents:", run.stdout)
        self.assertEqual(edges_calls, ["--print-edges"])
        self.assertEqual(len(cargo_calls), 4, cargo_calls)
        self.assertEqual(cargo_calls[0]["args"], ["fmt", "--check"])
        self.assertEqual(cargo_calls[0]["cwd"], str(self.intentd))
        self.assertEqual(cargo_calls[1]["args"], ["shear", "--version"])
        self.assertEqual(cargo_calls[2]["args"], ["shear", "--deny-warnings"])
        self.assertEqual(cargo_calls[2]["cwd"], str(self.intentd))
        clippy = cargo_calls[3]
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
        self.assertEqual(len(cargo_calls), 4, cargo_calls)
        self.assertEqual(cargo_calls[2]["args"], ["shear", "--deny-warnings"])
        self.assertEqual(
            cargo_calls[3]["args"],
            ["clippy", "--no-deps", "-p", "sitter-like", "--all-targets",
             "--jobs", "4", "--", "-D", "warnings"],
        )
        self.assertNotIn("--config", cargo_calls[3]["args"])
        self.assertIsNone(cargo_calls[3]["incremental"])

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
                self.assertIn("cargo fmt --check", run.stdout)
                self.assertIn("cargo shear --deny-warnings", run.stdout)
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
        fmt_idx = run.stdout.index("cargo fmt --check")
        shear_idx = run.stdout.index("cargo shear --deny-warnings")
        clippy_idx = run.stdout.index(
            "cargo clippy --no-deps -p core-lib -p cycle-a -p cycle-b -p leaf-bin -p mid-lib "
            "--all-targets --jobs -2 -- -D warnings"
        )
        self.assertLess(fmt_idx, shear_idx)
        self.assertLess(shear_idx, clippy_idx)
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

    def test_fmt_failure_stops_before_shear_and_clippy_and_clippy_failure_propagates(self):
        (self.intentd / "crates/sitter-like/src/lib.rs").write_text("pub fn sitter() -> i32 { 3 }\n")

        fmt_fail, cargo_calls, _, _ = self.run_make(env={"CARGO_FMT_EXIT": "1"})
        self.assertNotEqual(fmt_fail.returncode, 0)
        self.assertEqual([c["args"][0] for c in cargo_calls], ["fmt"])

        clippy_fail, cargo_calls, _, _ = self.run_make(env={"CARGO_CLIPPY_EXIT": "101"})
        self.assertNotEqual(clippy_fail.returncode, 0)
        self.assertEqual([c["args"][0] for c in cargo_calls], ["fmt", "shear", "shear", "clippy"])

    def test_shear_preflight_missing_or_old_fails_fast_before_shear_and_clippy(self):
        (self.intentd / "crates/sitter-like/src/lib.rs").write_text("pub fn sitter() -> i32 { 4 }\n")

        for version in ("", "1.7.2"):
            with self.subTest(version=version):
                run, cargo_calls, _, _ = self.run_make(env={"SHEAR_STUB_VERSION": version})
                self.assertNotEqual(run.returncode, 0)
                self.assertIn("[missing]  cargo-shear >= 1.8.0", run.stderr)
                self.assertIn("run make bootstrap-dev-host", run.stderr)
                args_list = [c["args"] for c in cargo_calls]
                self.assertEqual(args_list[0], ["fmt", "--check"])
                self.assertIn(["shear", "--version"], args_list)
                self.assertNotIn(["shear", "--deny-warnings"], args_list)
                self.assertNotIn("clippy", [args[0] for args in args_list])

        (self.root / "scripts" / "bootstrap-dev-host.sh").unlink()
        missing_script, cargo_calls, _, _ = self.run_make()
        self.assertNotEqual(missing_script.returncode, 0)
        self.assertIn("missing cargo-shear preflight", missing_script.stderr)
        self.assertEqual([c["args"] for c in cargo_calls], [["fmt", "--check"]])

    def test_shear_failure_stops_before_clippy_and_propagates(self):
        (self.intentd / "crates/sitter-like/src/lib.rs").write_text("pub fn sitter() -> i32 { 5 }\n")

        shear_fail, cargo_calls, _, _ = self.run_make(env={"CARGO_SHEAR_EXIT": "1"})
        self.assertNotEqual(shear_fail.returncode, 0)
        self.assertEqual(
            [c["args"] for c in cargo_calls],
            [["fmt", "--check"], ["shear", "--version"], ["shear", "--deny-warnings"]],
        )
        self.assertEqual(cargo_calls[2]["cwd"], str(self.intentd))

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
        self.assertEqual([c["args"][0] for c in cargo_calls], ["fmt", "shear", "shear", "clippy", "clippy"])
        for clippy_call in cargo_calls[3:]:
            self.assertEqual(clippy_call["incremental"], "0")
            self.assertIn("--config", clippy_call["args"])
        self.assertIn("postgres", cargo_calls[4]["args"])

        # Router binary edit: default pass + router postgres pass only.
        self.git(self.intentd, "checkout", "--", ".")
        (self.intentd / "crates/intentd-router/src/main.rs").write_text("fn main() { let _ = 1; }\n")
        router_dry, cargo_calls, _, _ = self.run_make("DRY_RUN=1")
        self.assertEqual(router_dry.returncode, 0, router_dry.stderr)
        self.assertEqual(cargo_calls, [])
        self.assertIn("cargo shear --deny-warnings", router_dry.stdout)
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
                ["shear", "--version"],
                ["shear", "--deny-warnings"],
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
                ["shear", "--version"],
                ["shear", "--deny-warnings"],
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
        self.assertEqual(len(cargo_calls), 5)
        self.assertIn("repository-test-fixtures", cargo_calls[4]["args"])

        # intentd test edit: runs repository-test-fixtures pass only, not postgres passes.
        self.git(self.intentd, "checkout", "--", ".")
        (self.intentd / "crates/intentd/tests/e2e_wss_gitlab_auth.rs").write_text("#[test] fn auth() { assert!(true); }\n")
        intentd_test, cargo_calls, _, _ = self.run_make("COMPACT=0")
        self.assertEqual(intentd_test.returncode, 0, intentd_test.stderr)
        self.assertEqual(
            [c["args"] for c in cargo_calls],
            [
                ["fmt", "--check"],
                ["shear", "--version"],
                ["shear", "--deny-warnings"],
                ["clippy", "--no-deps", "-p", "intentd", "--all-targets", "--jobs", "-2", "--", "-D", "warnings"],
                ["clippy", "--no-deps", "-p", "intentd", "--tests", "--features", "repository-test-fixtures",
                 "--jobs", "-2", "--", "-D", "warnings"],
            ],
        )

        # intent-services edit: runs server-feature NATS lib pass (--no-default-features --lib --features nats).
        self.git(self.intentd, "checkout", "--", ".")
        (self.intentd / "crates/intent-services/src/lib.rs").write_text("pub fn services() -> i32 { 1 }\n")
        services_run, cargo_calls, _, _ = self.run_make("COMPACT=0")
        self.assertEqual(services_run.returncode, 0, services_run.stderr)
        self.assertEqual(
            [c["args"] for c in cargo_calls],
            [
                ["fmt", "--check"],
                ["shear", "--version"],
                ["shear", "--deny-warnings"],
                ["clippy", "--no-deps", "-p", "intent-services", "--all-targets", "--jobs", "-2", "--", "-D", "warnings"],
                ["clippy", "--no-deps", "-p", "intent-services", "--no-default-features", "--lib",
                 "--features", "nats", "--jobs", "-2", "--", "-D", "warnings"],
            ],
        )


class PostgresClippyParityParserTests(unittest.TestCase):
    SAMPLE_CI = """jobs:
  other-job:
    steps:
      - name: Unrelated
        run: cargo clippy -p unrelated-crate --features postgres -- -D warnings
      - name: Unrelated nextest
        run: cargo nextest run -p unrelated-nextest --features postgres
  store-postgres-backend:
    steps:
      - name: Postgres backend tests
        run: cargo nextest run -p intent-store --features postgres --partition "hash:${{ matrix.shard }}/3" --test postgres_backend
      - name: Postgres unit tests
        run: cargo nextest run -p intent-store --features postgres --lib -E 'test(/^postgres::/)'
  store-postgres-repos:
    steps:
      - name: Repo engine Postgres tests
        run: cargo nextest run -p intent-repo-engine --features postgres
      - name: Repos service Postgres tests
        run: cargo nextest run -p intentd-repos --features postgres
  store-postgres-server:
    steps:
      - name: Router tests
        run: cargo nextest run -p intentd-router --features postgres
      - name: Build helper
        run: cargo build -p intent-repo-engine --bin intent-repo-pre-receive
      - name: Server tests
        run: cargo nextest run -p intentd-server --features postgres
      - name: Server tests (request writes on)
        run: >-
          cargo nextest run -p intentd-server --features postgres
          -E 'binary(client_listener) | binary(status_extras)'
  store-postgres-clippy:
    steps:
      - name: Clippy (store)
        run: ./scripts/ci-lld-retry.sh cargo clippy -p intent-store --features postgres --all-targets -- -D warnings
      - name: Clippy (server)
        run: >-
          ./scripts/ci-lld-retry.sh cargo clippy
          --package=intentd-server --features postgres --all-targets --no-deps -- -D warnings
      - name: Clippy (intent-services, server feature set)
        run: ./scripts/ci-lld-retry.sh cargo clippy -p intent-services --no-default-features --features nats --lib --no-deps -- -D warnings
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

    SAMPLE_MAKEFILE = """other-target:
\tcd "$(INTENTD_DIR)" && cargo clippy -p ignored --features postgres -- -D warnings

clippy:
\tcd "$(INTENTD_DIR)" && cargo clippy --workspace --all-targets --jobs $(BUILD_JOBS) -- -D warnings
\tcd "$(INTENTD_DIR)" && cargo clippy -p intentd --tests --features repository-test-fixtures --jobs $(BUILD_JOBS) -- -D warnings

clippy-postgres: export CARGO_TERM_PROGRESS_WHEN ?= never

clippy-postgres: ensure-intentd-submodule ## help
\t@$(SCCACHE_PREFLIGHT)
\tcd "$(INTENTD_DIR)" && $(SHARED_BUILD_CARGO) $(COMPACT_CARGO) cargo clippy -p intent-store --features postgres --all-targets --jobs $(BUILD_JOBS) -- -D warnings
\tcd "$(INTENTD_DIR)" && $(SHARED_BUILD_CARGO) $(COMPACT_CARGO) cargo clippy -p intentd-server \\
\t\t--features postgres --all-targets --no-deps --jobs $(BUILD_JOBS) -- -D warnings
\tcd "$(INTENTD_DIR)" && $(SHARED_BUILD_CARGO) $(COMPACT_CARGO) cargo clippy -p intent-services --no-default-features --features nats --lib --no-deps --jobs $(BUILD_JOBS) -- -D warnings
\tcd "$(INTENTD_DIR)" && $(SHARED_BUILD_CARGO) $(COMPACT_CARGO) cargo clippy -p intentd-router --features postgres --all-targets --no-deps --jobs $(BUILD_JOBS) -- -D warnings

shear:
\tcd "$(INTENTD_DIR)" && cargo clippy -p after-target --features postgres -- -D warnings
"""

    SAMPLE_PASSES = (
        ("intentd", "repository-test-fixtures", ("--tests",)),
        ("intent-store", "postgres", ("--all-targets",)),
        ("intentd-server", "postgres", ("--all-targets",)),
        ("intent-services", "nats", ("--no-default-features", "--lib")),
        ("intentd-router", "postgres", ("--all-targets",)),
    )

    SAMPLE_POSTGRES_CRATES = frozenset({
        "intent-repo-engine",
        "intentd-repos",
        "intentd-router",
        "intentd-server",
    })

    def test_extracts_single_and_multiline_ci_runs_and_makefile_recipes(self):
        expected_passes = [
            ClippyPass("intent-store", ("postgres",), False, ("--all-targets",)),
            ClippyPass("intentd-server", ("postgres",), False, ("--all-targets",)),
            ClippyPass("intent-services", ("nats",), True, ("--lib",)),
            ClippyPass("intentd-router", ("postgres",), False, ("--all-targets",)),
        ]
        self.assertEqual(extract_ci_store_postgres_clippy_passes(self.SAMPLE_CI), expected_passes)
        self.assertEqual(extract_makefile_clippy_passes(self.SAMPLE_MAKEFILE), expected_passes)
        self.assertEqual(
            extract_ci_postgres_clippy_crates(self.SAMPLE_CI),
            ["intent-store", "intentd-server", "intent-services", "intentd-router"],
        )
        self.assertEqual(
            extract_makefile_postgres_clippy_crates(self.SAMPLE_MAKEFILE),
            ["intent-store", "intentd-server", "intent-services", "intentd-router"],
        )
        self.assertEqual(
            extract_ci_store_postgres_nextest_crates(self.SAMPLE_CI),
            ["intent-store", "intent-repo-engine", "intentd-repos", "intentd-router", "intentd-server"],
        )
        assert_postgres_clippy_parity(self.SAMPLE_CI, self.SAMPLE_MAKEFILE, self.SAMPLE_PASSES)
        assert_store_postgres_parity(
            self.SAMPLE_CI,
            self.SAMPLE_MAKEFILE,
            self.SAMPLE_PASSES,
            self.SAMPLE_POSTGRES_CRATES,
        )
        # Bare --timings takes no space-separated argument and must not swallow -p.
        ci_with_timings = self.SAMPLE_CI.replace(
            "cargo clippy -p intent-store",
            "cargo clippy --timings -p intent-store",
        )
        self.assertEqual(extract_ci_store_postgres_clippy_passes(ci_with_timings), expected_passes)

    def test_detects_missing_or_extra_passes_flag_drift_and_nextest_crates(self):
        makefile_without_router = "\n".join(
            line for line in self.SAMPLE_MAKEFILE.splitlines() if "intentd-router" not in line
        ) + "\n"
        with self.assertRaisesRegex(AssertionError, r"Makefile clippy-postgres is missing CI pass\(es\): .*intentd-router"):
            assert_store_postgres_parity(
                self.SAMPLE_CI,
                makefile_without_router,
                self.SAMPLE_PASSES,
                self.SAMPLE_POSTGRES_CRATES,
            )

        makefile_without_nats = "\n".join(
            line for line in self.SAMPLE_MAKEFILE.splitlines() if "intent-services" not in line
        ) + "\n"
        with self.assertRaisesRegex(AssertionError, r"Makefile clippy-postgres is missing CI pass\(es\): .*intent-services.*--no-default-features.*nats.*--lib"):
            assert_store_postgres_parity(
                self.SAMPLE_CI,
                makefile_without_nats,
                self.SAMPLE_PASSES,
                self.SAMPLE_POSTGRES_CRATES,
            )

        with self.assertRaisesRegex(AssertionError, r"duplicate store-postgres clippy pass in Makefile clippy-postgres"):
            assert_store_postgres_parity(
                self.SAMPLE_CI,
                self.SAMPLE_MAKEFILE.replace("-p intentd-router", "-p intentd-server"),
                self.SAMPLE_PASSES,
                self.SAMPLE_POSTGRES_CRATES,
            )

        with self.assertRaisesRegex(AssertionError, r"FEATURE_CLIPPY_PASSES is missing CI pass\(es\): .*intentd-router"):
            assert_store_postgres_parity(
                self.SAMPLE_CI,
                self.SAMPLE_MAKEFILE,
                self.SAMPLE_PASSES[:-1],
                self.SAMPLE_POSTGRES_CRATES,
            )

        passes_without_nats = tuple(p for p in self.SAMPLE_PASSES if p[0] != "intent-services")
        with self.assertRaisesRegex(AssertionError, r"FEATURE_CLIPPY_PASSES is missing CI pass\(es\): .*intent-services.*nats"):
            assert_store_postgres_parity(
                self.SAMPLE_CI,
                self.SAMPLE_MAKEFILE,
                passes_without_nats,
                self.SAMPLE_POSTGRES_CRATES,
            )

        # Flag drift on an existing crate (missing --no-default-features or wrong target flag) fails parity.
        passes_wrong_flags = tuple(
            ("intent-services", "nats", ("--all-targets",)) if p[0] == "intent-services" else p
            for p in self.SAMPLE_PASSES
        )
        with self.assertRaisesRegex(AssertionError, r"FEATURE_CLIPPY_PASSES is missing CI pass\(es\): .*intent-services"):
            assert_store_postgres_parity(
                self.SAMPLE_CI,
                self.SAMPLE_MAKEFILE,
                passes_wrong_flags,
                self.SAMPLE_POSTGRES_CRATES,
            )

        with self.assertRaisesRegex(AssertionError, r"FEATURE_CLIPPY_PASSES has extra pass\(es\) not in CI: .*stale-crate"):
            assert_store_postgres_parity(
                self.SAMPLE_CI,
                self.SAMPLE_MAKEFILE,
                (*self.SAMPLE_PASSES, ("stale-crate", "nats", ("--lib",))),
                self.SAMPLE_POSTGRES_CRATES,
            )

        # Dropping Makefile `clippy`'s own feature pass from FEATURE_CLIPPY_PASSES fails parity.
        with self.assertRaisesRegex(AssertionError, r"FEATURE_CLIPPY_PASSES is missing Makefile clippy pass\(es\): .*repository-test-fixtures"):
            assert_store_postgres_parity(
                self.SAMPLE_CI,
                self.SAMPLE_MAKEFILE,
                self.SAMPLE_PASSES[1:],
                self.SAMPLE_POSTGRES_CRATES,
            )

        # Missing or extra crate in resumable_nextest.POSTGRES_CRATES fails parity.
        with self.assertRaisesRegex(AssertionError, r"POSTGRES_CRATES is missing CI crate\(s\): intent-repo-engine, intentd-repos"):
            assert_store_postgres_parity(
                self.SAMPLE_CI,
                self.SAMPLE_MAKEFILE,
                self.SAMPLE_PASSES,
                self.SAMPLE_POSTGRES_CRATES - {"intent-repo-engine", "intentd-repos"},
            )

        with self.assertRaisesRegex(AssertionError, r"POSTGRES_CRATES has extra crate\(s\) not in CI: stale-crate"):
            assert_store_postgres_parity(
                self.SAMPLE_CI,
                self.SAMPLE_MAKEFILE,
                self.SAMPLE_PASSES,
                self.SAMPLE_POSTGRES_CRATES | {"stale-crate"},
            )

        with self.assertRaisesRegex(AssertionError, r"POSTGRES_CRATES must not list split crate\(s\): intent-store"):
            assert_store_postgres_parity(
                self.SAMPLE_CI,
                self.SAMPLE_MAKEFILE,
                self.SAMPLE_PASSES,
                self.SAMPLE_POSTGRES_CRATES | {"intent-store"},
            )

    def test_pending_ci_only_crate_may_lead_in_ci_then_must_be_removed(self):
        pending = {"intent-accounts": "2999-12-31"}
        ci_with_accounts = self.SAMPLE_CI.replace(
            "      - name: Server tests\n",
            "      - name: Account API tests\n"
            "        run: cargo nextest run -p intent-accounts --features postgres\n"
            "      - name: Server tests\n",
        ).replace(
            "  passkey:\n",
            "      - name: Clippy (account API)\n"
            "        run: ./scripts/ci-lld-retry.sh cargo clippy -p intent-accounts --features postgres --all-targets --no-deps -- -D warnings\n"
            "  passkey:\n",
        )
        self.assertIn("intent-accounts", extract_ci_postgres_clippy_crates(ci_with_accounts))
        self.assertIn("intent-accounts", extract_ci_store_postgres_nextest_crates(ci_with_accounts))
        # Before the pin has the crate: CI only, local lists without it.
        assert_store_postgres_parity(
            self.SAMPLE_CI, self.SAMPLE_MAKEFILE, self.SAMPLE_PASSES, self.SAMPLE_POSTGRES_CRATES, pending
        )
        # After intentd adds the steps: CI leads, still green.
        assert_store_postgres_parity(
            ci_with_accounts, self.SAMPLE_MAKEFILE, self.SAMPLE_PASSES, self.SAMPLE_POSTGRES_CRATES, pending
        )
        # Without the allowance the same state is drift in all three surfaces.
        with self.assertRaisesRegex(
            AssertionError,
            r"(?s)Makefile clippy-postgres is missing CI pass\(es\): .*intent-accounts.*"
            r"FEATURE_CLIPPY_PASSES is missing CI pass\(es\): .*intent-accounts.*"
            r"POSTGRES_CRATES is missing CI crate\(s\): intent-accounts",
        ) as ctx:
            assert_store_postgres_parity(
                ci_with_accounts, self.SAMPLE_MAKEFILE, self.SAMPLE_PASSES, self.SAMPLE_POSTGRES_CRATES, {}
            )
        self.assertIn("intent-accounts", str(ctx.exception))
        # Finalized in all three local lists: the stale allowance fails until removed.
        makefile_with_accounts = self.SAMPLE_MAKEFILE.replace(
            "\nshear:",
            '\tcd "$(INTENTD_DIR)" && cargo clippy -p intent-accounts --features postgres --all-targets --no-deps -- -D warnings\n\nshear:',
        )
        passes_with_accounts = (*self.SAMPLE_PASSES, ("intent-accounts", "postgres", ("--all-targets",)))
        crates_with_accounts = self.SAMPLE_POSTGRES_CRATES | {"intent-accounts"}
        with self.assertRaisesRegex(AssertionError, r"remove intent-accounts from PENDING_CI_ONLY"):
            assert_store_postgres_parity(
                ci_with_accounts, makefile_with_accounts, passes_with_accounts, crates_with_accounts, pending
            )
        assert_store_postgres_parity(
            ci_with_accounts, makefile_with_accounts, passes_with_accounts, crates_with_accounts, {}
        )
        # Finalized in only some lists (e.g. clippy done, POSTGRES_CRATES missed; or planner only):
        # the allowance still fails so a half follow-up cannot pass silently.
        with self.assertRaisesRegex(AssertionError, r"remove intent-accounts from PENDING_CI_ONLY"):
            assert_store_postgres_parity(
                ci_with_accounts, makefile_with_accounts, passes_with_accounts, self.SAMPLE_POSTGRES_CRATES, pending
            )
        with self.assertRaisesRegex(AssertionError, r"remove intent-accounts from PENDING_CI_ONLY"):
            assert_store_postgres_parity(
                ci_with_accounts, self.SAMPLE_MAKEFILE, self.SAMPLE_PASSES, crates_with_accounts, pending
            )
        # Past its backstop date the allowance fails even with CI alone.
        with self.assertRaisesRegex(AssertionError, r"PENDING_CI_ONLY entry intent-accounts expired on 2027-01-31"):
            assert_store_postgres_parity(
                ci_with_accounts, self.SAMPLE_MAKEFILE, self.SAMPLE_PASSES, self.SAMPLE_POSTGRES_CRATES,
                {"intent-accounts": "2027-01-31"}, today="2027-02-01",
            )
        assert_store_postgres_parity(
            ci_with_accounts, self.SAMPLE_MAKEFILE, self.SAMPLE_PASSES, self.SAMPLE_POSTGRES_CRATES,
            {"intent-accounts": "2027-01-31"}, today="2027-01-31",
        )
        # Exact ClippyPass pending entry allows a second pass on an already-linted crate.
        extra_pass = ClippyPass("intent-services", ("extra",), True, ("--lib",))
        ci_with_second_services_pass = self.SAMPLE_CI.replace(
            "  passkey:\n",
            "      - name: Clippy (intent-services, extra)\n"
            "        run: ./scripts/ci-lld-retry.sh cargo clippy -p intent-services --no-default-features --features extra --lib --no-deps -- -D warnings\n"
            "  passkey:\n",
        )
        assert_store_postgres_parity(
            ci_with_second_services_pass, self.SAMPLE_MAKEFILE, self.SAMPLE_PASSES, self.SAMPLE_POSTGRES_CRATES,
            {extra_pass: "2999-12-31"},
        )
        with self.assertRaisesRegex(AssertionError, r"remove .*intent-services.*extra.* from PENDING_CI_ONLY"):
            assert_store_postgres_parity(
                ci_with_second_services_pass,
                self.SAMPLE_MAKEFILE,
                (*self.SAMPLE_PASSES, ("intent-services", "extra", ("--no-default-features", "--lib"))),
                self.SAMPLE_POSTGRES_CRATES,
                {extra_pass: "2999-12-31"},
            )
        # A crate already present in Makefile `clippy` (repository-test-fixtures)
        # can still be staged as a string key when CI adds a store-postgres pass for it.
        ci_with_intentd_pg = self.SAMPLE_CI.replace(
            "  passkey:\n",
            "      - name: Clippy (intentd, postgres)\n"
            "        run: ./scripts/ci-lld-retry.sh cargo clippy -p intentd --features postgres --all-targets --no-deps -- -D warnings\n"
            "  passkey:\n",
        )
        assert_store_postgres_parity(
            ci_with_intentd_pg, self.SAMPLE_MAKEFILE, self.SAMPLE_PASSES, self.SAMPLE_POSTGRES_CRATES,
            {"intentd": "2999-12-31"},
        )
        # A crate already linted in clippy-postgres (intent-services) can be staged
        # for a new store-postgres nextest job with NextestCrate without colliding
        # with its existing clippy pass, and still self-expires once POSTGRES_CRATES adds it.
        ci_with_services_nextest = self.SAMPLE_CI.replace(
            "      - name: Server tests\n",
            "      - name: Services tests\n"
            "        run: cargo nextest run -p intent-services --features postgres\n"
            "      - name: Server tests\n",
        )
        assert_store_postgres_parity(
            ci_with_services_nextest, self.SAMPLE_MAKEFILE, self.SAMPLE_PASSES, self.SAMPLE_POSTGRES_CRATES,
            {NextestCrate("intent-services"): "2999-12-31"},
        )
        with self.assertRaisesRegex(AssertionError, r"remove nextest:intent-services from PENDING_CI_ONLY"):
            assert_store_postgres_parity(
                ci_with_services_nextest, self.SAMPLE_MAKEFILE, self.SAMPLE_PASSES,
                self.SAMPLE_POSTGRES_CRATES | {"intent-services"},
                {NextestCrate("intent-services"): "2999-12-31"},
            )
        with self.assertRaisesRegex(AssertionError, r"PENDING_CI_ONLY entry nextest:intent-services expired on 2027-01-31"):
            assert_store_postgres_parity(
                ci_with_services_nextest, self.SAMPLE_MAKEFILE, self.SAMPLE_PASSES, self.SAMPLE_POSTGRES_CRATES,
                {NextestCrate("intent-services"): "2027-01-31"}, today="2027-02-01",
            )
        # An allowance never hides a local entry the CI lacks.
        with self.assertRaisesRegex(AssertionError, r"Makefile clippy-postgres has extra pass\(es\) not in CI: .*intent-accounts"):
            assert_store_postgres_parity(
                self.SAMPLE_CI, makefile_with_accounts, self.SAMPLE_PASSES, self.SAMPLE_POSTGRES_CRATES, pending
            )

    def test_missing_job_target_or_crates_fails_loudly(self):
        with self.assertRaisesRegex(AssertionError, r"no store-postgres-\* jobs found"):
            extract_ci_store_postgres_clippy_passes("jobs:\n  other:\n    steps: []\n")
        with self.assertRaisesRegex(AssertionError, r"no cargo clippy passes found in store-postgres-\* jobs"):
            extract_ci_store_postgres_clippy_passes("jobs:\n  store-postgres-clippy:\n    steps:\n      - run: echo ok\n")
        with self.assertRaisesRegex(AssertionError, r"no store-postgres-\* jobs found"):
            extract_ci_store_postgres_nextest_crates("jobs:\n  other:\n    steps: []\n")
        with self.assertRaisesRegex(AssertionError, r"no cargo nextest run crates found in store-postgres-\* jobs"):
            extract_ci_store_postgres_nextest_crates("jobs:\n  store-postgres-repos:\n    steps:\n      - run: echo ok\n")
        with self.assertRaisesRegex(AssertionError, "clippy-postgres target not found"):
            extract_makefile_clippy_passes("clippy:\n\tcargo clippy\n")
        with self.assertRaisesRegex(AssertionError, "no cargo clippy passes found in Makefile clippy-postgres target"):
            extract_makefile_clippy_passes("clippy-postgres:\n\t@echo ok\n")

    def test_added_makefile_crate_is_last_whatever_the_recipe_shape(self):
        """The fixture tests that follow the Makefile add a crate with this
        helper; a comment, blank line, non-postgres pass or continuation must not misplace it."""
        recipes = {
            "plain": "\tcargo clippy -p a --features postgres -- -D warnings\n"
                     "\tcargo clippy -p b --features postgres -- -D warnings\n",
            "with non-postgres pass": "\tcargo clippy -p a --no-default-features --features nats --lib -- -D warnings\n"
                                      "\tcargo clippy -p b --features postgres -- -D warnings\n",
            "comment and blank": "\tcargo clippy -p a --features postgres -- -D warnings\n"
                                 "# b builds only with postgres\n\n"
                                 "\tcargo clippy -p b --features postgres -- -D warnings\n",
            "continuation": "\tcargo clippy -p a --features postgres -- -D warnings\n"
                            "\tcd dir && cargo clippy \\\n\t\t--package=b --features postgres \\\n\t\t-- -D warnings\n",
            "trailing unrelated": "\tcargo clippy -p a --features postgres -- -D warnings\n"
                                  "\tcargo clippy -p b --features postgres -- -D warnings\n\t@echo done",
        }
        for shape, recipe in recipes.items():
            with self.subTest(shape=shape):
                makefile = f"clippy:\n\tcargo clippy\n\nclippy-postgres: x\n{recipe}\nnext:\n\t@true\n"
                added = add_makefile_postgres_clippy_crate(makefile, "extra")
                self.assertEqual(extract_makefile_postgres_clippy_crates(added), ["a", "b", "extra"])
                self.assertIn("\nnext:\n\t@true\n", added)
        with self.assertRaisesRegex(AssertionError, "clippy-postgres target not found"):
            add_makefile_postgres_clippy_crate("clippy:\n\tcargo clippy\n", "extra")
        with self.assertRaisesRegex(AssertionError, "no cargo clippy command"):
            add_makefile_postgres_clippy_crate("clippy-postgres:\n\t@echo ok\n", "extra")


@skip_unless_intentd(".github/workflows/ci.yml", "initialize intentd to verify store-postgres-* parity")
class RealPostgresClippyParityTests(unittest.TestCase):
    def test_local_postgres_clippy_matches_intentd_ci(self):
        assert_store_postgres_parity(
            (ROOT / "packages" / "intentd" / ".github" / "workflows" / "ci.yml").read_text(),
            (ROOT / "Makefile").read_text(),
            check_changed.FEATURE_CLIPPY_PASSES,
            resumable_nextest.POSTGRES_CRATES,
        )

    def test_regression_removing_real_entries_fails_parity(self):
        ci_text = (ROOT / "packages" / "intentd" / ".github" / "workflows" / "ci.yml").read_text()
        makefile_text = (ROOT / "Makefile").read_text()

        passes_without_nats = tuple(
            p for p in check_changed.FEATURE_CLIPPY_PASSES if p[0] != "intent-services"
        )
        with self.assertRaisesRegex(AssertionError, r"FEATURE_CLIPPY_PASSES is missing CI pass\(es\): .*intent-services"):
            assert_store_postgres_parity(
                ci_text, makefile_text, passes_without_nats, resumable_nextest.POSTGRES_CRATES
            )

        makefile_without_nats = "\n".join(
            line for line in makefile_text.splitlines()
            if "-p intent-services --no-default-features --features nats" not in line
        ) + "\n"
        with self.assertRaisesRegex(AssertionError, r"Makefile clippy-postgres is missing CI pass\(es\): .*intent-services"):
            assert_store_postgres_parity(
                ci_text, makefile_without_nats, check_changed.FEATURE_CLIPPY_PASSES, resumable_nextest.POSTGRES_CRATES
            )

        for crate in ("intent-repo-engine", "intentd-repos"):
            with self.subTest(removed_crate=crate):
                with self.assertRaisesRegex(AssertionError, rf"POSTGRES_CRATES is missing CI crate\(s\): {crate}"):
                    assert_store_postgres_parity(
                        ci_text,
                        makefile_text,
                        check_changed.FEATURE_CLIPPY_PASSES,
                        resumable_nextest.POSTGRES_CRATES - {crate},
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
