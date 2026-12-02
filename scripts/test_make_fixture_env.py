"""The shared make fixture environment: all three forms, the settings scan, and adoption.

`python3 scripts/make_fixture_env.py --junk-run` (ci.yml shell-tests) is the
end-to-end proof that every user ignores the caller's Makefile settings.
"""
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import make_fixture_env as mfe  # noqa: E402

SHELL_HELPER = ROOT / "scripts/make-fixture-env.sh"
NODE_HELPER = ROOT / "scripts/test-env.mjs"
PRINT_ENV = [sys.executable, "-S", "-c", "import json, os, sys; print(json.dumps([dict(os.environ), sys.argv[1:]]))"]
CALLER = {
    "PATH": os.environ["PATH"], "HOME": "/home/dev", "TMPDIR": "/tmp/dev", "LANG": "C.UTF-8",
    "LANGUAGE": "en", "LC_CTYPE": "C.UTF-8", "LC_ALL": "C",
    "GIT_AUTHOR_NAME": "a", "GIT_AUTHOR_EMAIL": "a@x", "GIT_COMMITTER_NAME": "c", "GIT_COMMITTER_EMAIL": "c@x",
    "LD_LIBRARY_PATH": "/opt/lib", "DYLD_LIBRARY_PATH": "/opt/dylib",
    # Earlier leaks: intent#10413 (INTENTD_DIR), #10354 (PG), #8303 (GITHUB_ACTIONS).
    "INTENTD_DIR": "/nonexistent/intentd", "PG": "1", "HERMETIC": "junk", "COMPACT": "junk", "BUILD_JOBS": "x",
    "E": "junk", "MAKEFLAGS": "-j99", "MAKELEVEL": "4", "CI": "true", "GITHUB_ACTIONS": "true",
    "RUNNER_TEMP": "/t", "CARGO_HOME": "/c", "RUSTFLAGS": "-x", "NODE_OPTIONS": "-r x", "PYTHONPATH": "/p",
    "GIT_DIR": "/nonexistent", "SUITE_KNOB": "on",
}
KEPT = {k: v for k, v in CALLER.items() if k in mfe.ALLOWED or k.startswith("LC_")}


def without_platform_names(env):
    # Bash exports PWD, SHLVL and _ itself; macOS adds __CF_USER_TEXT_ENCODING.
    return {k: v for k, v in env.items() if k not in {"PWD", "OLDPWD", "SHLVL", "_"} and not k.startswith("__CF")}


class FixtureEnvTests(unittest.TestCase):
    def test_keeps_only_the_allow_list(self):
        self.assertEqual(mfe.fixture_env(base=CALLER), KEPT)

    def test_forwards_named_settings_only_when_set(self):
        self.assertEqual(mfe.fixture_env("SUITE_KNOB", "UNSET_KNOB", base=CALLER), {**KEPT, "SUITE_KNOB": "on"})

    def test_overrides_win_and_can_set_any_name(self):
        env = mfe.fixture_env(base=CALLER, HOME="/fixture", INTENTD_DIR="packages/intentd")
        self.assertEqual(env, {**KEPT, "HOME": "/fixture", "INTENTD_DIR": "packages/intentd"})
        self.assertEqual(CALLER["HOME"], "/home/dev")

    def test_defaults_to_the_process_environment(self):
        self.assertEqual(mfe.fixture_env(), mfe.fixture_env(base=dict(os.environ)))


class ShellHelperTests(unittest.TestCase):
    def bash(self, body, *args, env=CALLER):
        result = subprocess.run(["bash", "-c", f'. "$0"; {body}', str(SHELL_HELPER), *args],
                                env=env, capture_output=True, text=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stderr)
        env, argv = json.loads(result.stdout)
        return without_platform_names(env), argv

    def test_runs_one_command_with_the_python_allow_list(self):
        env, argv = self.bash('make_fixture_env --forward SUITE_KNOB --forward UNSET_KNOB -- X="a b" "$@"',
                              *PRINT_ENV, "two words", "")
        self.assertEqual(env, mfe.fixture_env("SUITE_KNOB", base=CALLER, X="a b"))
        self.assertEqual(argv, ["two words", ""])

    def test_without_options_or_set_names(self):
        # LANG keeps Python from coercing a C locale into LC_CTYPE (PEP 538).
        caller = {"PATH": CALLER["PATH"], "LANG": "C.UTF-8", "E": "junk"}
        env, _ = self.bash('make_fixture_env "$@"', *PRINT_ENV, env=caller)
        self.assertEqual(env, {"PATH": CALLER["PATH"], "LANG": "C.UTF-8"})

    def test_reexec_reruns_the_suite_once_in_the_clean_environment(self):
        with tempfile.TemporaryDirectory() as temp:
            suite = Path(temp) / "suite's test.sh"
            starts = Path(temp) / "starts"
            suite.write_text(f"""set -euo pipefail
echo start >>{json.dumps(str(starts))}
. {json.dumps(str(SHELL_HELPER))}
make_fixture_env_reexec --forward SUITE_KNOB -- "${{BASH_SOURCE[0]}}" "$@"
exec {' '.join(json.dumps(part) for part in PRINT_ENV)} "$@"
""")
            result = subprocess.run(["bash", str(suite), "two words", ""], env=CALLER,
                                    capture_output=True, text=True, timeout=20)
            self.assertEqual(result.returncode, 0, result.stderr)
            env, argv = json.loads(result.stdout)
            self.assertEqual(without_platform_names(env),
                             mfe.fixture_env("SUITE_KNOB", base=CALLER, MAKE_FIXTURE_ENV_CLEAN="1"))
            self.assertEqual(argv, ["two words", ""])
            self.assertEqual(starts.read_text(), "start\nstart\n")


