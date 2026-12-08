"""The one environment for tests that run make on a copy of the monorepo Makefile.

make reads every environment variable as a make variable, so a fixture that
passes the caller's environment through, minus a hand-kept list, breaks for the
developer who exported a setting the list missed (intent#10413: INTENTD_DIR
failed 10 tests in each of two suites; #8303, #10354). fixture_env starts from
a short allow-list instead, and a suite names any other setting it forwards on
purpose. scripts/make-fixture-env.sh is the shell form and makeFixtureEnv in
scripts/test-env.mjs the Node form, with the same list.

`python3 scripts/make_fixture_env.py --junk-run` runs every suite that uses
any form with a junk value for each setting the Makefile reads from the
environment; scripts/test_make_fixture_env.py checks that every Python, shell
and Node suite which runs make on the Makefile uses one.
"""
from concurrent.futures import ThreadPoolExecutor, as_completed
import os
from pathlib import Path
import re
import subprocess
import sys
import threading

ROOT = Path(__file__).resolve().parents[1]

# PATH, HOME, TMPDIR, locale, git identity, and the loader paths an interpreter
# outside the system prefix needs to start. Keep in step with make-fixture-env.sh
# and test-env.mjs.
ALLOWED = frozenset({
    "PATH", "HOME", "TMPDIR", "LANG", "LANGUAGE",
    "GIT_AUTHOR_NAME", "GIT_AUTHOR_EMAIL", "GIT_COMMITTER_NAME", "GIT_COMMITTER_EMAIL",
    "LD_LIBRARY_PATH", "DYLD_LIBRARY_PATH",
})
ALLOWED_PREFIXES = ("LC_",)


def allowed(name):
    return name in ALLOWED or name.startswith(ALLOWED_PREFIXES)


def fixture_env(*forward, base=None, **overrides):
    """The allow-listed part of base (default os.environ), the forward names
    that are set in it, then overrides."""
    base = os.environ if base is None else base
    env = {k: v for k, v in base.items() if allowed(k) or k in forward}
    env.update(overrides)
    return env


# Names that configure the junk run's own interpreters, or the toolchain a
# suite's real cargo build uses outside make, rather than a recipe; a junk value
# there breaks the runner, not a fixture.
RUNNER_NAMES = frozenset({"SHELL", "PWD", "OLDPWD", "IFS", "CDPATH", "BASH_ENV", "ENV",
                          "BASH_VERSINFO", "BASH_VERSION", "PPID", "UID", "EUID", "SHLVL",
                          "NODE_OPTIONS", "PYTHONPATH", "PYTHONHOME", "CARGO_HOME"})
MAKE_BUILTINS = frozenset({"MAKE", "MAKECMDGOALS", "MAKEFILE_LIST", "CURDIR", "MAKE_VERSION",
                           "MAKE_RESTARTS", "MAKE_TERMOUT", "MAKE_TERMERR", "MAKEOVERRIDES",
                           "MAKEFILES", "MAKE_HOST", "MAKEFLAGS", "MFLAGS", "MAKELEVEL",
                           "SUFFIXES", "VPATH", "GPATH"})
_NAME = r"[A-Z][A-Z0-9_]*"
_SETTING = re.compile(rf"(?:^|:\s*)(?:export\s+)?({_NAME})\s*\?=|^\s*(?:un)?export[ \t]+((?:{_NAME}[ \t]+)*{_NAME})[ \t]*$"
                      rf"|\$\((?:origin|value|flavor)\s+({_NAME})\)|^\s*ifn?def\s+({_NAME})\s*$"
                      rf"|\$[({{]({_NAME})[)}}]|\$\$\{{?({_NAME})", re.M)


def makefile_settings(text):
    """Every name the Makefile can read from the environment: ?= defaults
    (target-specific too), exported and unexported names, origin/value/ifdef
    probes, $(NAME) uses and recipe shell reads ($$NAME). A name the Makefile
    assigns outright ignores the environment, so junk there is harmless, and
    one it reads before assigning is caught."""
    names = set()
    for match in _SETTING.finditer(text):
        for group in match.groups():
            names.update((group or "").split())
    return sorted(names - MAKE_BUILTINS - RUNNER_NAMES)


def users(root=ROOT):
    """(kind, path) for every suite that builds its make environment here."""
    scripts = root / "scripts"
    found = []
    for path in sorted(scripts.glob("test_*.py")):
        if path.name != "test_make_fixture_env.py" and re.search(r"^from make_fixture_env import|^import make_fixture_env",
                                                                path.read_text(), re.M):
            found.append(("python", path))
    for path in sorted(scripts.glob("*.test.sh")):
        if re.search(r"^\s*(?:\.|source) .*make-fixture-env\.sh", path.read_text(), re.M):
            found.append(("shell", path))
    for path in sorted(scripts.glob("*.test.mjs")):
        if re.search(r"""^import \{[^}]*\bmakeFixtureEnv\b[^}]*\} from ['"]\./test-env\.mjs['"]""", path.read_text(), re.M):
            found.append(("node", path))
    return found


JUNK = "/nonexistent/make-fixture-junk"


def junk_run(root=ROOT):
    junk = {name: JUNK for name in makefile_settings((root / "Makefile").read_text()) if not allowed(name)}
    env = {**os.environ, **junk}
    suites = users(root)
    # Start Python suites first (test_rust_test_policy is the longest) so they
    # overlap with the faster shell and Node suites.
    order = {"python": 0, "shell": 1, "node": 2}
    suites.sort(key=lambda item: (order.get(item[0], 9), item[1].name))
    env_jobs = os.environ.get("MAKE_FIXTURE_ENV_JOBS", "").strip()
    try:
        workers = int(env_jobs) if env_jobs else max(2, min(4, os.cpu_count() or 4))
    except ValueError:
        workers = max(2, min(4, os.cpu_count() or 4))
    workers = max(1, min(len(suites), workers)) if suites else 1
    print(f"make-fixture-env junk run: {len(junk)} Makefile settings set to {JUNK} ({len(suites)} suites, {workers} workers)", flush=True)

    def run_suite(item):
        kind, path = item
        if kind == "python":
            command = [sys.executable, "-S", "-B", "-m", "unittest", f"scripts.{path.stem}"]
        elif kind == "node":
            command = ["node", "--test", str(path.relative_to(root))]
        else:
            command = ["bash", str(path.relative_to(root))]
        result = subprocess.run(command, cwd=root, env=env, stdin=subprocess.DEVNULL,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        return path.name, command, result.returncode, result.stdout

    lock = threading.Lock()
    failed = []
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = [pool.submit(run_suite, item) for item in suites]
        for future in as_completed(futures):
            name, command, code, output = future.result()
            with lock:
                print(f"== {' '.join(command)}", flush=True)
                if output:
                    if not output.endswith("\n"):
                        output += "\n"
                    sys.stdout.write(output)
                    sys.stdout.flush()
            if code != 0:
                failed.append(name)
    if failed:
        print("make-fixture-env junk run: FAILED with junk Makefile settings in the caller's environment: "
              + ", ".join(sorted(failed)) + " (build the make environment with make_fixture_env; see scripts/make_fixture_env.py)",
              file=sys.stderr)
        return 1
    print("make-fixture-env junk run: every suite passed", flush=True)
    return 0


if __name__ == "__main__":
    if sys.argv[1:] == ["--junk-run"]:
        sys.exit(junk_run())
    if sys.argv[1:] == ["--makefile-settings"]:
        print("\n".join(makefile_settings((ROOT / "Makefile").read_text())))
        sys.exit(0)
    sys.exit("usage: make_fixture_env.py --junk-run | --makefile-settings")
