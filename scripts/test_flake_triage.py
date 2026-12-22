"""scripts/flake_triage.py (make flake-triage): three-way stress triage of a merge-queue ejection.

The pure parts (run URL, CI log, filterset, statistics, verdict) are tested
directly. The end-to-end tests drive the script against real git repositories
with stub `make` (a fake test-stress that fails as often as the checked-out
tree says) and stub `gh` on PATH.
"""
import datetime
import fcntl
import importlib.util
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import textwrap
import time
import types
import unittest
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from make_fixture_env import fixture_env  # noqa: E402
spec = importlib.util.spec_from_file_location("flake_triage", HERE / "flake_triage.py")
triage = importlib.util.module_from_spec(spec)
sys.modules["flake_triage"] = triage
spec.loader.exec_module(triage)

# gh run view --log-failed prints the escape byte of nextest's colors as the text "^[".
ESC = "^["


def ci_line(text, job="coverage-all"):
    """One `gh run view --log-failed` line: job, step, timestamp, then nextest's colored text."""
    return f"{job}\tUNKNOWN STEP\t2026-11-22T12:11:14.3541243Z {text}"


def colored(status, binary, path, name, counter="(12042/18563)", color="31;1", took="   2.063s"):
    return (f"{ESC}[{color}m{status}{ESC}[0m [{took}] {counter} {ESC}[35;1m{binary}{ESC}[0m "
            f"{ESC}[36m{path}{ESC}[0m{ESC}[36m::{ESC}[0m{ESC}[34;1m{name}{ESC}[0m")


# Shaped like intentd merge_group run 45019263209: a retried failure, a flaky
# test that passed on retry, the final summary repeating the failure, plus a
# second job.
FAILED_LOG = "\n".join([
    ci_line("  SCCACHE_IDLE_TIMEOUT: 0"),
    ci_line(colored("  TRY 1 FAIL", "intent-sourcecontrol", "gitlab_auth::tests", "observed_partial",
                    counter="(───────────)", color="35;1")),
    ci_line(colored("  TRY 1 FAIL", "intentd::bin/intentd", "executor::scripts::tests", "list_race",
                    counter="(───────────)", color="35;1")),
    ci_line(colored("  TRY 2 FAIL", "intent-sourcecontrol", "gitlab_auth::tests", "observed_partial")),
    ci_line(colored("  TRY 2 PASS", "intentd::bin/intentd", "executor::scripts::tests", "list_race",
                    color="32;1")),
    ci_line(colored("        PASS", "intent-acp", "error::classifier_tests", "denylist", color="32;1")),
    ci_line(f"{ESC}[31;1m     Summary{ESC}[0m [1142.489s] 18563 tests run: 18562 passed, 1 failed, 40 skipped"),
    ci_line(colored("   FLAKY 2/2", "intentd::bin/intentd", "executor::scripts::tests", "list_race")),
    ci_line(colored("  TRY 2 FAIL", "intent-sourcecontrol", "gitlab_auth::tests", "observed_partial")),
    ci_line(colored("     TIMEOUT", "intentd-sitter::supervisor_e2e", "", "start_waits")
            .replace(f"{ESC}[36m{ESC}[0m{ESC}[36m::{ESC}[0m", "").replace(ESC, "\x1b"), job="test (ubuntu)"),
    ci_line(f"{ESC}[31;1merror{ESC}[0m: test run failed"),
])

# Shaped like intentd pull_request run 48914207395 (job 150467160982, nextest
# 0.9.151): a test that timed out on both tries. After "TRY n " nextest prints
# its short status words, here TMT.
TIMED_OUT = ("intent-git", "local_changes::tests", "unpushed_count_saturates_at_cap")
TIMED_OUT_LOG = "\n".join(ci_line(line, job="coverage-changed") for line in [
    colored("        SLOW", *TIMED_OUT, counter="(───────────)", color="33;1", took="> 90.000s"),
    colored("TRY 1 TRMNTG", *TIMED_OUT, counter="(───────────)", color="35;1", took=">180.000s"),
    colored("   TRY 1 TMT", *TIMED_OUT, counter="(───────────)", color="35;1", took=" 180.887s"),
    colored("  TRY 2 SLOW", *TIMED_OUT, counter="(───────────)", color="33;1", took="> 90.000s"),
    colored("TRY 2 TRMNTG", *TIMED_OUT, counter="(───────────)", took=">180.000s"),
    colored("   TRY 2 TMT", *TIMED_OUT, counter="( 3000/16852)", took=" 180.771s"),
    f"{ESC}[31;1m  Cancelling{ESC}[0m due to {ESC}[31;1mtest failure{ESC}[0m: {ESC}[1m7{ESC}[0m tests still running",
    f"{ESC}[31;1m     Summary{ESC}[0m [ 720.393s] {ESC}[1m3007{ESC}[0m/{ESC}[1m16852{ESC}[0m tests run: "
    f"{ESC}[1m3006{ESC}[0m {ESC}[32;1mpassed{ESC}[0m, {ESC}[1m1{ESC}[0m {ESC}[31;1mtimed out{ESC}[0m",
    colored("   TRY 2 TMT", *TIMED_OUT, counter="( 3000/16852)", took=" 180.771s"),
    f"{ESC}[31;1merror{ESC}[0m: test run failed",
])


CONTRACT ="transfer_selection_contract::public_import_matches_contract"


def libtest_failure(*tests, style="captured"):
    """What one test binary prints when `tests` fail, as nextest shows it for a failed try too.

    Styles: "captured" (the default harness), "nocapture" (the panic comes
    first, as in the run below) and "split" (--nocapture output that lands
    inside the status line).
    """
    lines = [f"running {len(tests)} tests"]
    for test in tests:
        if style == "captured":
            lines += [f"test {test} ... FAILED"]
        elif style == "nocapture":
            lines += [f"test {test} has been running for over 60 seconds", "",
                      f"thread '{test}' (17801) panicked at crates/x/src/y.rs:680:6:", f"test {test} ... FAILED"]
        else:
            lines += [f"test {test} ... thread '{test}' (17801) panicked at crates/x/src/y.rs:680:6:", "FAILED"]
    lines += ["", "failures:", ""]
    if style == "captured":
        lines += [line for test in tests for line in (f"---- {test} stdout ----", "    left_only", "")]
        lines += [""]
    lines += ["failures:"] + [f"    {test}" for test in tests]
    return lines + ["", f"test result: FAILED. 0 passed; {len(tests)} failed; 0 ignored; finished in 150.19s", ""]


def cargo_test_failure(running, hint, *tests, style="captured"):
    return ([f"     Running {running}", ""] + libtest_failure(*tests, style=style)
            + [f"error: test failed, to rerun pass `{hint}`"])


def ci_lines(lines, job="monorepo-consumer-checks / consumer-checks"):
    return "\n".join(ci_line(line, job=job) for line in lines)


# Shaped like intentd merge_group run 48764664468 (job 149913396364): the
# transfer contract script runs its test with `cargo test`, not nextest.
CARGO_FAILED_LOG = ci_lines([
    "    Finished `test` profile [unoptimized + debuginfo] target(s) in 2m 09s",
    *cargo_test_failure("unittests src/lib.rs (target/debug/deps/intent_svc_transfer-5dc808e54afeba4e)",
                        "-p intent-svc-transfer --lib", CONTRACT, style="nocapture"),
    "transfer-selection: bash scripts/test-transfer-selection-contract.sh --output /tmp/fresh-1.json failed (101)",
    "make: *** [Makefile:220: test-transfer-selection-contract] Error 1",
    "##[error]Process completed with exit code 2.",
]) + "\n"


class RunUrlTests(unittest.TestCase):
    def test_run_job_and_attempt_urls(self):
        base = "https://github.com/intent-hq/intentd/actions/runs/45019263209"
        self.assertEqual(triage.parse_run_url(base), ("intent-hq/intentd", "45019263209", None, None))
        self.assertEqual(triage.parse_run_url(base + "/job/1234?pr=9"), ("intent-hq/intentd", "45019263209", "1234", None))
        self.assertEqual(triage.parse_run_url(base + "/attempts/2"), ("intent-hq/intentd", "45019263209", None, "2"))
        self.assertEqual(triage.parse_run_url("45019263209"), (None, "45019263209", None, None))

    def test_other_urls_are_refused(self):
        for url in ("https://github.com/intent-hq/intentd/pull/3560",
                    "https://example.com/intent-hq/intentd/actions/runs/1", "run 12", ""):
            with self.subTest(url=url), self.assertRaises(triage.TriageError):
                triage.parse_run_url(url)

    def test_queue_branch_names_the_pr(self):
        self.assertEqual(triage.queue_pr("gh-readonly-queue/main/pr-3560-206285df25a90042d445f3701035b1155e6cbcce"), 3560)
        self.assertIsNone(triage.queue_pr("feat/vercel-provider"))


