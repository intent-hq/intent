"""Exercise scripts/update_surface_goldens.py against a stub make.

Contracts: one INTENTD_UPDATE_GOLDENS=1 run of the combined surface filterset
against a throwaway GATE_CACHE_DIR (never poisoning the shared resume cache);
a plain-mode verification run always follows (never inheriting
INTENTD_UPDATE_GOLDENS from the caller and using the caller's real
GATE_CACHE_DIR) so layout and normal-mode checks run even when nothing changed;
the report lists each changed file with its golden/ceiling/budget deltas; any
failure stops with its exit code; and the Makefile recipe preserves default
INTENTD_DIR origin so intentd-tree-preflight still runs.
"""
import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import update_surface_goldens as usg  # noqa: E402

SAMPLE_SESSION_GOLDENS = """\
const FROZEN_SURFACES: &[(&str, usize, &str, usize, &str)] = &[
    ("auggie", 474_172, "aaa", 128_784, "bbb"),
];

const V3_10_WORKSPACE_API: &[(&str, usize, &str, usize, &str)] = &[
    ("auggie", 55_434, "ccc", 12, "ddd"),
];
"""

SAMPLE_CONTEXT_BUDGET = """\
const REALISTIC_INJECTED_RULES_CEILING: &[(&str, usize, usize)] =
    &[("droid", 59_183, 57_272), ("grok", 59_183, 57_272)];

const CLEAN_CEILING: &[(&str, usize, usize)] = &[
    ("auggie", 28_409, 26_491),
    ("claude-code", 28_688, 26_770),
];
"""

SAMPLE_TOOLS = """\
const CONDENSED_DESCRIPTION_BUDGET: usize = 25_200;
const DESKTOP_SIGNATURES_ALLOWANCE: usize = 1_500;
"""

STUB_MAKE = """#!/usr/bin/env python3
import json, os, sys
log = os.environ["STUB_LOG"]
calls = open(log).read().count("\\n") if os.path.exists(log) else 0
with open(log, "a") as out:
    out.write(json.dumps({"argv": sys.argv[1:],
                          "goldens": os.environ.get("INTENTD_UPDATE_GOLDENS")}) + "\\n")
step = json.loads(os.environ["STUB_PLAN"])[calls]
root = sys.argv[sys.argv.index("-C") + 1]
for rel, repls in step.get("replace", {}).items():
    path = os.path.join(root, rel)
    text = open(path).read()
    for old, new in repls:
        text = text.replace(old, new, 1)
    with open(path, "w") as f:
        f.write(text)
sys.exit(step.get("exit", 0))
"""


class UpdateSurfaceGoldensTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name) / "checkout"
        self.seed_intentd(self.root / usg.DEFAULT_INTENTD)
        make = Path(temporary.name) / "make"
        make.write_text(STUB_MAKE)
        make.chmod(0o755)
        self.log = Path(temporary.name) / "make.jsonl"
        self.make = str(make)

    def seed_intentd(self, intentd_root):
        files = {
            usg.SESSION_GOLDENS_REL: SAMPLE_SESSION_GOLDENS,
            usg.CONTEXT_BUDGET_REL: SAMPLE_CONTEXT_BUDGET,
            usg.TOOLS_REL: SAMPLE_TOOLS,
        }
        for rel, body in files.items():
            path = intentd_root / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(body)

    def run_script(self, plan, extra_env=None, intentd_dir=None):
        env = {"MAKE": self.make, "STUB_LOG": str(self.log), "STUB_PLAN": json.dumps(plan)}
        if extra_env:
            env.update(extra_env)
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.dict(os.environ, env), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = usg.main(self.root, intentd_dir=intentd_dir)
        calls = [json.loads(line) for line in self.log.read_text().splitlines()]
        return code, out.getvalue(), err.getvalue(), calls

    def selection(self, call):
        [e] = [a for a in call["argv"] if a.startswith("E=")]
        return e[2:]

    def cache_arg(self, call):
        matches = [a[len("GATE_CACHE_DIR="):] for a in call["argv"] if a.startswith("GATE_CACHE_DIR=")]
        return matches[0] if matches else None

    def test_refreshes_verifies_and_reports_deltas_for_all_three_files(self):
        prefix = usg.DEFAULT_INTENTD
        plan = [
            {
                "replace": {
                    f"{prefix}/{usg.SESSION_GOLDENS_REL}": [
                        ("474_172", "474_250"),
                        ("55_434", "55_441"),
                    ],
                    f"{prefix}/{usg.CONTEXT_BUDGET_REL}": [
                        ("28_409", "28_416"),
                        ("28_688", "28_695"),
                        ("59_183", "59_190"),
                    ],
                    f"{prefix}/{usg.TOOLS_REL}": [
                        ("25_200", "25_300"),
                    ],
                }
            },
            {},
        ]
        code, out, _, calls = self.run_script(plan, extra_env={"GATE_CACHE_DIR": "/real/shared/cache"})
        self.assertEqual(code, 0)
        self.assertEqual(len(calls), 2)
        self.assertEqual([c["goldens"] for c in calls], ["1", None])
        # Pass 1 uses a throwaway GATE_CACHE_DIR so update-mode passes never poison the shared cache.
        self.assertIsNotNone(self.cache_arg(calls[0]))
        self.assertNotEqual(self.cache_arg(calls[0]), "/real/shared/cache")
        self.assertIsNone(self.cache_arg(calls[1]))
        for arg in ("test-select", "RESUME=0", "NO_FAIL_FAST=1", "LINTS=0"):
            self.assertIn(arg, calls[0]["argv"])
            self.assertIn(arg, calls[1]["argv"])
        self.assertEqual(self.selection(calls[0]), usg.SURFACE_FILTERSET)
        self.assertEqual(self.selection(calls[1]), usg.SURFACE_FILTERSET)
        self.assertIn("FROZEN_SURFACES; V3_10_WORKSPACE_API", out)
        self.assertIn("CLEAN_CEILING: top +7, sub +0 (2 providers)", out)
        self.assertIn("REALISTIC_INJECTED_RULES_CEILING: top +7, sub +0 (1 provider)", out)
        self.assertIn("CONDENSED_DESCRIPTION_BUDGET: 25_200 -> 25_300 (+100 bytes)", out)
        self.assertIn("make new-harness-version", out)

    def test_nothing_changed_still_runs_normal_mode_verification(self):
        code, out, _, calls = self.run_script([{}, {}])
        self.assertEqual(code, 0)
        self.assertEqual(len(calls), 2)
        self.assertEqual([c["goldens"] for c in calls], ["1", None])
        self.assertIsNotNone(self.cache_arg(calls[0]))
        self.assertIsNone(self.cache_arg(calls[1]))
        self.assertIn("no surface golden, ceiling, or budget changed", out)

    def test_makefile_recipe_only_forwards_intentd_dir_when_overridden(self):
        repo_root = Path(__file__).resolve().parents[1]
        drop = {"INTENTD_DIR", "MAKEFLAGS", "MFLAGS", "GNUMAKEFLAGS", "MAKELEVEL"}
        clean_env = {k: v for k, v in os.environ.items() if k not in drop}
        default_run = subprocess.run(
            ["make", "--no-print-directory", "-n", "-o", "ensure-intentd-submodule", "update-surface-goldens"],
            cwd=repo_root,
            env=clean_env,
            text=True,
            capture_output=True,
            check=True,
        )
        self.assertEqual(default_run.stdout.strip(), "python3 scripts/update_surface_goldens.py")
        override_run = subprocess.run(
            ["make", "--no-print-directory", "-n", "-o", "ensure-intentd-submodule", "update-surface-goldens", "INTENTD_DIR=/alt/intentd"],
            cwd=repo_root,
            env=clean_env,
            text=True,
            capture_output=True,
            check=True,
        )
        self.assertEqual(
            override_run.stdout.strip(),
            'INTENTD_DIR="/alt/intentd" python3 scripts/update_surface_goldens.py',
        )

    def test_caller_update_env_never_reaches_verification_run(self):
        prefix = usg.DEFAULT_INTENTD
        plan = [
            {"replace": {f"{prefix}/{usg.TOOLS_REL}": [("25_200", "25_300")]}},
            {},
        ]
        code, _, _, calls = self.run_script(plan, extra_env={"INTENTD_UPDATE_GOLDENS": "1"})
        self.assertEqual(code, 0)
        self.assertEqual([c["goldens"] for c in calls], ["1", None])

    def test_failing_refresh_stops_before_verification(self):
        code, out, err, calls = self.run_script([{"exit": 100}])
        self.assertEqual(code, 100)
        self.assertEqual(len(calls), 1)
        self.assertNotIn("refreshed and verified", out)
        self.assertIn("failed: fix the error above", err)

    def test_failing_verification_returns_exit_code(self):
        prefix = usg.DEFAULT_INTENTD
        plan = [
            {"replace": {f"{prefix}/{usg.TOOLS_REL}": [("25_200", "25_300")]}},
            {"exit": 101},
        ]
        code, out, err, calls = self.run_script(plan)
        self.assertEqual(code, 101)
        self.assertEqual(len(calls), 2)
        self.assertNotIn("refreshed and verified", out)
        self.assertIn("verification failed after refresh", err)

    def test_custom_intentd_dir_is_respected(self):
        alt = "alt/intentd"
        self.seed_intentd(self.root / alt)
        plan = [
            {"replace": {f"{alt}/{usg.TOOLS_REL}": [("25_200", "25_400")]}},
            {},
        ]
        code, out, _, _ = self.run_script(plan, intentd_dir=alt)
        self.assertEqual(code, 0)
        self.assertIn(f"  {alt}/{usg.TOOLS_REL} (CONDENSED_DESCRIPTION_BUDGET: 25_200 -> 25_400 (+200 bytes))", out)


if __name__ == "__main__":
    unittest.main()
