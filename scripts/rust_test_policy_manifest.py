#!/usr/bin/env python3
"""The intentd files scripts/test_rust_test_policy.py copies into its fake checkout.

That test drives the real root and intentd launchers in a temporary checkout.
It used to copy a hand-kept list of intentd scripts, so intentd#2896 (a new
scripts/ci-killed-rustc-retry.sh called by coverage-*.sh) merged green and the
monorepo merge queue ejected the pin bump intent#8277 31 times until intent#8301
added the file to the list. The list is now derived: the launcher entrypoints
the test drives, plus every intentd ``scripts/<name>`` file they reference,
followed transitively. A new helper is copied without a monorepo change.

scripts/consumer-checks-shell-suites.sh reads the same list (``--watched``) to
decide when an intentd PR runs the test in monorepo-consumer-checks.

Followed: literal ``scripts/<name>`` references, and inside scripts/ a sibling
named relative to the script's directory (``"$script_dir/x.sh"``,
``"$(dirname "$0")/x.py"``, ``Path(__file__).with_name("x.py")``). Full-line ``#`` comments are ignored so prose
mentions do not widen the list. A computed name such as the root Makefile's
``./scripts/$@.sh`` is not followed: add such a helper to ENTRYPOINTS. The
watch list also keeps references whose file is missing, so deleting a helper
that a launcher still calls selects the test.

The same test also runs the root Makefile recipes, which call monorepo
``scripts/`` helpers. Those were a hand-kept tuple too, and the ci.yml "Select
intentd test changes" pathspec a second copy, so intent#10698's new
scripts/source_lint_selection.py failed python-tests and then ci-policy before
both lists were edited. ``--monorepo`` derives them: walk the root Makefile from
MONOREPO_TARGETS (prerequisites, ``$(MAKE)`` calls, the variables a reached
recipe expands), collect monorepo ``scripts/<name>.py|.sh`` references (not
``$(INTENTD_DIR)/scripts/...`` or a helper's own x.test.sh / test_x.py), then
follow those helpers as above plus their Python imports of sibling modules
(``import gate_storage``, ``from _vendor import tomli``, a package listed whole;
a missing non-stdlib import stays watched as both forms).
Node checks are left out: the test stubs ``node`` and copies the one real
checker itself. It reads no submodule, so CI runs it before checking intentd
out; the list keeps missing references, as ``--watched`` does.

Usage: rust_test_policy_manifest.py [--component DIR] [--repo-root DIR] [--watched | --monorepo]
"""
from __future__ import annotations

import argparse
from pathlib import Path
import re
import shlex
import sys

ROOT = Path(__file__).resolve().parents[1]

# Launchers the test runs directly or that the root Makefile reaches through a
# computed name (coverage-e2e / coverage-all run ./scripts/$@.sh).
ENTRYPOINTS = (
    "Makefile",
    "scripts/with-test-policy.sh",
    "scripts/changed-tests.sh",
    "scripts/coverage-all.sh",
    "scripts/coverage-e2e.sh",
)

# The test replaces this one with a synthetic stub (the real one validates a
# Linux-only payload), so the real file is never copied or watched.
STUBBED = frozenset({"scripts/prepare-acp-callback-fixture.py"})

# Root Makefile files that run intentd scripts in the test's routes.
ROOT_LAUNCHERS = ("Makefile",)

_NAME = r"([A-Za-z0-9_][A-Za-z0-9_.-]*)"
_COMPONENT_REFERENCE = re.compile(r"(?<![\w.-])scripts/" + _NAME)
# Inside scripts/: a sibling named relative to the script's own directory, as
# "$script_dir/x.sh", "${here}/x.py" or "$(dirname "${BASH_SOURCE[0]}")/x.py".
_SIBLING_REFERENCE = re.compile(
    r"(?:\$\{?\w+\}?|\))\"?/([A-Za-z0-9_][A-Za-z0-9_.-]*\.(?:sh|py|mjs|cjs|js|json))(?![\w.-])")
# Inside scripts/: a Python sibling, as Path(__file__).with_name("x.py").
_PYTHON_SIBLING_REFERENCE = re.compile(r"with_name\(\s*[\"']" + _NAME + r"[\"']\s*\)")
_ROOT_REFERENCE = re.compile(r"INTENTD_DIR\)?\"?/scripts/" + _NAME)