class CiLogTests(unittest.TestCase):
    def test_final_failures_only_in_first_seen_order(self):
        self.assertEqual(triage.failing_tests(FAILED_LOG), [
            ("intent-sourcecontrol", "gitlab_auth::tests::observed_partial"),
            ("intentd-sitter::supervisor_e2e", "start_waits"),
        ], "a test that passed on retry (FLAKY) did not eject the PR")

    def test_a_failure_in_one_job_survives_a_pass_in_another(self):
        log = "\n".join([
            ci_line(colored("  TRY 2 FAIL", "intentd::suite_uds", "uds", "x"), job="coverage-all"),
            ci_line(colored("        PASS", "intentd::suite_uds", "uds", "x", color="32;1"), job="coverage-e2e"),
        ])
        self.assertEqual(triage.failing_tests(log), [("intentd::suite_uds", "uds::x")])

    def test_a_test_that_timed_out_on_every_try_is_named(self):
        self.assertEqual(triage.failing_tests(TIMED_OUT_LOG),
                         [("intent-git", "local_changes::tests::unpushed_count_saturates_at_cap")])

    def status_lines(self, *statuses):
        return "\n".join(ci_line(colored(f"{status:>12}", "probe", "tests", "x")) for status in statuses)

    def test_every_nextest_failure_word_names_the_test(self):
        # nextest 0.9.151: status_str for a test's only try, short_status_str after "TRY n ".
        # Seen in real runs: SIGABRT, SIGSEGV, TIMEOUT, ABORT SIG 10, and TRY 2 ABRT, SEGV, TMT, SIG 10.
        only_try = ["FAIL", "FAIL + LEAK", "LEAK-FAIL", "XFAIL", "TIMEOUT", "ABORT", "ABORT SIG 10",
                    "SIGHUP", "SIGINT", "SIGQUIT", "SIGILL", "SIGTRAP", "SIGABRT", "SIGFPE", "SIGKILL",
                    "SIGSEGV", "SIGPIPE", "SIGALRM", "SIGTERM"]
        retried = ["FAIL", "FL+LK", "LKFAIL", "XFAIL", "TMT", "ABORT", "SIG 10",
                   "HUP", "INT", "QUIT", "ILL", "TRAP", "ABRT", "FPE", "KILL", "SEGV", "PIPE", "ALRM", "TERM"]
        for status in [*only_try, *(f"TRY 2 {word}" for word in retried)]:
            with self.subTest(status=status):
                self.assertEqual(triage.failing_tests(self.status_lines(status)), [("probe", "tests::x")])

    def test_a_status_that_is_not_a_final_failure_names_nothing(self):
        # Passes, progress lines, and a bare signal name: nextest prints that only after "TRY n ".
        for status in ["PASS", "LEAK", "TIMEOUT-PASS", "TRY 2 PASS", "SLOW", "TERMINATING",
                       "TRY 2 SLOW", "TRY 2 TRMNTG", "TRY 2 START", "KILL", "TERM"]:
            with self.subTest(status=status):
                self.assertEqual(triage.failing_tests(self.status_lines(status)), [])

    def test_a_timeout_or_crash_that_passes_on_retry_is_not_named(self):
        for word in ("TMT", "ABRT"):
            with self.subTest(word=word):
                self.assertEqual(triage.failing_tests(self.status_lines(f"TRY 1 {word}", "TRY 2 PASS")), [])

    def test_no_failure_lines(self):
        self.assertEqual(triage.failing_tests(ci_line("error: could not compile `intentd`")), [])

    def test_a_cargo_test_failure_names_its_binary_and_test(self):
        self.assertEqual(triage.failing_tests(CARGO_FAILED_LOG), [("intent-svc-transfer", CONTRACT)])

    def test_the_failures_list_names_a_test_whose_status_line_was_split(self):
        log = ci_lines(cargo_test_failure("unittests src/lib.rs (target/debug/deps/intent_svc_transfer-5d)",
                                          "-p intent-svc-transfer --lib", CONTRACT, style="split"))
        self.assertEqual(triage.failing_tests(log), [("intent-svc-transfer", CONTRACT)])

    def test_cargo_rerun_hints_name_every_kind_of_test_binary(self):
        log = ci_lines([
            *cargo_test_failure("unittests src/lib.rs (target/debug/deps/intent_store-0f)", "-p intent-store --lib",
                                "pool::tests::a", "pool::tests::b"),
            *cargo_test_failure("tests/suite_uds.rs (target/debug/deps/suite_uds-1a)", "-p intentd --test suite_uds",
                                "uds::x"),
            *cargo_test_failure("unittests src/main.rs (target/debug/deps/intentd-2b)", "-p intentd --bin intentd",
                                "executor::tests::y"),
            *cargo_test_failure("unittests examples/demo.rs (target/debug/examples/demo-3c)",
                                "-p intent-acp --example demo", "tests::z"),
            *cargo_test_failure("benches/speed.rs (target/debug/deps/speed-4d)", "-p intent-acp --bench speed",
                                "bench_w"),
            "   Doc-tests intent_core",
            "running 1 test",
            "test crates/intent-core/src/lib.rs - caller (line 12) ... FAILED",
            "failures:",
            "    crates/intent-core/src/lib.rs - caller (line 12)",
            "test result: FAILED. 0 passed; 1 failed; 0 ignored; finished in 0.31s",
            "error: doctest failed, to rerun pass `-p intent-core --doc`",
            "error: 6 targets failed:",
            "    `-p intent-store --lib`",
        ])
        self.assertEqual(triage.failing_tests(log), [
            ("intent-store", "pool::tests::a"), ("intent-store", "pool::tests::b"),
            ("intentd::suite_uds", "uds::x"), ("intentd::bin/intentd", "executor::tests::y"),
            ("intent-acp::example/demo", "tests::z"), ("intent-acp::bench/speed", "bench_w"),
        ], "nextest runs no doctest, so a failed one is not a test to stress")

    def test_a_rerun_hint_with_no_report_of_its_own_takes_no_older_names(self):
        # A `harness = false` target, or a binary that stops before libtest starts, prints no report.
        older = libtest_failure("executor::scripts::tests::list_race")
        bare = ["     Running tests/raw.rs (target/debug/deps/raw-1a)", "raw: could not start",
                "error: test failed, to rerun pass `-p intent-acp --test raw`"]
        self.assertEqual(triage.failing_tests(ci_lines([*older, *bare])), [],
                         "names left by an earlier report (a nextest try) are not this binary's")
        failed_first = cargo_test_failure("unittests src/lib.rs (target/debug/deps/intent_store-0f)",
                                          "-p intent-store --lib", "pool::tests::a")
        self.assertEqual(triage.failing_tests(ci_lines([*failed_first, *bare])), [("intent-store", "pool::tests::a")])
        self.assertEqual(triage.failing_tests(ci_lines([*failed_first, bare[-1]])), [("intent-store", "pool::tests::a")],
                         "a hint uses up the report before it")

    def test_a_rerun_hint_in_another_job_takes_no_names(self):
        log = "\n".join([
            ci_lines(libtest_failure("executor::scripts::tests::list_race"), job="coverage-all"),
            ci_lines(["error: test failed, to rerun pass `-p intent-acp --test raw`"], job="consumer-checks"),
        ])
        self.assertEqual(triage.failing_tests(log), [])

    def test_a_binary_killed_before_its_failures_list_still_names_the_failed_test(self):
        log = ci_lines([
            "     Running unittests src/lib.rs (target/debug/deps/intent_store-0f)",
            "running 3 tests",
            "test pool::tests::must_panic - should panic ... FAILED",
            "test pool::tests::fine ... ok",
            "error: test failed, to rerun pass `-p intent-store --lib`",
            "",
            "Caused by:",
            "  process didn't exit successfully: `target/debug/deps/intent_store-0f` (signal: 6, SIGABRT: process abort signal)",
        ])
        self.assertEqual(triage.failing_tests(log), [("intent-store", "pool::tests::must_panic")])

    def test_libtest_output_of_a_nextest_try_is_not_a_cargo_failure(self):
        # nextest prints the test binary's own output for each failed try.
        retried = [
            ci_line(colored("  TRY 1 FAIL", "intentd::bin/intentd", "executor::scripts::tests", "list_race")),
            ci_lines(libtest_failure("executor::scripts::tests::list_race"), job="coverage-all"),
            ci_line(colored("  TRY 2 PASS", "intentd::bin/intentd", "executor::scripts::tests", "list_race",
                            color="32;1")),
        ]
        self.assertEqual(triage.failing_tests("\n".join(retried)), [])
        later = ci_lines(cargo_test_failure("unittests src/lib.rs (target/debug/deps/intent_svc_transfer-5d)",
                                            "-p intent-svc-transfer --lib", CONTRACT), job="coverage-all")
        self.assertEqual(triage.failing_tests("\n".join([*retried, later])), [("intent-svc-transfer", CONTRACT)],
                         "a later cargo test failure in the same job owns only its own tests")

    def test_a_nextest_pass_does_not_hide_a_cargo_test_failure(self):
        log = "\n".join([
            CARGO_FAILED_LOG.rstrip("\n"),
            ci_line(colored("        PASS", "intent-svc-transfer", "transfer_selection_contract",
                            "public_import_matches_contract", color="32;1"),
                    job="monorepo-consumer-checks / consumer-checks"),
        ])
        self.assertEqual(triage.failing_tests(log), [("intent-svc-transfer", CONTRACT)])

    def test_filterset_pins_binary_and_exact_test_name(self):
        self.assertEqual(
            triage.filterset_for([("intentd::bin/intentd", "executor::tests::a"), ("intent-acp", "b")]),
            "(binary_id(=intentd::bin/intentd) & test(=executor::tests::a)) | (binary_id(=intent-acp) & test(=b))")


class StatisticsTests(unittest.TestCase):
    def test_one_sided_fisher(self):
        self.assertAlmostEqual(triage.p_worse(0, 100, 0, 100), 1.0)
        self.assertAlmostEqual(triage.p_worse(1, 200, 0, 200), 0.5)
        self.assertLess(triage.p_worse(5, 100, 0, 100), 0.05)
        self.assertGreater(triage.p_worse(3, 100, 0, 100), 0.05)
        self.assertGreater(triage.p_worse(0, 100, 5, 100), 0.99)


def ran(failed, runs=200):
    return triage.Cell("ran", runs, failed)


class VerdictTests(unittest.TestCase):
    def check(self, main, merged, pr, expected, note=None):
        verdict, notes = triage.verdict(main, merged, pr)
        self.assertEqual(verdict, expected)
        if note:
            self.assertIn(note, " ".join(notes))
        return notes

    def test_fails_on_main(self):
        # intentd#3560's script list race: 54/200 on main.
        self.check(ran(54), ran(60), ran(0), triage.FAILS_ON_MAIN)
        self.check(ran(1), ran(0), ran(0), triage.FAILS_ON_MAIN)

    def test_caused_by_this_pr(self):
        self.check(ran(0), ran(80), ran(75), triage.CAUSED_BY_PR)
        self.check(ran(1), ran(177), ran(170), triage.CAUSED_BY_PR, "main also fails 1/200")
        self.check(ran(0), ran(30), ran(0), triage.CAUSED_BY_PR, "only once merged with main")
        self.check(triage.Cell("absent"), ran(1), ran(1), triage.CAUSED_BY_PR, "not on main")

    def test_inconclusive(self):
        self.check(ran(0), ran(1), ran(0), triage.INCONCLUSIVE, "raise COUNT")
        self.check(ran(0), ran(0), ran(0), triage.INCONCLUSIVE, "LOAD=1")
        self.check(ran(0), ran(0), ran(40), triage.INCONCLUSIVE, "PR branch alone")
        self.check(triage.Cell("error", detail="exit 101"), ran(9), ran(9), triage.INCONCLUSIVE, "exit 101")
        self.check(ran(0), triage.Cell("invalid"), ran(9), triage.INCONCLUSIVE, "merged")
        self.check(triage.Cell("absent"), ran(0), ran(0), triage.INCONCLUSIVE)
        self.check(ran(3), triage.Cell("absent"), ran(3), triage.INCONCLUSIVE, "merged")

    def test_conflict_compares_the_pr_head(self):
        self.check(ran(0), triage.Cell("conflict"), ran(90), triage.CAUSED_BY_PR, "does not merge cleanly")
        self.check(ran(40), triage.Cell("conflict"), ran(45), triage.FAILS_ON_MAIN)


# Fake `make test-stress`: the checked-out tree's `flaky` file holds
# "<test name> <failures>" lines (failures out of COUNT); an `absent` file
# means the filter selects nothing; a `broken` file is a build failure.
MAKE_STUB = r'''#!/usr/bin/env python3
import json, os, subprocess, sys, uuid
args = dict(a.split("=", 1) for a in sys.argv[1:] if "=" in a and not a.startswith("-"))
tree = args["INTENTD_DIR"]
head = subprocess.run(["git", "-C", tree, "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
with open(os.environ["STUB_LOG"], "a") as log:
    log.write(json.dumps({"argv": sys.argv[1:], "head": head,
                          "makeflags": os.environ.get("MAKEFLAGS"), "level": os.environ.get("MAKELEVEL")}) + "\n")
print("[test-stress] testing intentd: " + tree)
if os.path.exists(os.path.join(tree, "broken")):
    print("error: could not compile", file=sys.stderr)
    sys.exit(101)
count = int(args.get("COUNT", "100"))
record = os.path.join(args["GATE_CACHE_DIR"], "stress", uuid.uuid4().hex)
os.makedirs(record)
by_test, failures, failed_iterations = {}, {}, 0
status = 0
if os.path.exists(os.path.join(tree, "absent")):
    status = 4
else:
    for line in open(os.path.join(tree, "flaky")).read().splitlines():
        name, failed = line.rsplit(" ", 1)
        by_test[name] = {"runs": count, "failed": int(failed)}
        failed_iterations = max(failed_iterations, int(failed))
        if int(failed):
            failures["src/lib.rs:7"] = failures.get("src/lib.rs:7", 0) + int(failed)
            status = 100  # nextest's exit when a test failed
summary = {"iterations": 0 if status == 4 else count, "failed_iterations": failed_iterations,
           "by_test": by_test, "failures": failures, "stress_count": count, "exit_code": status,
           "load": args.get("LOAD") == "1", "stall": args.get("STALL") == "1", "stalls": 0,
           # nextest_stress keeps exit 1 when the load died but a test also failed.
           "load_failures": ["yes exited 1"] if os.path.exists(os.path.join(tree, "loadfail")) else [],
           "stall_failures": []}
json.dump(summary, open(os.path.join(record, "summary.json"), "w"))
print(f"[test-stress] stress: {count}/{count} iterations")
print(f"[test-stress] record: {record}")
sys.exit(status)
'''

