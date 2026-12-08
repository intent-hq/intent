"""Unit tests for scripts/run_parallel_suites.py."""
import io
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import run_parallel_suites as rps  # noqa: E402


class RunParallelSuitesTests(unittest.TestCase):
    def test_parse_commands_ignores_blanks_and_comments(self):
        text = "\n  # comment\n  echo one  \n\n# another\necho two\n"
        self.assertEqual(rps.parse_commands(text), ["echo one", "echo two"])

    def test_empty_input_fails_closed(self):
        out, err = io.StringIO(), io.StringIO()
        code = rps.run_commands([], out=out, err=err)
        self.assertEqual(code, 2)
        self.assertIn("no commands provided", err.getvalue())

    def test_passing_commands_run_and_report_summary(self):
        out, err = io.StringIO(), io.StringIO()
        code = rps.run_commands(["echo alpha", "FOO=bar bash -c 'echo $FOO'"], jobs=2, out=out, err=err)
        self.assertEqual(code, 0, err.getvalue())
        stdout = out.getvalue()
        self.assertIn("alpha", stdout)
        self.assertIn("bar", stdout)
        self.assertIn("all 2 suite(s) passed", stdout)

    def test_failing_command_runs_all_and_returns_nonzero(self):
        with tempfile.TemporaryDirectory() as tmp:
            marker = Path(tmp) / "ran"
            out, err = io.StringIO(), io.StringIO()
            code = rps.run_commands(
                [
                    "echo boom >&2; exit 7",
                    f"echo ok > {marker}",
                ],
                jobs=2,
                out=out,
                err=err,
            )
            self.assertEqual(code, 1)
            self.assertTrue(marker.exists())
            self.assertIn("boom", out.getvalue())
            self.assertIn("1/2 suite(s) FAILED", err.getvalue())
            self.assertIn("exit=7", err.getvalue())

    def test_cli_stdin_heredoc_and_env_expansion(self):
        env = {**os.environ, "TEST_GREETING": "hello-parallel"}
        result = subprocess.run(
            [sys.executable, "-S", "-B", str(ROOT / "scripts/run_parallel_suites.py"), "--jobs", "2"],
            input='echo "$TEST_GREETING"\n# skip me\necho second\n',
            env=env,
            capture_output=True,
            text=True,
            timeout=15,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("hello-parallel", result.stdout)
        self.assertIn("second", result.stdout)


if __name__ == "__main__":
    unittest.main()
