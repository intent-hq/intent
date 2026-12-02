"""Exercise scripts/update_method_goldens.py against a stub make.

Contracts: one INTENTD_UPDATE_GOLDENS=1 run of every method snapshot test; a
failed run retries only the hello test with UPDATE_HELLO_CAPABILITIES=1; a
second failure is the exit code; the report names exactly the snapshot files
whose bytes changed.
"""
import contextlib
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import update_method_goldens as umg  # noqa: E402

# Each call logs argv and the update variables, then applies the next step of
# STUB_PLAN: append to the listed files and exit with the given code.
STUB_MAKE = """#!/usr/bin/env python3
import json, os, sys
log = os.environ["STUB_LOG"]
calls = open(log).read().count("\\n") if os.path.exists(log) else 0
with open(log, "a") as out:
    out.write(json.dumps({"argv": sys.argv[1:],
                          "goldens": os.environ.get("INTENTD_UPDATE_GOLDENS"),
                          "hello": os.environ.get("UPDATE_HELLO_CAPABILITIES")}) + "\\n")
step = json.loads(os.environ["STUB_PLAN"])[calls]
root = sys.argv[sys.argv.index("-C") + 1]
for rel in step.get("touch", []):
    with open(os.path.join(root, rel), "a") as f:
        f.write("changed\\n")
sys.exit(step.get("exit", 0))
"""


class UpdateMethodGoldensTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name) / "checkout"
        for rel in umg.SNAPSHOTS:
            (self.root / rel).parent.mkdir(parents=True, exist_ok=True)
            (self.root / rel).write_text("original\n")
        make = Path(temporary.name) / "make"
        make.write_text(STUB_MAKE)
        make.chmod(0o755)
        self.log = Path(temporary.name) / "make.jsonl"
        self.make = str(make)

    def run_script(self, plan):
        env = {"MAKE": self.make, "STUB_LOG": str(self.log), "STUB_PLAN": json.dumps(plan)}
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.dict(os.environ, env), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = umg.main(self.root)
        calls = [json.loads(line) for line in self.log.read_text().splitlines()]
        return code, out.getvalue(), calls

    def selection(self, call):
        [e] = [a for a in call["argv"] if a.startswith("E=")]
        return e[2:]

    def test_one_update_run_reports_the_changed_goldens(self):
        catalog, rpc = umg.SNAPSHOTS[0], umg.SNAPSHOTS[1]
        code, out, calls = self.run_script([{"touch": [catalog, rpc]}])
        self.assertEqual(code, 0)
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0]["goldens"], "1")
        self.assertIsNone(calls[0]["hello"])
        self.assertIn("test-select", calls[0]["argv"])
        self.assertIn("RESUME=0", calls[0]["argv"])
        self.assertIn("NO_FAIL_FAST=1", calls[0]["argv"])
        for test in umg.GOLDEN_TESTS:
            self.assertIn(f"test(={test})", self.selection(calls[0]))
        listed = [line.strip() for line in out.splitlines() if line.startswith("  ")]
        self.assertEqual(listed, [catalog, rpc])
        self.assertNotIn("hello-capabilities-contract.mjs export", out)

    def test_hello_drift_rewrites_the_canonical_fixture(self):
        code, out, calls = self.run_script([{"exit": 1}, {"touch": [umg.HELLO_CANONICAL]}])
        self.assertEqual(code, 0)
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[1]["hello"], "1")
        self.assertIsNone(calls[1]["goldens"])
        self.assertEqual(self.selection(calls[1]), umg.filterset((umg.HELLO_TEST,)))
        self.assertIn(f"  {umg.HELLO_CANONICAL}", out)
        self.assertIn("hello-capabilities-contract.mjs export", out)

    def test_a_failing_retry_is_the_exit_code(self):
        code, out, calls = self.run_script([{"exit": 1}, {"exit": 101}])
        self.assertEqual(code, 101)
        self.assertEqual(len(calls), 2)
        self.assertNotIn("changed snapshots", out)

    def test_nothing_changed(self):
        code, out, _ = self.run_script([{}])
        self.assertEqual(code, 0)
        self.assertIn("no snapshot changed", out)


if __name__ == "__main__":
    unittest.main()