GH_STUB = r'''#!/usr/bin/env python3
import json, os, sys
with open(os.environ["STUB_LOG"], "a") as log:
    log.write(json.dumps({"gh": sys.argv[1:]}) + "\n")
if sys.argv[1:3] == ["pr", "list"]:
    if os.environ.get("STUB_PR_LIST_FAIL"):
        print(os.environ["STUB_PR_LIST_FAIL"], file=sys.stderr)
        sys.exit(1)
    state = sys.argv[sys.argv.index("--state") + 1] if "--state" in sys.argv else "open"
    if state == "merged" and os.environ.get("STUB_MERGED_PR_LIST_FAIL"):
        print(os.environ["STUB_MERGED_PR_LIST_FAIL"], file=sys.stderr)
        sys.exit(1)
    path = os.environ.get("STUB_MERGED_PRS" if state == "merged" else "STUB_OPEN_PRS")
    print(open(path).read() if path else "[]")
elif "--json" in sys.argv:
    print(json.dumps({"headBranch": os.environ["STUB_HEAD_BRANCH"], "event": "merge_group",
                      "headSha": os.environ.get("STUB_HEAD_SHA", "0" * 40),
                      "url": "https://github.com/x/y/actions/runs/1"}))
elif "--log-failed" in sys.argv:
    sys.stdout.write(open(os.environ["STUB_FAILED_LOG"]).read())
else:
    sys.exit("unexpected gh call")
'''

TEST = "intentd::bin/intentd executor::scripts::tests::list_race"

# Failing tests from CI's store-postgres job: two gated, one SQLite-only test
# in a binary that also holds a gated `mod postgres`.
FAILED_POSTGRES_LOG = "\n".join([
    ci_line(colored("  TRY 2 FAIL", "intent-store::postgres_backend", "parity", "lists_match")),
    ci_line(colored("  TRY 2 FAIL", "intentd-server::status_extras", "postgres", "one_wins")),
    ci_line(colored("  TRY 2 FAIL", "intentd-server::status_extras", "status", "reports_disk")),
]) + "\n"
# Sources the RUN= feature inference reads in the intentd checkout.
POSTGRES_SOURCES = {
    "crates/intent-store/tests/postgres_backend.rs": '#![cfg(feature = "postgres")]\nmod parity;\n',
    "crates/intentd-server/tests/status_extras.rs":
        '#[tokio::test]\nasync fn reports_disk() {}\n\n#[cfg(feature = "postgres")]\nmod postgres {\n'
        '    #[tokio::test]\n    async fn one_wins() {}\n}\n',
}


class PostgresFeatureTests(unittest.TestCase):
    """RUN= adds a postgres feature only for failing tests that need it to build."""

    def features(self, files, *tests):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name, text in files.items():
                (root / name).parent.mkdir(parents=True, exist_ok=True)
                (root / name).write_text(text)
            return triage.postgres_features(root, [tuple(test.split(" ", 1)) for test in tests])

    def test_a_gated_test_file_needs_its_crates_feature(self):
        files = {"crates/a/tests/whole.rs": '#![cfg(all(unix, feature = "postgres"))]\n',
                 "crates/b/tests/dir/main.rs": '#![cfg(feature = "postgres")]\n'}
        self.assertEqual(self.features(files, "a::whole x::y", "b::dir z"), ["a/postgres", "b/postgres"])

    def test_only_the_gated_part_of_a_mixed_file_counts(self):
        files = {"crates/a/tests/mixed.rs": (
            '#[test]\nfn plain() {}\n#[cfg(feature = "postgres")]\n#[test]\nfn only_pg() {}\n'
            '#[cfg(feature = "postgres")]\nmod postgres {\n    #[test]\n    fn inner() {}\n}\n')}
        self.assertEqual(self.features(files, "a::mixed plain"), [], "a SQLite-only test needs no database")
        self.assertEqual(self.features(files, "a::mixed only_pg"), ["a/postgres"])
        self.assertEqual(self.features(files, "a::mixed postgres::inner"), ["a/postgres"])

    def test_lib_tests_under_a_gated_module(self):
        files = {"crates/a/src/lib.rs": 'pub mod plain;\n#[cfg(feature = "postgres")]\npub mod postgres;\n'}
        self.assertEqual(self.features(files, "a postgres::backend::tests::x"), ["a/postgres"])
        self.assertEqual(self.features(files, "a plain::tests::x"), [])

    def test_unknown_sources_and_binaries_add_nothing(self):
        self.assertEqual(self.features({}, "a::gone x", "intentd::bin/intentd y"), [])


class TestSourceFileTests(unittest.TestCase):
    """Map nextest (binary_id, test_name) pairs to repo-relative source files."""

    def resolve(self, files, binary, test):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name, text in files.items():
                (root / name).parent.mkdir(parents=True, exist_ok=True)
                (root / name).write_text(text)
            return triage.test_source_file(root, binary, test)

    def test_lib_modules_inline_and_separate_test_files(self):
        files = {
            "crates/intent-services/src/lib.rs": "mod auto_commit;\nmod events;\n",
            "crates/intent-services/src/auto_commit.rs": "#[cfg(test)]\nmod tests;\n",
            "crates/intent-services/src/auto_commit/tests.rs": "#[test]\nfn a_lagged_bus() {}\n",
            "crates/intent-services/src/events/mod.rs": "mod bus;\n",
            "crates/intent-services/src/events/bus.rs": "mod nats;\n",
            "crates/intent-services/src/events/bus/nats/mod.rs": "#[cfg(test)]\nmod tests;\n",
            "crates/intent-services/src/events/bus/nats/tests.rs": "#[test]\nfn oversize() {}\n",
            "crates/intent-sourcecontrol/src/lib.rs": "mod gitlab_auth;\n",
            "crates/intent-sourcecontrol/src/gitlab_auth.rs": "mod tests { #[test] fn observed_partial() {} }\n",
            "crates/foo/src/lib.rs": "mod bar;\n",
            "crates/foo/src/bar.rs": "mod tests { mod helpers; }\n",
            "crates/foo/src/bar/tests/helpers.rs": "#[test]\nfn deep() {}\n",
        }
        self.assertEqual(
            self.resolve(files, "intent-services", "auto_commit::tests::a_lagged_bus"),
            "crates/intent-services/src/auto_commit/tests.rs")
        self.assertEqual(
            self.resolve(files, "intent-services", "events::bus::nats::tests::oversize"),
            "crates/intent-services/src/events/bus/nats/tests.rs")
        self.assertEqual(
            self.resolve(files, "intent-sourcecontrol", "gitlab_auth::tests::observed_partial"),
            "crates/intent-sourcecontrol/src/gitlab_auth.rs")
        self.assertEqual(
            self.resolve(files, "foo", "bar::tests::helpers::deep"),
            "crates/foo/src/bar/tests/helpers.rs")

    def test_bin_and_integration_test_targets_and_path_attributes(self):
        files = {
            "crates/intentd/src/main.rs": "mod executor;\n",
            "crates/intentd/src/executor.rs": "mod scripts;\n",
            "crates/intentd/src/executor/scripts.rs": "mod tests;\n",
            "crates/intentd/src/executor/scripts/tests.rs": "#[test]\nfn list_race() {}\n",
            "crates/foo/src/bin/helper.rs": "mod sub;\n",
            "crates/foo/src/bin/helper/sub.rs": "#[test]\nfn check() {}\n",
            "crates/intentd/tests/suite_uds.rs": "mod uds_accept_changes;\n",
            "crates/intentd/tests/uds_accept_changes.rs": "#[test]\nfn ok() {}\n",
            "crates/intent-store/tests/postgres_backend.rs":
                '#[path = "postgres_backend/agent_counts.rs"]\n#[cfg(test)]\nmod agent_counts;\n',
            "crates/intent-store/tests/postgres_backend/agent_counts.rs": "#[test]\nfn counts() {}\n",
            "crates/intentd-sitter/tests/supervisor_e2e.rs": "#[test]\nfn start_waits() {}\n",
            "crates/bar/tests/dir_suite/main.rs": "mod inner;\n",
            "crates/bar/tests/dir_suite/inner.rs": "#[test]\nfn runs() {}\n",
            "crates/intent-services/src/lib.rs": "mod repo;\n",
            "crates/intent-services/src/repo.rs": '#[path = "repo/custom_tests.rs"]\nmod tests;\n',
            "crates/intent-services/src/repo/custom_tests.rs": "#[test]\nfn x() {}\n",
        }
        self.assertEqual(
            self.resolve(files, "intentd::bin/intentd", "executor::scripts::tests::list_race"),
            "crates/intentd/src/executor/scripts/tests.rs")
        self.assertEqual(
            self.resolve(files, "foo::bin/helper", "sub::check"),
            "crates/foo/src/bin/helper/sub.rs")
        self.assertEqual(
            self.resolve(files, "intentd::suite_uds", "uds_accept_changes::ok"),
            "crates/intentd/tests/uds_accept_changes.rs")
        self.assertEqual(
            self.resolve(files, "intent-store::postgres_backend", "agent_counts::counts"),
            "crates/intent-store/tests/postgres_backend/agent_counts.rs")
        self.assertEqual(
            self.resolve(files, "intentd-sitter::supervisor_e2e", "start_waits"),
            "crates/intentd-sitter/tests/supervisor_e2e.rs")
        self.assertEqual(
            self.resolve(files, "bar::dir_suite", "inner::runs"),
            "crates/bar/tests/dir_suite/inner.rs")
        self.assertEqual(
            self.resolve(files, "intent-services", "repo::tests::x"),
            "crates/intent-services/src/repo/custom_tests.rs")

    def test_missing_or_escaping_paths_are_ignored(self):
        with tempfile.TemporaryDirectory() as directory:
            outer = Path(directory)
            (outer / "outside.rs").write_text("#[test]\nfn t() {}\n")
            repo = outer / "intentd"
            target = repo / "crates/a/src/lib.rs"
            target.parent.mkdir(parents=True)
            target.write_text('#[path = "../../../../outside.rs"]\nmod escaped;\n')
            self.assertIsNone(triage.test_source_file(repo, "a", "escaped::t"))
            self.assertIsNone(triage.test_source_file(repo, "missing", "x::t"))

    def test_include_macro_resolves_included_test_file(self):
        files = {
            "crates/intent-svc-runtime/src/lib.rs": "mod script_ops;\n",
            "crates/intent-svc-runtime/src/script_ops.rs":
                '#[cfg(test)]\nmod tests {\n    include!("script_ops/cwd_tests.rs");\n}\n',
            "crates/intent-svc-runtime/src/script_ops/cwd_tests.rs": "#[test]\nfn inherits_cwd() {}\n",
        }
        self.assertEqual(
            self.resolve(files, "intent-svc-runtime", "script_ops::tests::inherits_cwd"),
            "crates/intent-svc-runtime/src/script_ops/cwd_tests.rs")

    def test_source_files_resolve_across_revisions_without_stopping_at_unverified_ancestors(self):
        with tempfile.TemporaryDirectory() as directory:
            main_root, pr_root = Path(directory) / "main", Path(directory) / "pr"
            files = {
                main_root: {
                    "crates/a/src/lib.rs": "mod existing;\n",
                    "crates/a/src/existing.rs": "mod tests { #[test] fn moved() {} }\n",
                    "crates/a/tests/one.rs": "#[test]\nfn t1() {}\n#[test]\nfn t2() {}\n",
                },
                pr_root: {
                    "crates/a/src/lib.rs": "mod existing;\nmod added_in_pr;\n",
                    "crates/a/src/existing.rs": "#[cfg(test)]\nmod tests;\n",
                    "crates/a/src/existing/tests.rs": "#[test]\nfn moved() {}\n",
                    "crates/a/src/added_in_pr.rs": "#[cfg(test)]\nmod tests { #[test] fn pr_only() {} }\n",
                    "crates/a/tests/one.rs": "#[test]\nfn t1() {}\n#[test]\nfn t2() {}\n",
                    "crates/a/tests/two.rs": "#[test]\nfn t3() {}\n",
                },
            }
            for root, tree in files.items():
                for rel, text in tree.items():
                    (root / rel).parent.mkdir(parents=True, exist_ok=True)
                    (root / rel).write_text(text)
            # On main, crates/a/src/lib.rs exists but does not define added_in_pr; must not return lib.rs.
            self.assertIsNone(triage.test_source_file(main_root, "a", "added_in_pr::tests::pr_only"))
            self.assertEqual(
                triage.test_source_files([main_root, pr_root], [("a", "added_in_pr::tests::pr_only")]),
                ["crates/a/src/added_in_pr.rs"])
            # A test moved from inline existing.rs on main to existing/tests.rs on PR collects both locations.
            self.assertEqual(
                triage.test_source_files([main_root, pr_root], [("a", "existing::tests::moved")]),
                ["crates/a/src/existing.rs", "crates/a/src/existing/tests.rs"])
            # Deduplication preserves first-seen order across roots.
            resolved = triage.test_source_files(
                [main_root, pr_root],
                [("a::one", "t1"), ("a::one", "t2"), ("a::two", "t3"), ("a::gone", "t4")])
            self.assertEqual(resolved, ["crates/a/tests/one.rs", "crates/a/tests/two.rs"])