def _code(text: str) -> str:
    return "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("#"))


def _references(text: str, *patterns: re.Pattern[str]) -> set[str]:
    code = _code(text)
    names = {name.rstrip(".") for pattern in patterns for name in pattern.findall(code)}
    # A name cut short by a glob or an expansion (scripts/test-*, scripts/x-$y)
    # ends in punctuation; it names no file, so it is neither copied nor watched.
    return {"scripts/" + name for name in names if name[-1:].isalnum()}


def reference_closure(component: Path, entrypoints, stubbed=frozenset()) -> tuple[set[str], set[str]]:
    """(entrypoints and the component files they reach that exist, every path
    referenced on the way, existing or not). ``stubbed`` paths are not followed
    and are left out of both sets. scripts/callback_fixture_manifest.py shares it."""
    pending = list(entrypoints)
    referenced = set(pending)
    found: set[str] = set()
    while pending:
        relative = pending.pop()
        if relative in found or relative in stubbed:
            continue
        path = component / relative
        if not path.is_file():
            continue
        found.add(relative)
        patterns = [_COMPONENT_REFERENCE]
        if relative.startswith("scripts/"):
            patterns += [_SIBLING_REFERENCE, _PYTHON_SIBLING_REFERENCE]
        refs = _references(path.read_text(errors="replace"), *patterns)
        referenced |= refs
        pending += sorted(refs)
    return found, referenced - stubbed


def _scan(component: Path, repo_root: Path) -> tuple[set[str], set[str]]:
    """(files that exist and are copied, every path referenced on the way)."""
    entrypoints = list(ENTRYPOINTS)
    for name in ROOT_LAUNCHERS:
        path = repo_root / name
        if path.is_file():
            entrypoints += sorted(_references(path.read_text(errors="replace"), _ROOT_REFERENCE))
    return reference_closure(component, entrypoints, STUBBED)


def component_files(component: Path, repo_root: Path = ROOT) -> list[str]:
    """Component-relative files to copy, sorted; missing references are skipped."""
    return sorted(_scan(component, repo_root)[0])


def watched_files(component: Path, repo_root: Path = ROOT) -> list[str]:
    """Paths whose change can break the test: every entrypoint and every path the
    launchers reference, whether it exists or not. A deleted helper that is
    still called stays watched, so deleting it selects the test."""
    found, referenced = _scan(component, repo_root)
    return sorted({*ENTRYPOINTS, *found, *referenced})


# Root Makefile targets test_rust_test_policy.py runs; their reach decides the
# monorepo helpers it copies and the ci.yml pathspec that selects it.
MONOREPO_TARGETS = (
    "test", "test-intentd", "test-changed", "test-select", "gate", "check", "clippy",
    "lint-sources", "coverage-changed", "coverage-e2e", "coverage-all",
)

# The arguments of a sub-make, up to the end of its shell command.
_MAKE_CALL = re.compile(r"\$[({]MAKE[)}]((?:[^;&|\n\\]|\\\n)*)")
_CONDITIONAL = re.compile(r"^[ \t]*(?:ifeq|ifneq|ifdef|ifndef|else|endif)\b")
_MAKE_VARIABLE = re.compile(r"\$[({](?:call[ \t]+)?([A-Za-z_][A-Za-z0-9_]*)")
_ASSIGNMENT = re.compile(r"^(?:override[ \t]+|export[ \t]+)?([A-Za-z_][A-Za-z0-9_]*)[ \t]*(?:::=|:=|\?=|\+=|!=|=)(.*)$")
_DEFINE = re.compile(r"^define[ \t]+([A-Za-z_][A-Za-z0-9_]*)")
_RULE = re.compile(r"^([\w.%-]+(?:[ \t]+[\w.%-]+)*)[ \t]*:(?![:=])(.*)$")
# A monorepo helper: bare, ./scripts/x, or under $(CURDIR) / $(ROOT_DIR) (quoted
# or not). A component path ($(INTENTD_DIR)/scripts/x, "$$INTENTD_DIR/scripts/x")
# follows another "/" and is skipped; one named after a `cd "$(INTENTD_DIR)"` is
# not told apart, but names no monorepo file, so it is only watched, never copied.
_MONOREPO_REFERENCE = re.compile(
    r"(?:(?<![\w./$)}-])|(?<=(?<![\w.])\./)|(?<=\$\(CURDIR\)/)|(?<=\$\(CURDIR\)\"/)"
    r"|(?<=\$\(ROOT_DIR\)/)|(?<=\$\(ROOT_DIR\)\"/))scripts/" + _NAME)
