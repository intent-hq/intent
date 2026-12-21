"""Exercise `make test-select` against a copy of the Makefile with stub tools.

The recipe must hand E to scripts/resumable_nextest.py byte-for-byte (regex
anchors, spaces, parens, apostrophes) through the caller-policy wrapper, with
the same knobs as `make test`, and refuse a missing E before anything runs.
When the intentd branch changes crates/, every source lint runs after E as its
own selection unless LINTS=0 (intentd#4018 failed CI twice on skipped lints).
"""
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import sys
import unittest


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from make_fixture_env import fixture_env  # noqa: E402

# Records every runner invocation (fixture preflights included) as JSON lines.
RUNNER_STUB = """import json, os, sys
with open(os.environ["TEST_SELECT_LOG"], "a") as log:
    log.write(json.dumps({"runner": sys.argv[1:], "policy": os.environ.get("POLICY_WRAPPED"),
                          "e": os.environ.get("E"), "pg": os.environ.get("SCRATCH_PG")}) + "\\n")
"""
# Stands in for scripts/scratch_postgres.py: logs its own argv, runs the rest.
SCRATCH_PG_STUB = """import json, os, sys
split = sys.argv.index("--")
with open(os.environ["SCRATCH_PG_LOG"], "a") as log:
    log.write(json.dumps(sys.argv[1:split]) + "\\n")
os.environ["SCRATCH_PG"] = "1"
os.execvp(sys.argv[split + 1], sys.argv[split + 1:])
"""
POLICY_STUB = """#!/usr/bin/env bash
POLICY_WRAPPED=1 exec "$@"
"""
# Records the Postgres feature hint's argv; HINT_STUB_EXIT makes it fail.
HINT_STUB = """import json, os, sys
with open(os.environ["HINT_LOG"], "a") as log:
    log.write(json.dumps(sys.argv[1:]) + "\\n")
sys.exit(int(os.environ.get("HINT_STUB_EXIT", "0")))
"""
# Stands in for intentd's changed-tests.sh --print-lints: logs its argv and
# prints CHANGED_TESTS_LINTS ("<crate>\\t<target>" lines), then exits
# CHANGED_TESTS_EXIT.
CHANGED_TESTS_STUB = """#!/usr/bin/env bash
printf '%s\\n' "$*" >>"$CHANGED_TESTS_LOG"
printf '%b' "${CHANGED_TESTS_LINTS-}"
[[ -z "${CHANGED_TESTS_EXIT-}" ]] || echo "Usage: changed-tests.sh ..." >&2
exit "${CHANGED_TESTS_EXIT:-0}"
"""
CARGO_STUB = """#!/usr/bin/env bash
printf '%s\\n' "$*" >>"$TEST_SELECT_CARGO_LOG"
"""


class TestSelectTargetTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        # An apostrophe in the checkout path must not break the recipe either.
        self.root = Path(temporary.name) / "reviewer's checkout"
        scripts = self.root / "scripts"
        intentd_scripts = self.root / "packages/intentd/scripts"
        intentd_scripts.mkdir(parents=True)
        (self.root / "packages/intentd/.git").mkdir()
        scripts.mkdir()
        shutil.copy(ROOT / "Makefile", self.root / "Makefile")
        (scripts / "resumable_nextest.py").write_text(RUNNER_STUB)
        (scripts / "check_watch_capacity.py").write_text("")
        (scripts / "postgres_store_hint.py").write_text(HINT_STUB)
        (scripts / "scratch_postgres.py").write_text(SCRATCH_PG_STUB)
        shutil.copy(ROOT / "scripts/intentd_tree_preflight.py", scripts)
        shutil.copy(ROOT / "scripts/source_lint_selection.py", scripts)
        (intentd_scripts / "changed-tests.sh").write_text(CHANGED_TESTS_STUB)
        policy = intentd_scripts / "with-test-policy.sh"
        policy.write_text(POLICY_STUB)
        self.bin = Path(temporary.name) / "bin"
        self.bin.mkdir()
        cargo = self.bin / "cargo"
        cargo.write_text(CARGO_STUB)
        cargo.chmod(0o755)
        self.log = Path(temporary.name) / "runner.jsonl"
        self.cargo_log = Path(temporary.name) / "cargo.log"
        self.hint_log = Path(temporary.name) / "hint.jsonl"
        self.scratch_log = Path(temporary.name) / "scratch.jsonl"
        self.changed_log = Path(temporary.name) / "changed-tests.log"

    def run_make(self, *arguments, env=None):
        # HERMETIC defaults from the host (Linux + working bwrap); pin the
        # unwrapped mode so the runner argv is the same on every host.
        environment = fixture_env(HERMETIC="0", TEST_SELECT_LOG=str(self.log), HINT_LOG=str(self.hint_log),
                                  TEST_SELECT_CARGO_LOG=str(self.cargo_log), SCRATCH_PG_LOG=str(self.scratch_log),
                                  CHANGED_TESTS_LOG=str(self.changed_log),
                                  **(env or {}))
        result = subprocess.run(
            ["make", "--no-print-directory", "test-select", *arguments,
             f"CARGO_BIN_DIR={self.bin}", "RUSTUP_CARGO="],
            cwd=self.root, env=environment, text=True, capture_output=True, timeout=60)
        calls = [json.loads(line) for line in self.log.read_text().splitlines()] if self.log.exists() else []
        return result, calls

    def selection_call(self, calls):
        selections = [call for call in calls if "--filterset" in call["runner"]]
        self.assertEqual(len(selections), 1, calls)
        return selections[0]

    def test_filterset_reaches_runner_byte_for_byte_under_caller_policy(self):
        expression = "test(/it's a $/) | (package(intent-acp) & test(=a  b))"
        result, calls = self.run_make(f"E={expression}", "RESUME=1", "NO_FAIL_FAST=1",
                                      "GATE_FORCE=1", "BUILD_JOBS=3", "TEST_THREADS=4")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(calls[0]["runner"], ["--check-transfer-fixture", str(self.root)],
                         "the transfer fixture preflight runs first, as for make test")
        call = self.selection_call(calls)
        argv = call["runner"]
        self.assertEqual(argv[argv.index("--filterset") + 1], expression)
        self.assertEqual(argv[argv.index("--label") + 1], "test-select")
        for flag, value in (("--resume", "1"), ("--force", "1"), ("--no-fail-fast", "1"),
                            ("--build-jobs", "3"), ("--test-threads", "4"),
                            ("--repo-root", str(self.root)), ("--intentd-dir", "packages/intentd")):
            self.assertEqual(argv[argv.index(flag) + 1], value, flag)
        self.assertNotIn("--plan", argv)
        self.assertEqual(call["policy"], "1", "the runner must run under with-test-policy.sh")

    def test_missing_blank_or_exported_filterset_is_refused_before_anything_runs(self):
        cases = (((), None, "on the make command line"), (("E=",), None, "non-empty"),
                 (("E=   ",), None, "non-empty"),
                 # A stray exported E is not a selection.
                 ((), {"E": "test(/repository_selection/)"}, "on the make command line"))
        for arguments, env, reason in cases:
            with self.subTest(arguments=arguments, env=env):
                result, calls = self.run_make(*arguments, env=env)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("make test-select needs", result.stderr)
                self.assertIn(reason, result.stderr)
                self.assertEqual(calls, [])
                self.assertFalse(self.cargo_log.exists(), "cargo ran before the usage error")

    def test_filterset_is_not_exported_to_children(self):
        result, calls = self.run_make("E=test(/one/)")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual([call["e"] for call in calls], [None] * len(calls))


    def test_features_reach_the_runner_quoted_and_only_from_the_make_line(self):
        # The Postgres store tests are behind intent-store/postgres; without
        # FEATURES the filter selects nothing (and the runner fails the run).
        result, calls = self.run_make("E=test(/one/)", "FEATURES= intent-store/postgres a'b ")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        argv = self.selection_call(calls)["runner"]
        self.assertEqual(argv[argv.index("--features") + 1], "intent-store/postgres a'b",
                         "quoted byte-for-byte; the runner validates and normalizes it")
        self.log.unlink()
        result, calls = self.run_make("E=test(/one/)", "FEATURES=a/b,c ,")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        argv = self.selection_call(calls)["runner"]
        self.assertEqual(argv[argv.index("--features") + 1], "a/b c", "commas become spaces")
        for arguments, env in (((), None), (("FEATURES=",), None), (("FEATURES= , ,",), None),
                               ((), {"FEATURES": ""})):
            with self.subTest(arguments=arguments, env=env):
                self.log.unlink(missing_ok=True)
                result, calls = self.run_make("E=test(/one/)", *arguments, env=env)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertNotIn("--features", self.selection_call(calls)["runner"])

    def test_postgres_feature_hint_gets_the_selection_and_never_fails_the_run(self):
        # Without intent-store/postgres a filtered run silently skips the
        # Postgres store tests (intentd#3672); the hint names them.
        expression = "test(/it's/)"
        for arguments, base in (((), "origin/main"), (("BASE=feature base",), "feature base")):
            with self.subTest(arguments=arguments):
                self.hint_log.unlink(missing_ok=True)
                result, calls = self.run_make(f"E={expression}", "FEATURES=intent-store/postgres,b", *arguments)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                hints = [json.loads(line) for line in self.hint_log.read_text().splitlines()]
                self.assertEqual(hints, [["--label", "test-select", "--intentd-dir", "packages/intentd",
                                          "--base", base, "--features", "intent-store/postgres b",
                                          "--filterset", expression]])
        result, calls = self.run_make("E=test(/one/)", env={"HINT_STUB_EXIT": "1"})
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertTrue([call for call in calls if "--filterset" in call["runner"]], calls)
    def test_pg_runs_only_the_selection_inside_one_scratch_postgres(self):
        result, calls = self.run_make("E=test(/one/)", "FEATURES=intentd-server/postgres", "PG=1")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.selection_call(calls)["pg"], "1")
        self.assertEqual([call["pg"] for call in calls if "--filterset" not in call["runner"]],
                         [None] * (len(calls) - 1), "fixture preflights need no database")
        self.assertEqual([json.loads(line) for line in self.scratch_log.read_text().splitlines()],
                         [["--label", "test-select"]])

    def test_pg_off_never_starts_postgres(self):
        for arguments, env in ((("FEATURES=postgres",), None), (("FEATURES=postgres", "PG=0"), None)):
            with self.subTest(arguments=arguments, env=env):
                self.log.unlink(missing_ok=True)
                result, calls = self.run_make("E=test(/one/)", *arguments, env=env)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertIsNone(self.selection_call(calls)["pg"])
                self.assertFalse(self.scratch_log.exists())

    def test_pg_with_the_server_feature_also_builds_the_router(self):
        # replica_two_process_e2e spawns the intentd-router binary, which
        # builds only with intentd-router/postgres.
        cases = ((("FEATURES=intentd-server/postgres", "PG=1"), "intentd-server/postgres intentd-router/postgres"),
                 (("FEATURES=intentd-server/postgres,intentd-router/postgres", "PG=1"),
                  "intentd-server/postgres intentd-router/postgres"),
                 (("FEATURES=postgres", "PG=1"), "postgres"),
                 (("FEATURES=intent-store/postgres", "PG=1"), "intent-store/postgres"),
                 (("FEATURES=intentd-server/postgres",), "intentd-server/postgres"))
        for arguments, features in cases:
            with self.subTest(arguments=arguments):
                self.log.unlink(missing_ok=True)
                result, calls = self.run_make("E=test(/replica_two_process_e2e/)", *arguments)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                argv = self.selection_call(calls)["runner"]
                self.assertEqual(argv[argv.index("--features") + 1], features)
                added = "adds intentd-router/postgres" in result.stdout + result.stderr
                self.assertEqual(added, "intentd-router/postgres" in features and "PG=1" in arguments
                                 and "intentd-router" not in arguments[0])

    def test_pg_needs_a_postgres_feature_and_a_0_or_1_value(self):
        for arguments, reason in ((("PG=1",), "FEATURES"), (("PG=1", "FEATURES=a/b"), "FEATURES"),
                                  (("PG=yes", "FEATURES=postgres"), "PG=0 or PG=1")):
            with self.subTest(arguments=arguments):
                result, calls = self.run_make("E=test(/one/)", *arguments)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(reason, result.stderr)
                self.assertEqual(calls, [])
                self.assertFalse(self.cargo_log.exists(), "cargo ran before the usage error")

    LINTS = "intent-core\\tfixed_sleep_lint\\nintent-core\\tqueue_entry_egress_lint\\nintentd\\ttmp_hygiene_lint\\n"
    LINT_FILTERSET = ("binary_id(=intent-core::fixed_sleep_lint) | binary_id(=intent-core::queue_entry_egress_lint)"
                      " | binary_id(=intentd::tmp_hygiene_lint)")

    def lint_notes(self, result):
        return [line for line in (result.stdout + result.stderr).splitlines() if "source lint" in line]

    def test_a_crates_change_runs_every_source_lint_after_e(self):
        expression = "test(/it's/)"
        for arguments, base in (((), "origin/main"), (("BASE=feature base", "LINTS=1"), "feature base")):
            with self.subTest(arguments=arguments):
                self.log.unlink(missing_ok=True)
                self.changed_log.unlink(missing_ok=True)
                result, calls = self.run_make(f"E={expression}", "FEATURES=a/b", *arguments,
                                              env={"CHANGED_TESTS_LINTS": self.LINTS})
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertEqual(self.changed_log.read_text(), f"--print-lints --base {base}\n")
                argv = self.selection_call(calls)["runner"]
                self.assertEqual(argv[argv.index("--filterset") + 1], expression, "E itself is unchanged")
                self.assertEqual(argv[argv.index("--extra-filterset") + 1], self.LINT_FILTERSET)
                self.assertEqual(argv[argv.index("--features") + 1], "a/b")
                notes = self.lint_notes(result)
                self.assertEqual(len(notes), 1, result.stdout + result.stderr)
                self.assertIn("3 source lints", notes[0])
                self.assertIn("LINTS=0", notes[0])

    def test_lints_0_skips_the_source_lints(self):
        result, calls = self.run_make("E=test(/one/)", "LINTS=0", env={"CHANGED_TESTS_LINTS": self.LINTS})
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertFalse(self.changed_log.exists(), "LINTS=0 still listed the lints")
        self.assertNotIn("--extra-filterset", self.selection_call(calls)["runner"])
        self.assertEqual(self.lint_notes(result), [])

    def test_make_argument_knobs_from_the_environment_are_refused(self):
        # An exported PG=1 used to be dropped without a word, so a run
        # reported as Postgres skipped every Postgres test (intentd#4594).
        for env, arguments in (({"PG": "1"}, ("FEATURES=intentd-server/postgres",)),
                               ({"PG": "1", "FEATURES": "intentd-server/postgres"}, ()),
                               ({"FEATURES": "intent-store/postgres"}, ()),
                               ({"LINTS": "0"}, ())):
            name = sorted(env)[-1] if "PG" not in env else "PG"
            with self.subTest(env=env):
                result, calls = self.run_make("E=test(/one/)", *arguments, env=env)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(f"pass {name}={env[name]} as a make argument", result.stderr)
                self.assertEqual(calls, [])
                self.assertFalse(self.scratch_log.exists())

    def test_no_crates_change_adds_nothing(self):
        result, calls = self.run_make("E=test(/one/)")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertTrue(self.changed_log.exists())
        self.assertNotIn("--extra-filterset", self.selection_call(calls)["runner"])
        self.assertEqual(self.lint_notes(result), [])

    def test_a_failed_lint_listing_is_named_and_e_still_runs(self):
        # An intentd checkout without --print-lints exits 2; an unknown BASE 4.
        for code in ("2", "4"):
            with self.subTest(code=code):
                self.log.unlink(missing_ok=True)
                result, calls = self.run_make("E=test(/one/)", env={"CHANGED_TESTS_EXIT": code,
                                                                    "CHANGED_TESTS_LINTS": self.LINTS})
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertNotIn("--extra-filterset", self.selection_call(calls)["runner"])
                notes = self.lint_notes(result)
                self.assertEqual(len(notes), 1, result.stdout + result.stderr)
                self.assertIn(f"exited {code}: Usage:", notes[0])
                self.assertIn("make test-changed", notes[0])

    def test_lints_run_inside_the_scratch_postgres_with_e(self):
        result, calls = self.run_make("E=test(/one/)", "FEATURES=intent-store/postgres", "PG=1",
                                      env={"CHANGED_TESTS_LINTS": self.LINTS})
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        call = self.selection_call(calls)
        self.assertEqual(call["pg"], "1")
        self.assertEqual(call["runner"][call["runner"].index("--extra-filterset") + 1], self.LINT_FILTERSET)

    def test_lints_must_be_0_or_1(self):
        for value in ("yes", "0 1"):
            with self.subTest(value=value):
                result, calls = self.run_make("E=test(/one/)", f"LINTS={value}")
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("LINTS=0 or LINTS=1", result.stderr)
                self.assertEqual(calls, [])


if __name__ == "__main__":
    unittest.main()