class OverlappingPrTests(unittest.TestCase):
    """Filter, deduplicate, sort and format open and recently merged overlapping PRs."""

    def test_filters_by_file_age_state_and_own_pr(self):
        now = datetime.datetime(2026, 12, 13, 12, 0, 0, tzinfo=datetime.timezone.utc)
        cutoff = now - datetime.timedelta(hours=48)
        target_files = {
            "crates/intent-services/src/auto_commit/tests.rs",
            "crates/intent-services/src/events/bus/nats/tests.rs",
        }
        rows = [
            {"number": 4360, "title": "test(auto-commit): wait\nfor job", "state": "OPEN", "isDraft": True,
             "url": "https://github.com/intent-hq/intentd/pull/4360", "headRefName": "fix/auto-commit",
             "isCrossRepository": False, "mergedAt": None,
             "files": [{"path": "crates/intent-services/src/auto_commit/tests.rs"}]},
            {"number": 4399, "title": "own PR", "state": "OPEN", "isDraft": False,
             "url": "https://github.com/intent-hq/intentd/pull/4399", "headRefName": "feat/mine",
             "isCrossRepository": False, "mergedAt": None,
             "files": [{"path": "crates/intent-services/src/auto_commit/tests.rs"}]},
            {"number": 4392, "title": "fix(events): NATS subscribe barrier", "state": "MERGED", "isDraft": False,
             "url": "https://github.com/intent-hq/intentd/pull/4392", "headRefName": "fix/nats",
             "isCrossRepository": False, "mergedAt": "2026-12-12T09:41:46Z",
             "files": [{"path": "crates/intent-services/src/events/bus/nats/tests.rs"}]},
            {"number": 4100, "title": "old merged PR", "state": "MERGED", "isDraft": False,
             "url": "https://github.com/intent-hq/intentd/pull/4100", "headRefName": "fix/old",
             "isCrossRepository": False, "mergedAt": "2026-12-10T11:59:59Z",
             "files": [{"path": "crates/intent-services/src/auto_commit/tests.rs"}]},
            {"number": 4400, "title": "closed duplicate", "state": "CLOSED", "isDraft": False,
             "url": "https://github.com/intent-hq/intentd/pull/4400", "headRefName": "fix/dup",
             "isCrossRepository": False, "mergedAt": None,
             "files": [{"path": "crates/intent-services/src/auto_commit/tests.rs"}]},
            {"number": 4405, "title": "unrelated file", "state": "OPEN", "isDraft": False,
             "url": "https://github.com/intent-hq/intentd/pull/4405", "headRefName": "feat/other",
             "isCrossRepository": False, "mergedAt": None,
             "files": [{"path": "crates/intent-core/src/lib.rs"}]},
            # Duplicate entry for #4392 that was open during call 1 and merged during call 2.
            {"number": 4392, "title": "fix(events): NATS subscribe barrier", "state": "OPEN", "isDraft": False,
             "url": "https://github.com/intent-hq/intentd/pull/4392", "headRefName": "fix/nats",
             "isCrossRepository": False, "mergedAt": None,
             "files": [{"path": "crates/intent-services/src/events/bus/nats/tests.rs"}]},
        ]
        overlaps = triage.match_overlapping_prs(rows, target_files, cutoff=cutoff, own_pr=4399)
        self.assertEqual([pr["number"] for pr in overlaps], [4360, 4392])
        self.assertEqual(overlaps[0]["state"], "open")
        self.assertTrue(overlaps[0]["is_draft"])
        self.assertEqual(overlaps[0]["title"], "test(auto-commit): wait for job")
        self.assertEqual(overlaps[1]["state"], "merged")
        self.assertEqual(overlaps[1]["merged_at"], "2026-12-12T09:41:46Z")
        lines = triage.format_overlapping_prs(overlaps)
        self.assertIn("[#4360](https://github.com/intent-hq/intentd/pull/4360) (open, draft):", lines[0])
        self.assertIn("[#4392](https://github.com/intent-hq/intentd/pull/4392) (merged 2026-12-12T09:41:46Z):", lines[1])

    def test_own_branch_skips_same_repo_open_pr_only(self):
        now = datetime.datetime(2026, 12, 13, 12, 0, 0, tzinfo=datetime.timezone.utc)
        cutoff = now - datetime.timedelta(hours=48)
        files = [{"path": "crates/a/tests/t.rs"}]
        rows = [
            {"number": 10, "title": "mine", "state": "OPEN", "url": "https://x/10",
             "headRefName": "fix/it", "isCrossRepository": False, "files": files},
            {"number": 11, "title": "fork", "state": "OPEN", "url": "https://x/11",
             "headRefName": "fix/it", "isCrossRepository": True, "files": files},
            {"number": 12, "title": "already merged", "state": "MERGED", "url": "https://x/12",
             "headRefName": "fix/it", "isCrossRepository": False, "mergedAt": "2026-12-13T01:00:00Z", "files": files},
        ]
        overlaps = triage.match_overlapping_prs(rows, {"crates/a/tests/t.rs"}, cutoff=cutoff, own_branch="fix/it")
        self.assertEqual([pr["number"] for pr in overlaps], [11, 12])

    def test_failing_test_pairs_prefers_deciding_and_run_tests(self):
        tests = [
            {"test": "a::one fail_t", "verdict": triage.FAILS_ON_MAIN},
            {"test": "a::two ok_t", "verdict": triage.NO_FAILURES},
        ]
        self.assertEqual(
            triage.failing_test_pairs(tests, ["a::one fail_t", "a::two ok_t"], []),
            [("a::one", "fail_t")])
        self.assertEqual(
            triage.failing_test_pairs(tests, ["a::one fail_t", "a::two ok_t"], [("a::two", "ok_t")]),
            [("a::one", "fail_t"), ("a::two", "ok_t")])
        all_ok = [{"test": "a::one ok_t", "verdict": triage.NO_FAILURES}]
        self.assertEqual(
            triage.failing_test_pairs(all_ok, ["a::one ok_t"], []),
            [("a::one", "ok_t")], "inconclusive all-passing run falls back to selected tests")


