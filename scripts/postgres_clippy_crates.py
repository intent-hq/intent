"""Postgres Clippy crate lists from intentd CI, the Makefile and check_changed.py.

The parity check keeps the three in step; script tests derive their expected
clippy-postgres calls from the Makefile parser, so a new crate needs no test edit.
"""
from __future__ import annotations

import re
import shlex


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
    start = next((i for i, line in enumerate(lines) if re.match(r"^clippy-postgres\s*:(?!=)", line)), None)
    if start is None:
        raise AssertionError("clippy-postgres target not found in Makefile")
    # Same recipe shape as extract_makefile_postgres_clippy_crates: tab lines,
    # backslash continuations, and blank or comment lines between them.
    commands: list[tuple[int, int]] = []
    i = start + 1
    while i < len(lines):
        if lines[i].startswith("\t"):
            first = i
            while lines[i].rstrip("\n").endswith("\\") and i + 1 < len(lines):
                i += 1
            commands.append((first, i + 1))
            i += 1
        elif lines[i].strip() == "" or lines[i].lstrip().startswith("#"):
            i += 1
        else:
            break
    postgres = [
        (first, end) for first, end in commands
        if _extract_postgres_clippy_crates_from_command(
            re.sub(r"^[\s@\-+]+", "", re.sub(r"\\\n\s*", " ", "".join(lines[first:end]))))
    ]
    if not postgres:
        raise AssertionError("no postgres cargo clippy command in the Makefile clippy-postgres target")
    first, end = postgres[-1]
    block = "".join(lines[first:end])
    added, count = re.subn(r"(-p|--package)(\s+|=)[^\s\\]+", rf"\g<1>\g<2>{crate}", block, count=1)
    if count != 1:
        raise AssertionError(f"no -p/--package in the last clippy-postgres command: {block!r}")
    head = "".join(lines[:end])
    if not head.endswith("\n"):
        head += "\n"
    return head + added + "".join(lines[end:])


def extract_planner_postgres_clippy_crates(
    passes: tuple[tuple[str, str, tuple[str, ...]], ...],
) -> list[str]:
    return [crate for crate, feature, _flags in passes if _has_postgres_feature(feature)]


# Crates whose Postgres Clippy pass intentd CI may run before the pinned
# monorepo Makefile and planner list it: a new crate's step lands in intentd
# first, and until the pin includes that step the Makefile cannot name the
# crate (the parity check rejects it as extra; a crate the pin lacks also fails
# check-makefile-targets). Self-expiring: once the Makefile or planner lists the
# crate too, the parity check fails until it is removed here, and each entry
# carries a backstop date after which it fails anyway, so a finalize step
# that never happens cannot hide the drift for good.
PENDING_CI_ONLY: dict[str, str] = {
    # intentd#4662 added both to store-postgres-clippy; list them in the
    # Makefile and FEATURE_CLIPPY_PASSES once the monorepo pin includes it.
    "intent-repo-engine": "2027-01-13",
    "intentd-repos": "2027-01-13",
}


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
    for crate in sorted(set(pending_ci_only) & ci_set & (set(makefile_crates) | set(planner_crates))):
        problems.append(
            f"remove {crate} from PENDING_CI_ONLY: intentd CI lints it and the Makefile or "
            "planner lists it now (list it in both)"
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