NODE_PROBE = """
const { MAKE_FIXTURE_ENV_ALLOWED, MAKE_FIXTURE_ENV_ALLOWED_PREFIXES, makeFixtureEnv } = await import(process.argv[1]);
const [base, overrides, forward] = JSON.parse(process.argv[2]);
console.log(JSON.stringify([MAKE_FIXTURE_ENV_ALLOWED, MAKE_FIXTURE_ENV_ALLOWED_PREFIXES,
  makeFixtureEnv(overrides, { forward, base }), makeFixtureEnv()]));
"""
DD_OPT_OUTS = {"DD_TRACE_ENABLED": "false", "DD_TRACE_STARTUP_LOGS": "false"}
# node itself would load CALLER's NODE_OPTIONS preload; fixture_env drops it either way.
NODE_CALLER = {k: v for k, v in CALLER.items() if k != "NODE_OPTIONS"}


@unittest.skipUnless(shutil.which("node"), "node is not installed")
class NodeHelperTests(unittest.TestCase):
    def probe(self, base, overrides, forward):
        result = subprocess.run(["node", "--input-type=module", "-e", NODE_PROBE, NODE_HELPER.as_uri(),
                                 json.dumps([base, overrides, forward])],
                                env=NODE_CALLER, capture_output=True, text=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def test_lists_match_the_python_allow_list(self):
        names, prefixes, _, _ = self.probe({}, {}, [])
        self.assertEqual(sorted(names), sorted(mfe.ALLOWED))
        self.assertEqual(tuple(prefixes), mfe.ALLOWED_PREFIXES)

    def test_forwards_and_overrides_like_fixture_env(self):
        _, _, env, _ = self.probe(CALLER, {"HOME": "/fixture", "INTENTD_DIR": "packages/intentd"},
                                  ["SUITE_KNOB", "UNSET_KNOB"])
        self.assertEqual(env, {**mfe.fixture_env("SUITE_KNOB", base=CALLER, HOME="/fixture",
                                                 INTENTD_DIR="packages/intentd"), **DD_OPT_OUTS})

    def test_defaults_to_the_process_environment(self):
        _, _, _, env = self.probe({}, {}, [])
        self.assertEqual(env, {**mfe.fixture_env(base=CALLER), **DD_OPT_OUTS})


class MakefileSettingsTests(unittest.TestCase):
    def test_reads_every_form_make_takes_from_the_environment(self):
        text = """
DEFAULTED ?= 1
export EXPORTED_DEFAULT ?= 2
test: export TARGET_DEFAULT ?= 3
unexport ONE TWO
ifdef PROBED_DEF
ifeq ($(origin ORIGIN_PROBED),environment)
USED := $(BARE) ${BRACED}
ASSIGNED = fixed
recipe:
\t@echo "$$SHELL_READ $${SHELL_BRACED} $(MAKE) $(CURDIR) $(lowercase)"
"""
        self.assertEqual(mfe.makefile_settings(text), sorted([
            "DEFAULTED", "EXPORTED_DEFAULT", "TARGET_DEFAULT", "ONE", "TWO", "PROBED_DEF",
            "ORIGIN_PROBED", "BARE", "BRACED", "SHELL_READ", "SHELL_BRACED"]))

    def test_the_monorepo_makefile_includes_the_leaked_settings(self):
        names = set(mfe.makefile_settings((ROOT / "Makefile").read_text()))
        for name in ("INTENTD_DIR", "PG", "HERMETIC", "COMPACT", "BUILD_JOBS", "E", "CI", "GITHUB_ACTIONS"):
            self.assertIn(name, names)
        self.assertFalse(names & {"MAKEFLAGS", "MAKELEVEL", "SHELL", "NODE_OPTIONS"})


# A suite runs make on the monorepo Makefile when a Python test starts a `make`
# argv, a shell suite copies, changes into or `make -C`s the repo root, or a
# Node suite spawns `make`.
PYTHON_MAKE = re.compile(r"""\[\s*['"](?:/usr/bin/)?make['"]""")
SHELL_MAKE = re.compile(r'\$\{?(?:repo_root|ROOT)\}?/Makefile\b|-C "\$\{?(?:repo_root|ROOT)\}?"'
                        r'|cd "\$\{?(?:repo_root|ROOT)\}?" && "?\$?\{?make')
NODE_MAKE = re.compile(r"""\(\s*['"`](?:/usr/bin/)?make(?:['"`]|\s)""")


class AdoptionTests(unittest.TestCase):
    def test_every_makefile_fixture_suite_uses_the_helper(self):
        scripts = ROOT / "scripts"
        runs_make = [path for path in sorted(scripts.glob("test_*.py")) if PYTHON_MAKE.search(path.read_text())]
        runs_make += [path for path in sorted(scripts.glob("*.test.sh")) if SHELL_MAKE.search(path.read_text())]
        runs_make += [path for path in sorted(scripts.glob("*.test.mjs")) if NODE_MAKE.search(path.read_text())]
        self.assertGreater(len(runs_make), 10)
        users = {path for _, path in mfe.users()}
        self.assertEqual([path.name for path in runs_make if path not in users], [],
                         "build the make environment with scripts/make_fixture_env.py, make-fixture-env.sh or makeFixtureEnv in test-env.mjs")

    def test_users_finds_every_form(self):
        kinds = {kind for kind, _ in mfe.users()}
        self.assertEqual(kinds, {"python", "shell", "node"})


if __name__ == "__main__":
    unittest.main()