def git(cwd, *args):
    return subprocess.run(["git", "-C", str(cwd), *args], check=True, capture_output=True, text=True,
                          env={**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
                               "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}).stdout.strip()


def running(pid):
    """Whether pid is alive; a killed process may linger briefly as a zombie until it is reaped."""
    deadline = time.monotonic() + 5
    while True:
        try:
            if Path("/proc/self").exists():
                state = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0]
            else:
                os.kill(pid, 0)
                state = "?"
        except OSError:
            return False
        if state in ("Z", "X"):
            return False
        if time.monotonic() > deadline:
            return True
        time.sleep(0.05)


class StopSignalWindowTests(unittest.TestCase):
    """A stop signal that fires the moment stress() restores a handler, once the build has a child."""

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.tmp = Path(temporary.name)
        self.pids = self.tmp / "pids"
        (self.tmp / "bin").mkdir()
        (self.tmp / "bin" / "make").write_text(f"""#!/bin/sh
(trap '' TERM; sleep 30) &
echo $! > '{self.pids}.tmp' && mv '{self.pids}.tmp' '{self.pids}'
wait
""")
        (self.tmp / "bin" / "make").chmod(0o755)
        for sig in triage.STOP_SIGNALS:
            self.addCleanup(signal.signal, sig, signal.getsignal(sig))

    def stress_firing(self, fired, error):
        """Run stress(), raising error right after the second signal.signal(fired, ...): its restore."""
        real, calls = signal.signal, []

        def restore(sig, handler):
            previous = real(sig, handler)
            if sig == fired:
                calls.append(handler)
                if len(calls) == 2:
                    deadline = time.monotonic() + 10
                    while not self.pids.exists() and time.monotonic() < deadline:
                        time.sleep(0.01)
                    raise error
            return previous

        args = types.SimpleNamespace(repo_root=self.tmp, filterset="test(=list_race)", cache_dir=self.tmp)
        with mock.patch.dict(os.environ, PATH=f"{self.tmp / 'bin'}{os.pathsep}{os.environ['PATH']}"), \
                mock.patch.object(triage.signal, "signal", restore), self.assertRaises(type(error)):
            triage.stress(triage.Revision("main", "c", "d"), self.tmp, args, [], self.tmp)
        self.assertGreaterEqual(len(calls), 2, "stress() restores the handler it replaced")
        self.assertFalse(running(int(self.pids.read_text())), "the stress run's process group is stopped")

    def test_a_signal_right_after_the_handlers_are_restored_still_stops_the_build(self):
        self.stress_firing(signal.SIGHUP, SystemExit(128 + signal.SIGHUP))

    def test_a_signal_that_cuts_the_restore_short_leaves_no_handler_that_swallows_the_next(self):
        class Terminated(Exception):
            pass

        def terminated(_signum, _frame):
            raise Terminated

        signal.signal(signal.SIGTERM, terminated)
        # Ctrl-C right after SIGINT's handler is back, before SIGTERM's is.
        self.stress_firing(signal.SIGINT, KeyboardInterrupt())
        with self.assertRaises(Terminated, msg="a later kill still reaches the original handler"):
            os.kill(os.getpid(), signal.SIGTERM)
            time.sleep(1)


class EndToEndTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.tmp = Path(temporary.name)
        self.root = self.tmp / "reviewer's monorepo"
        (self.root / "scripts").mkdir(parents=True)
        self.origin = self.tmp / "origin.git"
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(self.origin)], check=True)
        self.src = self.root / "packages/intentd"
        subprocess.run(["git", "clone", "-q", str(self.origin), str(self.src)], check=True, capture_output=True)
        git(self.src, "checkout", "-q", "-b", "main")
        self.cache = self.tmp / "gate-runs"
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        for name, body in (("make", MAKE_STUB), ("gh", GH_STUB)):
            (self.bin / name).write_text(body)
            (self.bin / name).chmod(0o755)
        self.log = self.tmp / "stub.jsonl"
        # PG=1's preflight finds Postgres here; the fake make never starts it.
        self.pg_bin = self.tmp / "pg-bin"
        self.pg_bin.mkdir()
        (self.pg_bin / "initdb").write_text("")

    def commit(self, files, message, branch="main", parent=None):
        if parent:
            git(self.src, "checkout", "-q", "-B", branch, parent)
        else:
            git(self.src, "checkout", "-q", "-B", branch)
        for name, text in files.items():
            path = self.src / name
            if text is None:
                path.unlink()
            else:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(text)
        git(self.src, "add", "-A")
        git(self.src, "commit", "-q", "-m", message)
        return git(self.src, "rev-parse", "HEAD")

    def push(self, *refspecs):
        git(self.src, "push", "-q", "--force", "origin", *refspecs)

    def triage(self, *args, env=None):
        environment = {k: v for k, v in os.environ.items()
                       if k not in {"MAKEFLAGS", "MFLAGS", "MAKELEVEL", "INTENT_STORE_TEST_PG_URL"}}
        environment.update(PATH=f"{self.bin}{os.pathsep}{os.environ['PATH']}", STUB_LOG=str(self.log),
                           MAKEFLAGS=" -- E=stale", MAKELEVEL="1")
        environment.update({"PG_BIN": str(self.pg_bin), **(env or {})})
        result = subprocess.run(
            [sys.executable, str(HERE / "flake_triage.py"), "--repo-root", str(self.root),
             "--intentd-dir", "packages/intentd", "--cache-dir", str(self.cache), *args],
            env=environment, text=True, capture_output=True, timeout=120)
        calls = [json.loads(line) for line in self.log.read_text().splitlines()] if self.log.exists() else []
        self.log.unlink(missing_ok=True)
        return result, calls

    def stress_calls(self, calls):
        return [call for call in calls if "argv" in call]

    def verdict_line(self, result):
        lines = [line for line in result.stdout.splitlines() if line.startswith("[flake-triage] verdict:")]
        self.assertEqual(len(lines), 1, result.stdout + result.stderr)
        return lines[0]

    def report(self, result):
        line = next(line for line in result.stdout.splitlines() if line.startswith("[flake-triage] report:"))
        directory = Path(line.split(": ", 1)[1])
        return json.loads((directory / "report.json").read_text()), (directory / "report.md").read_text()

    def test_flaky_on_main_with_a_pr_number(self):
        # A broad E also selects a healthy test; it must not make the verdict inconclusive.
        old = self.commit({"flaky": f"{TEST} 54\nintentd::bin/intentd stable 0\n", "a": "1"}, "base")
        pr = self.commit({"feature": "x"}, "feature", branch="feature", parent=old)
        main = self.commit({"a": "2"}, "newer main", parent=old)
        self.push("main", f"{pr}:refs/pull/7/head")
        git(self.src, "checkout", "-q", "--detach", old)
        result, calls = self.triage("--pr", "7", "--filterset", "test(=list_race)",
                                    "--stress-arg", "COUNT=200", "--stress-arg", "LOAD=1",
                                    "--stress-arg", "MAX_MINUTES=30")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.verdict_line(result), "[flake-triage] verdict: fails on main")
        stress = self.stress_calls(calls)
        self.assertEqual(len(stress), 3)
        main_call, merged_call, pr_call = stress
        self.assertEqual(main_call["head"], main, "BASE defaults to the freshly fetched origin/main")
        self.assertEqual(pr_call["head"], pr)
        merged_parents = git(self.src, "rev-list", "--parents", "-n1", merged_call["head"]).split()[1:]
        self.assertEqual(merged_parents, [main, pr], "merged = main + PR head, as the merge queue tests it")
        for call in stress:
            argv = call["argv"]
            self.assertIn("test-stress", argv)
            self.assertIn("E=test(=list_race)", argv)
            self.assertIn("COUNT=200", argv)
            self.assertIn("LOAD=1", argv)
            # Per-test rates compare fixed sample sizes: no early stop unless asked.
            self.assertIn("MAX_FAILS=all", argv)
            self.assertIn("MAX_MINUTES=30", argv)
            self.assertNotIn("MAX_MINUTES=0", argv)
            self.assertIn(f"GATE_CACHE_DIR={self.cache}", argv)
            self.assertIsNone(call["makeflags"], "the outer make's variables must not leak into the stress run")
            self.assertIsNone(call["level"])
        trees = {Path(arg.split("=", 1)[1]) for call in stress for arg in call["argv"] if arg.startswith("INTENTD_DIR=")}
        self.assertEqual(len(trees), 3, "each revision runs in its own worktree")
        self.assertEqual(git(self.src, "rev-parse", "HEAD"), old, "the source checkout is left alone")
        report, markdown = self.report(result)
        self.assertEqual(report["verdict"], "fails on main")
        self.assertEqual(report["tests"][0]["test"], TEST)
        self.assertEqual([report["tests"][0]["cells"][r]["failed"] for r in ("main", "merged", "pr")], [54, 54, 54])
        self.assertIn("| main |", markdown)
        self.assertIn("54/200", result.stdout)
        self.assertIn("src/lib.rs:7", result.stdout, "the table names where the failures panicked")
        self.assertEqual(report["tests"][1]["verdict"], "no failures")
        self.assertNotIn("no revision failed", result.stdout, "a healthy test adds no advice")

        # Each worktree holds a full Cargo build (13-20 GiB), so the run deletes them.
        self.assert_worktrees_deleted()

        # KEEP=1 keeps them, and the next run reuses them (warm builds), even one left mid-merge.
        result, calls = self.triage("--pr", "7", "--filterset", "test(=list_race)", "--keep-worktrees")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        merged_call = self.stress_calls(calls)[1]
        merged_tree = next(Path(a.split("=", 1)[1]) for a in merged_call["argv"] if a.startswith("INTENTD_DIR="))
        self.assertTrue(merged_tree.is_dir())
        (merged_tree / "stray").write_text("left over")
        result, calls = self.triage("--pr", "7", "--filterset", "test(=list_race)", "--keep-worktrees")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual({Path(a.split("=", 1)[1]) for c in self.stress_calls(calls) for a in c["argv"]
                          if a.startswith("INTENTD_DIR=")}, trees)
        self.assertFalse((merged_tree / "stray").exists())
        self.assertIn("kept", result.stdout)
        result, _ = self.triage("--pr", "7", "--filterset", "test(=list_race)")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assert_worktrees_deleted()

    def assert_worktrees_deleted(self):
        root = triage.worktree_root(self.cache, self.src)
        self.assertEqual(sorted(p.name for p in root.iterdir()), ["lock"])
        listed = git(self.src, "worktree", "list", "--porcelain").splitlines()
        self.assertEqual([line for line in listed if line.startswith("worktree ")], [f"worktree {self.src}"],
                         "git must not keep records of the deleted worktrees")

    def test_caused_by_pr_skips_a_revision_with_the_same_tree(self):
        main = self.commit({"flaky": f"{TEST} 0\n"}, "base")
        pr = self.commit({"flaky": f"{TEST} 80\n"}, "break it", branch="feature", parent=main)
        self.push("main", "feature")
        result, calls = self.triage("--branch", "feature", "--filterset", "test(=list_race)")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.verdict_line(result), "[flake-triage] verdict: caused by this PR")
        heads = [call["head"] for call in self.stress_calls(calls)]
        self.assertEqual(len(heads), 2, "the PR alone has the merged tree, so it is not stressed twice")
        self.assertEqual(heads[0], main)
        self.assertIn("same tree as merged", result.stdout)
        report, _ = self.report(result)
        self.assertEqual(report["revisions"]["pr"]["commit"], pr)

    def test_merge_conflict_compares_the_pr_head(self):
        old = self.commit({"flaky": f"{TEST} 0\n", "a": "1"}, "base")
        self.commit({"flaky": f"{TEST} 90\n", "a": "pr"}, "pr", branch="feature", parent=old)
        self.commit({"a": "main"}, "main", parent=old)
        self.push("main", "feature:refs/pull/9/head")
        result, calls = self.triage("--pr", "9", "--filterset", "test(=list_race)")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.verdict_line(result), "[flake-triage] verdict: caused by this PR")
        self.assertIn("does not merge cleanly", result.stdout)
        self.assertEqual(len(self.stress_calls(calls)), 2)
        # The conflicted worktree is clean for the next run.
        result, _ = self.triage("--pr", "9", "--filterset", "test(=list_race)")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_older_base_and_a_test_new_in_the_pr(self):
        old = self.commit({"absent": ""}, "before the test existed")
        self.commit({"absent": None, "flaky": f"{TEST} 0\n"}, "test lands")
        pr = self.commit({"absent": None, "flaky": f"{TEST} 3\n"}, "pr", branch="feature", parent=old)
        self.push("main", f"{pr}:refs/pull/4/head")
        result, calls = self.triage("--pr", "4", "--base", old, "--filterset", "test(=list_race)")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.stress_calls(calls)[0]["head"], old, "BASE picks the main revision")
        self.assertEqual(self.verdict_line(result), "[flake-triage] verdict: caused by this PR")
        self.assertIn("not on main", result.stdout)

    def test_build_failure_is_inconclusive_and_named(self):
        main = self.commit({"flaky": f"{TEST} 5\n", "broken": ""}, "base")
        self.commit({"x": "1"}, "pr", branch="feature", parent=main)
        self.push("main", "feature")
        result, _ = self.triage("--branch", "feature", "--filterset", "test(=list_race)")
        self.assertEqual(result.returncode, 1, "a run that did not complete fails the command")
        self.assertEqual(self.verdict_line(result), "[flake-triage] verdict: inconclusive")
        self.assertIn("exit 101", result.stdout)
        self.assert_worktrees_deleted()

    def test_an_interrupted_or_killed_triage_stops_the_build_and_deletes_the_worktrees(self):
        main = self.commit({"flaky": f"{TEST} 0\n"}, "base")
        self.commit({"x": "1"}, "pr", branch="feature", parent=main)
        self.push("main", "feature")
        pids = self.tmp / "pids"
        # The build's children outlive their parent: TERM alone stops only the make leader.
        (self.bin / "make").write_text(f"""#!/bin/sh
(trap '' TERM; sleep 30) &
echo $! >> '{pids}'
kill -$STUB_SIGNAL $PPID
wait
""")
        for name, code in (("INT", 130), ("TERM", 143), ("HUP", 129)):
            with self.subTest(signal=name):
                pids.unlink(missing_ok=True)
                result, _ = self.triage("--branch", "feature", "--filterset", "test(=list_race)",
                                        env={"STUB_SIGNAL": name})
                self.assertEqual(result.returncode, code, result.stdout + result.stderr)
                self.assert_worktrees_deleted()
                for pid in pids.read_text().split():
                    self.assertFalse(running(int(pid)), "the stress run's process group is stopped")

    def test_idle_worktrees_of_other_checkouts_are_swept(self):
        main = self.commit({"flaky": f"{TEST} 0\n"}, "base")
        self.commit({"x": "1"}, "pr", branch="feature", parent=main)
        self.push("main", "feature")
        other = self.tmp / "other checkout"
        subprocess.run(["git", "clone", "-q", str(self.origin), str(other)], check=True, capture_output=True)
        week = 8 * 24 * 60 * 60

        def leftover(name, age, locked=False):
            # A set kept by KEEP=1, a killed run or an older flake-triage: worktrees with build outputs.
            root = self.cache / "flake-triage" / "worktrees" / name
            for role in ("main", "pr"):
                git(other, "worktree", "add", "-q", "--detach", str(root / role), "main")
                (root / role / "target").mkdir()
                (root / role / "target" / "lib.rlib").write_text("build output")
            (root / "lock").touch()
            stamp = time.time() - age
            os.utime(root / "lock", (stamp, stamp))
            return root

        stale, recent, busy = leftover("stale", week), leftover("recent", 60), leftover("busy", week)
        legacy = self.cache / "flake-triage" / "worktrees" / "legacy"
        (legacy / "main").mkdir(parents=True)
        os.utime(legacy, (time.time() - week,) * 2)
        with open(busy / "lock") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            result, _ = self.triage("--branch", "feature", "--filterset", "test(=list_race)")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(sorted(p.name for p in stale.iterdir()), ["lock"], "an idle set is deleted")
        self.assertEqual(sorted(p.name for p in legacy.iterdir()), ["lock"],
                         "a set without a lock file is judged by its own age")
        self.assertTrue((recent / "main" / "target" / "lib.rlib").exists(), "a set used this week is kept")
        self.assertTrue((busy / "main" / "target" / "lib.rlib").exists(), "a set another triage holds is kept")
        listed = git(other, "worktree", "list", "--porcelain")
        self.assertNotIn(str(stale), listed, "the owning checkout forgets the deleted worktrees")
        self.assertIn(str(recent / "main"), listed)
        self.assertIn("deleted idle worktrees", result.stdout)

    def test_run_url_supplies_the_filter_and_the_pr(self):
        main = self.commit({"flaky": "intent-sourcecontrol gitlab_auth::tests::observed_partial 0\n"
                                     "intentd-sitter::supervisor_e2e start_waits 12\n"}, "base")
        pr = self.commit({"flaky": "intent-sourcecontrol gitlab_auth::tests::observed_partial 60\n"
                                   "intentd-sitter::supervisor_e2e start_waits 12\n"}, "pr",
                         branch="feature", parent=main)
        self.push("main", f"{pr}:refs/pull/3560/head")
        log = self.tmp / "failed.log"
        log.write_text(FAILED_LOG)
        result, calls = self.triage(
            "--run", "https://github.com/intent-hq/intentd/actions/runs/45019263209/attempts/2/job/77",
            env={"STUB_HEAD_BRANCH": f"gh-readonly-queue/main/pr-3560-{main}", "STUB_FAILED_LOG": str(log)})
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        gh_calls = [call["gh"] for call in calls if "gh" in call]
        log_call = next(call for call in gh_calls if "--log-failed" in call)
        for flag, value in (("--repo", "intent-hq/intentd"), ("--job", "77")):
            self.assertEqual(log_call[log_call.index(flag) + 1], value)
        self.assertNotIn("--attempt", log_call, "a job id already names one attempt")
        meta_call = next(call for call in gh_calls if "--json" in call)
        self.assertEqual(meta_call[meta_call.index("--attempt") + 1], "2")
        expected = ("E=(binary_id(=intent-sourcecontrol) & test(=gitlab_auth::tests::observed_partial)) | "
                    "(binary_id(=intentd-sitter::supervisor_e2e) & test(=start_waits))")
        for call in self.stress_calls(calls):
            self.assertIn(expected, call["argv"])
        self.assertIn("PR #3560", result.stdout)
        report, _ = self.report(result)
        self.assertEqual({t["test"]: t["verdict"] for t in report["tests"]}, {
            "intent-sourcecontrol gitlab_auth::tests::observed_partial": "caused by this PR",
            "intentd-sitter::supervisor_e2e start_waits": "fails on main",
        })
        self.assertEqual(self.verdict_line(result), "[flake-triage] verdict: caused by this PR")
        self.assertIn("could not fetch the queue commit", result.stdout, "an unknown headSha falls back to a remerge")

    def test_run_url_of_a_cargo_test_failure_supplies_the_filter(self):
        name = f"intent-svc-transfer {CONTRACT}"
        main = self.commit({"flaky": f"{name} 12\n"}, "base")
        pr = self.commit({"feature": "x"}, "pr", branch="feature", parent=main)
        self.push("main", f"{pr}:refs/pull/4345/head")
        log = self.tmp / "failed.log"
        log.write_text(CARGO_FAILED_LOG)
        result, calls = self.triage(
            "--run", "https://github.com/intent-hq/intentd/actions/runs/48764664468",
            env={"STUB_HEAD_BRANCH": f"gh-readonly-queue/main/pr-4345-{main}", "STUB_FAILED_LOG": str(log)})
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn(f"[flake-triage] failing tests: {name}", result.stdout)
        stressed = self.stress_calls(calls)
        self.assertTrue(stressed)
        for call in stressed:
            self.assertIn(f"E=(binary_id(=intent-svc-transfer) & test(={CONTRACT}))", call["argv"])
        report, _ = self.report(result)
        self.assertEqual({t["test"]: t["verdict"] for t in report["tests"]}, {name: "fails on main"})

    def test_a_run_with_no_failed_test_asks_for_a_filter(self):
        main = self.commit({"flaky": f"{TEST} 0\n"}, "base")
        log = self.tmp / "failed.log"
        log.write_text(ci_line("error: could not compile `intentd`") + "\n")
        result, calls = self.triage(
            "--run", "https://github.com/intent-hq/intentd/actions/runs/48764664468",
            env={"STUB_HEAD_BRANCH": f"gh-readonly-queue/main/pr-4345-{main}", "STUB_FAILED_LOG": str(log)})
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertIn("found no failed nextest or cargo test test", result.stderr)
        self.assertEqual(self.stress_calls(calls), [])

    def test_run_url_stresses_the_tree_the_queue_tested(self):
        base = self.commit({"flaky": f"{TEST} 0\n"}, "main when the PR was queued")
        pr = self.commit({"feature": "x"}, "pr", branch="feature", parent=base)
        # The queue commit also carries a PR queued ahead, which made the test fail.
        queued = self.commit({"feature": "x", "flaky": f"{TEST} 50\n"}, "queue entry", branch="queue", parent=base)
        newer = self.commit({"flaky": f"{TEST} 0\n", "fixed": ""}, "newer main", parent=base)
        git(self.origin, "config", "uploadpack.allowAnySHA1InWant", "true")
        self.push("main", f"{pr}:refs/pull/12/head", f"{queued}:refs/heads/gh-readonly-queue/main/pr-12-{base}")
        git(self.src, "push", "-q", "origin", f":refs/heads/gh-readonly-queue/main/pr-12-{base}")
        log = self.tmp / "failed.log"
        log.write_text(ci_line(colored("  TRY 2 FAIL", "intentd::bin/intentd", "executor::scripts::tests", "list_race")))
        result, calls = self.triage(
            "--run", "https://github.com/intent-hq/intentd/actions/runs/1",
            env={"STUB_HEAD_BRANCH": f"gh-readonly-queue/main/pr-12-{base}", "STUB_HEAD_SHA": queued,
                 "STUB_FAILED_LOG": str(log)})
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual([call["head"] for call in self.stress_calls(calls)], [base, queued, pr],
                         "main = the queue base, merged = the queue commit, not today's main")
        self.assertNotEqual(base, newer)
        self.assertEqual(self.verdict_line(result), "[flake-triage] verdict: caused by this PR")

    def test_a_run_whose_load_died_is_invalid_even_with_failures(self):
        main = self.commit({"flaky": f"{TEST} 2\n", "loadfail": ""}, "base")
        self.commit({"flaky": f"{TEST} 40\n", "loadfail": None}, "pr", branch="feature", parent=main)
        self.push("main", "feature")
        result, _ = self.triage("--branch", "feature", "--filterset", "test(=list_race)", "--stress-arg", "LOAD=1")
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertEqual(self.verdict_line(result), "[flake-triage] verdict: inconclusive")
        self.assertIn("INVALID", result.stdout)

    def test_a_pr_alone_that_does_not_build_keeps_the_verdict(self):
        old = self.commit({"flaky": f"{TEST} 0\n", "broken": ""}, "main before a build fix")
        self.commit({"flaky": f"{TEST} 80\n"}, "pr", branch="feature", parent=old)
        self.commit({"broken": None}, "build fix", parent=old)
        self.push("main", "feature")
        result, _ = self.triage("--branch", "feature", "--filterset", "test(=list_race)")
        self.assertEqual(result.returncode, 0, "the PR-alone run only adds notes" + result.stdout + result.stderr)
        self.assertEqual(self.verdict_line(result), "[flake-triage] verdict: caused by this PR")
        self.assertIn("exit 101", result.stdout)

    def test_a_remote_tracking_base_is_fetched(self):
        old = self.commit({"flaky": f"{TEST} 0\n"}, "base")
        self.commit({"x": "1"}, "pr", branch="feature", parent=old)
        new = self.commit({"y": "1"}, "newer main", parent=old)
        self.push("main", "feature")
        git(self.src, "update-ref", "refs/remotes/origin/main", old)
        result, calls = self.triage("--branch", "feature", "--base", "origin/main", "--filterset", "test(=list_race)")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.stress_calls(calls)[0]["head"], new, "BASE=origin/main must not test a stale copy")

    def test_usage_errors_before_any_work(self):
        self.commit({"flaky": f"{TEST} 0\n"}, "base")
        cases = ((("--pr", "7"), "E='<nextest filterset>' or RUN="),
                 (("--filterset", "test(=x)"), "PR=<number> or BRANCH="),
                 (("--filterset", "test(=x)", "--pr", "7", "--branch", "b"), "not both"),
                 (("--filterset", "test(=x)", "--pr", "x7"), "PR must be a number"),
                 (("--filterset", "test(=x)", "--pr", "7", "--stress-arg", "COUNT=0"), "COUNT"),
                 (("--filterset", "test(=x)", "--pr", "7", "--stress-arg", "INTENTD_DIR=/x"), "INTENTD_DIR"),
                 (("--filterset", "test(=x)", "--pr", "7", "--stress-arg", "PG=yes"), "PG must be 0 or 1"),
                 (("--filterset", "test(=x)", "--pr", "7", "--stress-arg", "PG=1"), "postgres FEATURES"),
                 (("--run", "https://github.com/intent-hq/intentd/pull/3"), "run URL"))
        for args, message in cases:
            with self.subTest(args=args):
                result, calls = self.triage(*args)
                self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
                self.assertIn(message, result.stderr)
                self.assertEqual(self.stress_calls(calls), [])

    def test_postgres_tests_are_stressed_against_a_database(self):
        # Without a database every Postgres test skips and passes, so a
        # Postgres flake would read as "no failures" on all three revisions.
        main = self.commit({"flaky": f"{TEST} 0\n"}, "base")
        self.commit({"x": "1"}, "pr", branch="feature", parent=main)
        self.push("main", "feature")
        postgres = ("--stress-arg", "FEATURES=intentd-server/postgres")
        cases = (((), None, "PG=1", True),
                 (("--stress-arg", "PG=1"), None, "PG=1", False),
                 (("--stress-arg", "PG=0"), None, "PG=0", False),
                 ((), {"INTENT_STORE_TEST_PG_URL": "postgres://mine"}, None, False),
                 ((), {"INTENT_STORE_TEST_PG_URL": ""}, "PG=1", True))
        for extra, env, expected, announced in cases:
            with self.subTest(extra=extra, env=env):
                result, calls = self.triage("--branch", "feature", "--filterset", "test(=x)", *postgres, *extra,
                                            env=env)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                stress = self.stress_calls(calls)
                self.assertTrue(stress)
                for call in stress:
                    pg = [a for a in call["argv"] if a.startswith("PG=")]
                    self.assertEqual(pg, [expected] if expected else [], call["argv"])
                self.assertEqual("throwaway Postgres" in result.stdout, announced, result.stdout)
        result, calls = self.triage("--branch", "feature", "--filterset", "test(=x)")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        for call in self.stress_calls(calls):
            self.assertFalse([a for a in call["argv"] if a.startswith("PG=")], "no postgres FEATURES, no PG")

    def test_run_of_a_postgres_failure_gets_its_features_and_a_database(self):
        # Without the features the gated binaries build empty and every
        # revision reports the tests absent.
        main = self.commit({"flaky": "intent-store::postgres_backend parity::lists_match 4\n",
                            **POSTGRES_SOURCES}, "base")
        pr = self.commit({"x": "1"}, "pr", branch="feature", parent=main)
        self.push("main", f"{pr}:refs/pull/12/head")
        log = self.tmp / "failed.log"
        log.write_text(FAILED_POSTGRES_LOG)
        result, calls = self.triage("--run", "https://github.com/intent-hq/intentd/actions/runs/1/job/2",
                                    env={"STUB_HEAD_BRANCH": f"gh-readonly-queue/main/pr-12-{main}",
                                         "STUB_FAILED_LOG": str(log)})
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        stress = self.stress_calls(calls)
        self.assertTrue(stress)
        for call in stress:
            self.assertIn("FEATURES=intent-store/postgres intentd-server/postgres", call["argv"])
            self.assertIn("PG=1", call["argv"])
        self.assertIn("throwaway Postgres", result.stdout)
        # An explicit FEATURES wins over the inferred one.
        result, calls = self.triage("--run", "https://github.com/intent-hq/intentd/actions/runs/1/job/2",
                                    "--stress-arg", "FEATURES=intent-store/postgres",
                                    env={"STUB_HEAD_BRANCH": f"gh-readonly-queue/main/pr-12-{main}",
                                         "STUB_FAILED_LOG": str(log)})
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        for call in self.stress_calls(calls):
            self.assertEqual([a for a in call["argv"] if a.startswith("FEATURES=")], ["FEATURES=intent-store/postgres"])

    def test_run_and_filterset_infer_cargo_required_features_from_metadata(self):
        # Regression (intentd#4637): e2e_wss_gitlab_auth has required-features = ["repository-test-fixtures"]
        # in Cargo.toml, not #[cfg(feature = "postgres")]. Both RUN= and E= infer it without PG=1.
        gitlab_test = "intentd::e2e_wss_gitlab_auth gitlab_env_token_is_bound_to_the_configured_host_over_wss"
        main = self.commit({
            "flaky": f"{gitlab_test} 3\n",
            "Cargo.toml": "[workspace]\n",
            "crates/intentd/tests/e2e_wss_gitlab_auth.rs":
                "#[tokio::test]\nasync fn gitlab_env_token_is_bound_to_the_configured_host_over_wss() {}\n",
        }, "base")
        pr = self.commit({"x": "1"}, "pr", branch="feature", parent=main)
        self.push("main", f"{pr}:refs/pull/4637/head")
        cargo = self.bin / "cargo"
        cargo.write_text(textwrap.dedent("""\
            #!/usr/bin/env python3
            import json, os, sys
            if sys.argv[1] == "metadata":
                root = os.getcwd()
                print(json.dumps({
                    "workspace_members": ["intentd 0.0.0", "intentd-server 0.0.0"],
                    "packages": [
                        {
                            "id": "intentd 0.0.0",
                            "name": "intentd",
                            "features": {"default": [], "repository-test-fixtures": []},
                            "targets": [{
                                "name": "e2e_wss_gitlab_auth",
                                "kind": ["test"],
                                "src_path": os.path.join(root, "crates/intentd/tests/e2e_wss_gitlab_auth.rs"),
                                "required-features": ["repository-test-fixtures"],
                                "test": True,
                            }],
                        },
                        {
                            "id": "intentd-server 0.0.0",
                            "name": "intentd-server",
                            "features": {"default": [], "postgres": []},
                            "targets": [{
                                "name": "intentd-server",
                                "kind": ["bin"],
                                "src_path": os.path.join(root, "crates/intentd-server/src/main.rs"),
                                "required-features": ["postgres"],
                                "test": True,
                            }],
                        },
                    ],
                }))
                sys.exit(0)
            sys.exit(1)
        """))
        cargo.chmod(0o755)
        log = self.tmp / "gitlab_failed.log"
        log.write_text(ci_line(colored(
            "  TRY 2 FAIL", "intentd::e2e_wss_gitlab_auth", "",
            "gitlab_env_token_is_bound_to_the_configured_host_over_wss",
        ).replace(f"{ESC}[36m{ESC}[0m{ESC}[36m::{ESC}[0m", "")) + "\n")
        result, calls = self.triage(
            "--run", "https://github.com/intent-hq/intentd/actions/runs/99/job/1",
            env={"STUB_HEAD_BRANCH": f"gh-readonly-queue/main/pr-4637-{main}", "STUB_FAILED_LOG": str(log)},
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        for call in self.stress_calls(calls):
            self.assertIn("FEATURES=intentd/repository-test-fixtures", call["argv"])
            self.assertFalse([a for a in call["argv"] if a.startswith("PG=")], "non-postgres feature needs no PG=1")

        # Direct E= without RUN= also infers required-features, and postgres required-features still gets PG=1.
        result, calls = self.triage(
            "--pr", "4637", "--filterset", "test(gitlab_env_token_is_bound_to_the_configured_host_over_wss)",
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        for call in self.stress_calls(calls):
            self.assertIn("FEATURES=intentd/repository-test-fixtures", call["argv"])

        result, calls = self.triage(
            "--pr", "4637", "--filterset", "binary_id(=intentd-server::bin/intentd-server)",
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        for call in self.stress_calls(calls):
            self.assertIn("FEATURES=intentd-server/postgres", call["argv"])
            self.assertIn("PG=1", call["argv"])

    def test_missing_postgres_fails_before_any_stress_run(self):
        main = self.commit({"flaky": f"{TEST} 0\n"}, "base")
        self.commit({"x": "1"}, "pr", branch="feature", parent=main)
        self.push("main", "feature")
        empty = self.tmp / "no-pg"
        empty.mkdir()
        result, calls = self.triage("--branch", "feature", "--filterset", "test(=x)",
                                    "--stress-arg", "FEATURES=intent-store/postgres", env={"PG_BIN": str(empty)})
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertIn("PG=0", result.stderr)
        self.assertEqual(self.stress_calls(calls), [])

    def test_a_concurrent_triage_is_refused(self):
        main = self.commit({"flaky": f"{TEST} 0\n"}, "base")
        self.commit({"x": "1"}, "pr", branch="feature", parent=main)
        self.push("main", "feature")
        lock_path = triage.worktree_root(self.cache, self.src) / "lock"
        lock_path.parent.mkdir(parents=True)
        with open(lock_path, "w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            result, calls = self.triage("--branch", "feature", "--filterset", "test(=x)")
        self.assertEqual(result.returncode, 2)
        self.assertIn("another make flake-triage", result.stderr)
        self.assertEqual(self.stress_calls(calls), [])

    def test_overlapping_open_and_recently_merged_prs_are_listed_after_verdict(self):
        auto_test = "intent-services auto_commit::tests::a_lagged_bus_does_not_drop_an_auto_commit"
        nats_test = "intent-services events::bus::nats::tests::oversize_envelope"
        sources = {
            "crates/intent-services/src/lib.rs": "mod auto_commit;\nmod events;\n",
            "crates/intent-services/src/auto_commit.rs": "mod tests;\n",
            "crates/intent-services/src/auto_commit/tests.rs": "#[test]\nfn a_lagged_bus_does_not_drop_an_auto_commit() {}\n",
            "crates/intent-services/src/events/mod.rs": "mod bus;\n",
            "crates/intent-services/src/events/bus.rs": "mod nats;\n",
            "crates/intent-services/src/events/bus/nats/mod.rs": "mod tests;\n",
            "crates/intent-services/src/events/bus/nats/tests.rs": "#[test]\nfn oversize_envelope() {}\n",
        }
        main = self.commit({"flaky": f"{auto_test} 12\n{nats_test} 8\n", **sources}, "base")
        pr = self.commit({"feature": "x"}, "pr", branch="feature", parent=main)
        self.push("main", f"{pr}:refs/pull/4400/head")
        now = datetime.datetime.now(datetime.timezone.utc)
        recent = (now - datetime.timedelta(hours=6)).strftime("%Y-%m-%dT%H:%M:%SZ")
        stale = (now - datetime.timedelta(hours=72)).strftime("%Y-%m-%dT%H:%M:%SZ")
        open_prs = self.tmp / "open_prs.json"
        open_prs.write_text(json.dumps([
            {"number": 4360, "title": "test(auto-commit): wait for the job to finish",
             "url": "https://github.com/intent-hq/intentd/pull/4360", "state": "OPEN", "isDraft": False,
             "headRefName": "fix/auto-commit", "isCrossRepository": False, "mergedAt": None,
             "files": [{"path": "crates/intent-services/src/auto_commit/tests.rs"}]},
            {"number": 4400, "title": "own PR under triage",
             "url": "https://github.com/intent-hq/intentd/pull/4400", "state": "OPEN", "isDraft": False,
             "headRefName": "feature", "isCrossRepository": False, "mergedAt": None,
             "files": [{"path": "crates/intent-services/src/auto_commit/tests.rs"}]},
            {"number": 4401, "title": "unrelated open PR",
             "url": "https://github.com/intent-hq/intentd/pull/4401", "state": "OPEN", "isDraft": False,
             "headRefName": "feat/other", "isCrossRepository": False, "mergedAt": None,
             "files": [{"path": "crates/intent-core/src/lib.rs"}]},
        ]))
        merged_prs = self.tmp / "merged_prs.json"
        merged_prs.write_text(json.dumps([
            {"number": 4392, "title": "fix(events): wait for NATS server to confirm subscription",
             "url": "https://github.com/intent-hq/intentd/pull/4392", "state": "MERGED", "isDraft": False,
             "headRefName": "fix/nats", "isCrossRepository": False, "mergedAt": recent,
             "files": [{"path": "crates/intent-services/src/events/bus/nats/tests.rs"}]},
            {"number": 4100, "title": "old fix merged 3 days ago",
             "url": "https://github.com/intent-hq/intentd/pull/4100", "state": "MERGED", "isDraft": False,
             "headRefName": "fix/old", "isCrossRepository": False, "mergedAt": stale,
             "files": [{"path": "crates/intent-services/src/auto_commit/tests.rs"}]},
        ]))
        result, calls = self.triage(
            "--pr", "4400", "--filterset", "test(/lagged|oversize/)",
            env={"STUB_OPEN_PRS": str(open_prs), "STUB_MERGED_PRS": str(merged_prs)})
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.verdict_line(result), "[flake-triage] verdict: fails on main")
        after_verdict = result.stdout.split("[flake-triage] verdict: fails on main", 1)[1]
        self.assertIn("https://github.com/intent-hq/intentd/pull/4360", after_verdict)
        self.assertIn("https://github.com/intent-hq/intentd/pull/4392", after_verdict)
        self.assertIn("crates/intent-services/src/auto_commit/tests.rs", after_verdict)
        self.assertIn("crates/intent-services/src/events/bus/nats/tests.rs", after_verdict)
        self.assertNotIn("/pull/4400", after_verdict, "the PR under triage is not listed as an overlap")
        self.assertNotIn("/pull/4401", after_verdict, "unrelated PRs are not listed")
        self.assertNotIn("/pull/4100", after_verdict, "PRs merged more than 48h ago are not listed")
        gh_calls = [call["gh"] for call in calls if "gh" in call]
        self.assertEqual(len(gh_calls), 2)
        self.assertIn("--state", gh_calls[0])
        self.assertEqual(gh_calls[0][gh_calls[0].index("--state") + 1], "open")
        self.assertEqual(gh_calls[1][gh_calls[1].index("--state") + 1], "merged")
        self.assertTrue(any(arg.startswith("merged:>=") for arg in gh_calls[1]))
        report, markdown = self.report(result)
        self.assertEqual([pr["number"] for pr in report["overlapping_prs"]], [4360, 4392])
        self.assertIsNone(report["overlapping_prs_warning"])
        self.assertIn("https://github.com/intent-hq/intentd/pull/4360", markdown)
        self.assertIn("https://github.com/intent-hq/intentd/pull/4392", markdown)

    def test_github_error_prints_one_warning_and_keeps_verdict(self):
        auto_test = "intent-services auto_commit::tests::a_lagged_bus"
        sources = {
            "crates/intent-services/src/lib.rs": "mod auto_commit;\n",
            "crates/intent-services/src/auto_commit.rs": "mod tests;\n",
            "crates/intent-services/src/auto_commit/tests.rs": "#[test]\nfn a_lagged_bus() {}\n",
        }
        main = self.commit({"flaky": f"{auto_test} 12\n", **sources}, "base")
        pr = self.commit({"feature": "x"}, "pr", branch="feature", parent=main)
        self.push("main", f"{pr}:refs/pull/4400/head")
        result, calls = self.triage(
            "--pr", "4400", "--filterset", "test(=a_lagged_bus)",
            env={"STUB_PR_LIST_FAIL": "error connecting to api.github.com"})
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.verdict_line(result), "[flake-triage] verdict: fails on main")
        after_verdict = result.stdout.split("[flake-triage] verdict: fails on main", 1)[1]
        warnings = [line for line in after_verdict.splitlines() if "WARNING:" in line]
        self.assertEqual(len(warnings), 1, after_verdict)
        self.assertIn("api.github.com", warnings[0])
        gh_calls = [call["gh"] for call in calls if "gh" in call]
        self.assertEqual(len(gh_calls), 1, "stop after the first GitHub failure instead of warning twice")
        report, _ = self.report(result)
        self.assertIsNone(report["overlapping_prs"])
        self.assertIn("api.github.com", report["overlapping_prs_warning"])

    def test_merged_lookup_error_prints_one_warning_and_keeps_open_overlaps(self):
        auto_test = "intent-services auto_commit::tests::a_lagged_bus"
        sources = {
            "crates/intent-services/src/lib.rs": "mod auto_commit;\n",
            "crates/intent-services/src/auto_commit.rs": "mod tests;\n",
            "crates/intent-services/src/auto_commit/tests.rs": "#[test]\nfn a_lagged_bus() {}\n",
        }
        main = self.commit({"flaky": f"{auto_test} 12\n", **sources}, "base")
        pr = self.commit({"feature": "x"}, "pr", branch="feature", parent=main)
        self.push("main", f"{pr}:refs/pull/4400/head")
        open_prs = self.tmp / "open_prs.json"
        open_prs.write_text(json.dumps([
            {"number": 4360, "title": "test(auto-commit): wait for the job to finish",
             "url": "https://github.com/intent-hq/intentd/pull/4360", "state": "OPEN", "isDraft": False,
             "headRefName": "fix/auto-commit", "isCrossRepository": False, "mergedAt": None,
             "files": [{"path": "crates/intent-services/src/auto_commit/tests.rs"}]},
        ]))
        result, _ = self.triage(
            "--pr", "4400", "--filterset", "test(=a_lagged_bus)",
            env={"STUB_OPEN_PRS": str(open_prs), "STUB_MERGED_PR_LIST_FAIL": "rate limit exceeded"})
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.verdict_line(result), "[flake-triage] verdict: fails on main")
        after_verdict = result.stdout.split("[flake-triage] verdict: fails on main", 1)[1]
        warnings = [line for line in after_verdict.splitlines() if "WARNING:" in line]
        self.assertEqual(len(warnings), 1, after_verdict)
        self.assertIn("rate limit exceeded", warnings[0])
        self.assertIn("https://github.com/intent-hq/intentd/pull/4360", after_verdict)

    def test_overlapping_pr_found_for_module_present_only_on_pr_side(self):
        pr_test = "intent-services new_mod::tests::new_flake"
        main = self.commit({
            "absent": "",
            "crates/intent-services/src/lib.rs": "mod existing;\n",
        }, "main without new_mod")
        pr = self.commit({
            "absent": None,
            "flaky": f"{pr_test} 10\n",
            "crates/intent-services/src/lib.rs": "mod existing;\nmod new_mod;\n",
            "crates/intent-services/src/new_mod.rs": "#[cfg(test)]\nmod tests { #[test] fn new_flake() {} }\n",
        }, "pr adds new_mod", branch="feature", parent=main)
        self.push("main", f"{pr}:refs/pull/4420/head")
        open_prs = self.tmp / "open_prs.json"
        open_prs.write_text(json.dumps([
            {"number": 4421, "title": "fix(new_mod): stabilize new_flake",
             "url": "https://github.com/intent-hq/intentd/pull/4421", "state": "OPEN", "isDraft": False,
             "headRefName": "fix/new-mod", "isCrossRepository": False, "mergedAt": None,
             "files": [{"path": "crates/intent-services/src/new_mod.rs"}]},
        ]))
        result, _ = self.triage(
            "--pr", "4420", "--filterset", "test(=new_flake)",
            env={"STUB_OPEN_PRS": str(open_prs)})
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        after_verdict = result.stdout.split("[flake-triage] verdict: caused by this PR", 1)[1]
        self.assertIn("https://github.com/intent-hq/intentd/pull/4421", after_verdict)
        report, _ = self.report(result)
        self.assertEqual(report["test_files"], ["crates/intent-services/src/new_mod.rs"])
        self.assertEqual([item["number"] for item in report["overlapping_prs"]], [4421])


class MakeTargetTests(unittest.TestCase):
    """make flake-triage hands its variables to the script byte-for-byte, only from the make line."""

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name) / "reviewer's checkout"
        (self.root / "scripts").mkdir(parents=True)
        (self.root / "packages/intentd/.git").mkdir(parents=True)
        (self.root / "Makefile").write_text((HERE.parent / "Makefile").read_text())
        self.log = Path(temporary.name) / "argv.json"
        (self.root / "scripts/flake_triage.py").write_text(textwrap.dedent(f"""\
            import json, os, sys
            json.dump({{"argv": sys.argv[1:], "E": os.environ.get("E"), "PR": os.environ.get("PR")}},
                      open({str(self.log)!r}, "w"))
            """))

    def run_make(self, *arguments, env=None):
        result = subprocess.run(["make", "--no-print-directory", "flake-triage", *arguments],
                                cwd=self.root, env=fixture_env(**(env or {})), text=True, capture_output=True, timeout=60)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return json.loads(self.log.read_text())

    def value(self, argv, flag):
        return argv[argv.index(flag) + 1]

    def test_variables_reach_the_script(self):
        expression = "test(/it's a $/) | test(=a  b)"
        call = self.run_make(f"E={expression}", "PR=3560", "BASE=abc123", "COUNT=200", "LOAD=1", "STALL=1",
                             "FEATURES=intent-store/postgres,x", "GATE_CACHE_DIR=/tmp/c d", "PG=1", "KEEP=1")
        argv = call["argv"]
        self.assertEqual(self.value(argv, "--filterset"), expression)
        self.assertEqual(self.value(argv, "--pr"), "3560")
        self.assertEqual(self.value(argv, "--base"), "abc123")
        self.assertEqual(self.value(argv, "--cache-dir"), "/tmp/c d")
        self.assertEqual(self.value(argv, "--repo-root"), str(self.root))
        self.assertEqual(self.value(argv, "--intentd-dir"), "packages/intentd")
        stress = [argv[i + 1] for i, a in enumerate(argv) if a == "--stress-arg"]
        self.assertEqual(stress, ["COUNT=200", "LOAD=1", "STALL=1", "PG=1", "FEATURES=intent-store/postgres x"])
        self.assertIn("--keep-worktrees", argv)
        self.assertIsNone(call["E"])
        self.assertIsNone(call["PR"])

    def test_run_url_and_branch(self):
        url = "https://github.com/intent-hq/intentd/actions/runs/1/job/2"
        argv = self.run_make(f"RUN={url}", "BRANCH=feat/x'y")["argv"]
        self.assertEqual(self.value(argv, "--run"), url)
        self.assertEqual(self.value(argv, "--branch"), "feat/x'y")
        self.assertEqual(self.value(argv, "--filterset"), "")
        self.assertNotIn("--stress-arg", argv, "defaults are left to make test-stress")
        self.assertNotIn("--keep-worktrees", argv, "the worktrees are deleted unless KEEP=1")

    def test_any_keep_value_but_0_keeps_the_worktrees(self):
        for value, kept in (("yes", True), ("true", True), ("0", False), ("", False)):
            with self.subTest(KEEP=value):
                argv = self.run_make("E=test(=x)", "PR=1", f"KEEP={value}")["argv"]
                self.assertEqual("--keep-worktrees" in argv, kept)

    def test_exported_values_are_ignored(self):
        argv = self.run_make(env={"E": "test(/x/)", "PR": "1", "BRANCH": "main", "RUN": "1", "BASE": "x",
                                  "COUNT": "5", "KEEP": "1"})["argv"]
        for flag in ("--filterset", "--pr", "--branch", "--run", "--base"):
            self.assertEqual(self.value(argv, flag), "", flag)
        self.assertNotIn("--stress-arg", argv)
        self.assertNotIn("--keep-worktrees", argv)


if __name__ == "__main__":
    unittest.main()