_PYTHON_IMPORT = re.compile(
    r"^[ \t]*(?:from[ \t]+\.[ \t]+import[ \t]+([A-Za-z_]\w*)|from[ \t]+\.?([A-Za-z_]\w*)[ \t]+import"
    r"|import[ \t]+([A-Za-z_]\w*))", re.M)


def _expand(text: str, variables: dict[str, str], depth: int = 8) -> str:
    """``text`` with known ``$(NAME)`` / ``${NAME}`` references replaced, recursively."""
    for _ in range(depth):
        expanded = re.sub(r"\$[({]([A-Za-z_][A-Za-z0-9_]*)[)}]",
                          lambda m: variables.get(m.group(1), m.group(0)), text)
        if expanded == text:
            break
        text = expanded
    return text


def _makefile(text: str) -> tuple[dict[str, str], dict[str, str]]:
    """(target -> prerequisites and recipe, variable -> definition), comments
    dropped. Rule lines are read with their variables expanded, so
    ``check: $(RUST_CHECK_TARGETS)`` and ``$(INTENTD_TREE_GATES): x`` count."""
    variables: dict[str, str] = {}
    logical: list[str] = []
    define: str | None = None
    continued: str | None = None
    for line in text.splitlines():
        if define is not None:
            if line.strip() == "endef":
                define = None
            else:
                variables[define] += "\n" + line
            continue
        if continued is not None:
            variables[continued] += "\n" + line.rstrip("\\")
            continued = continued if line.endswith("\\") else None
            continue
        if line.lstrip().startswith("#"):
            continue
        if not line.startswith("\t"):
            match = _DEFINE.match(line)
            if match:
                define = match.group(1)
                variables.setdefault(define, "")
                continue
            match = _ASSIGNMENT.match(line)
            if match:
                name = match.group(1)
                variables[name] = variables.get(name, "") + "\n" + match.group(2).rstrip("\\")
                continued = name if line.endswith("\\") else None
                continue
        logical.append(line)
    rules: dict[str, str] = {}
    current: list[str] = []
    continues = False
    for line in logical:
        # A recipe line, a continuation of one (tab or not), or a conditional
        # inside the recipe keeps the rule open.
        if current and (line.startswith("\t") or continues or _CONDITIONAL.match(line)):
            for target in current:
                rules[target] += "\n\t" + line.lstrip("\t")
            continues = line.endswith("\\")
            continue
        continues = False
        if current and not line.strip():
            continue
        current = []
        match = _RULE.match(_expand(line.split("##")[0], variables).replace("\n", " ").strip())
        if match and not _ASSIGNMENT.match(match.group(2).strip()):
            current = match.group(1).split()
            for target in current:
                rules[target] = rules.get(target, "") + "\n" + match.group(2)
    return rules, variables


def _make_goals(arguments: str, rules: dict[str, str]) -> list[str]:
    """The rule names among a sub-make's arguments (not flag values or VAR=x)."""
    try:
        words = shlex.split(arguments.replace("\\\n", " "), posix=True)
    except ValueError:
        words = arguments.split()
    goals, skip = [], False
    for word in words:
        if skip:
            skip = False
        elif word in ("-C", "-f", "-o", "-W", "-I"):
            skip = True
        elif word in rules:
            goals.append(word)
    return goals


def reachable_targets(text: str, targets) -> set[str]:
    """Root Makefile rules reachable from ``targets``."""
    return _walk(text, targets)[1]


def _makefile_reach(text: str, targets) -> str:
    """Text of every rule reachable from ``targets`` and every variable it expands."""
    return _walk(text, targets)[0]


def _walk(text: str, targets) -> tuple[str, set[str]]:
    rules, variables = _makefile(text)
    pending = [("rule", target) for target in targets]
    seen: set[tuple[str, str]] = set()
    reached = []
    while pending:
        item = pending.pop()
        if item in seen:
            continue
        seen.add(item)
        kind, name = item
        body = rules.get(name) if kind == "rule" else variables.get(name)
        if body is None:
            continue
        reached.append(body)
        if kind == "rule":
            prerequisites = [line for line in body.split("\n") if line and not line.startswith("\t")]
            pending += [("rule", t) for line in prerequisites for t in line.replace("|", " ").split()]
        pending += [("rule", t) for call in _MAKE_CALL.findall(body) for t in _make_goals(call, rules)]
        pending += [("variable", v) for v in _MAKE_VARIABLE.findall(body)]
    return "\n".join(reached), {name for kind, name in seen if kind == "rule" and name in rules}


def _is_helper(relative: str) -> bool:
    """A Python or shell helper, not its own suite (x.test.sh, test_x.py, named
    in its prose but never run by a recipe). Node checks run against a stub
    ``node`` in the test, and data files are read by the helpers listed."""
    name = relative.rsplit("/", 1)[-1]
    return name.endswith((".py", ".sh")) and ".test." not in name and not name.startswith("test_")


def _monorepo_scan(repo_root: Path, targets=MONOREPO_TARGETS) -> tuple[set[str], set[str]]:
    """(monorepo helpers that exist, every helper path referenced on the way)."""
    makefile = repo_root / "Makefile"
    if not makefile.is_file():
        return set(), set()
    reach = _makefile_reach(makefile.read_text(errors="replace"), targets)
    pending = sorted(filter(_is_helper, _references(reach, _MONOREPO_REFERENCE)))
    referenced = set(pending)
    found: set[str] = set()
    while pending:
        relative = pending.pop()
        if relative in found:
            continue
        path = repo_root / relative
        if path.is_dir():
            found.add(relative)
            continue
        if not path.is_file():
            continue
        found.add(relative)
        text = path.read_text(errors="replace")
        refs = set(filter(_is_helper, _references(
            text, _MONOREPO_REFERENCE, _SIBLING_REFERENCE, _PYTHON_SIBLING_REFERENCE)))
        if relative.endswith(".py"):
            for module in {a or b or c for a, b, c in _PYTHON_IMPORT.findall(_code(text))}:
                candidates = [c for c in (f"scripts/{module}.py", f"scripts/{module}")
                              if (repo_root / c).exists()]
                # A local import whose file is gone stays watched, so deleting
                # it selects the test (#10741 review: gate_storage.py, _vendor).
                if not candidates and module not in sys.stdlib_module_names:
                    candidates = [f"scripts/{module}.py", f"scripts/{module}"]
                refs.update(candidates)
        refs -= referenced
        referenced |= refs
        pending += sorted(refs)
    return found, referenced


def monorepo_files(repo_root: Path = ROOT) -> list[str]:
    """Monorepo ``scripts/`` helpers the MONOREPO_TARGETS recipes reach, sorted.
    A directory (scripts/_vendor) is listed once and copied whole."""
    return sorted(_monorepo_scan(repo_root)[0])


def monorepo_watched(repo_root: Path = ROOT) -> list[str]:
    """monorepo_files plus helpers still referenced after their deletion."""
    found, referenced = _monorepo_scan(repo_root)
    return sorted(found | referenced)


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--component", type=Path, default=ROOT / "packages/intentd")
    parser.add_argument("--repo-root", type=Path, default=ROOT)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--watched", action="store_true",
                      help="print the selection watch list instead of the copy list")
    mode.add_argument("--monorepo", action="store_true",
                      help="print the monorepo scripts/ helpers the test recipes reach, "
                           "missing ones included (needs no submodule)")
    args = parser.parse_args(argv)
    if args.monorepo:
        for relative in monorepo_watched(args.repo_root):
            print(relative)
        return 0
    if not (args.component / "scripts").is_dir():
        print(f"rust_test_policy_manifest: {args.component}/scripts is not a directory", file=sys.stderr)
        return 1
    listing = watched_files if args.watched else component_files
    for relative in listing(args.component, args.repo_root):
        print(relative)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
