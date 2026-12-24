"""Store-postgres Clippy and nextest parity between intentd CI and local gates.

Parses every `cargo clippy` and `cargo nextest run` step across intentd CI's
`store-postgres-*` jobs and checks them against:
  - Makefile's `clippy-postgres` target,
  - `scripts/check_changed.py` `FEATURE_CLIPPY_PASSES` (together with Makefile
    `clippy`'s own feature-gated passes), and
  - `scripts/resumable_nextest.py` `POSTGRES_CRATES`.

Script tests derive their expected `clippy-postgres` passes from the Makefile
parser, so adding a pass needs no test edit.
"""
from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
import re
import shlex


BOOLEAN_TARGET_FLAGS = frozenset({
    "--all-targets",
    "--lib",
    "--bins",
    "--tests",
    "--benches",
    "--examples",
    "--all-features",
})
NAMED_TARGET_FLAGS = frozenset({"--bin", "--test", "--bench", "--example"})
CLIPPY_VALUE_FLAGS = frozenset({
    "--jobs",
    "-j",
    "--target",
    "--target-dir",
    "--manifest-path",
    "--profile",
    "--color",
    "--message-format",
    "--config",
})
NEXTEST_VALUE_FLAGS = frozenset({
    "-E",
    "--filterset",
    "--filter-expr",
    "--partition",
    "--test",
    "--bin",
    "--bench",
    "--example",
    "--features",
    "-F",
    "--profile",
    "--retries",
    "--test-threads",
    "--jobs",
    "-j",
    "--target",
    "--target-dir",
    "--manifest-path",
    "--config",
    "--run-ignored",
    "--color",
    "--message-format",
    "--status-level",
    "--final-status-level",
    "--failure-output",
    "--success-output",
})

# Crates whose Postgres tests are matched per-binary / per-module in
# `resumable_nextest.needs_postgres` instead of whole-crate in `POSTGRES_CRATES`
# (because they also carry SQLite / lint targets that run without Postgres).
POSTGRES_PARTIAL_CRATES: frozenset[str] = frozenset({"intent-store"})


@dataclass(frozen=True, order=True)
class ClippyPass:
    crate: str
    features: tuple[str, ...]
    no_default_features: bool = False
    targets: tuple[str, ...] = ()

    def describe(self) -> str:
        parts = [self.crate]
        if self.no_default_features:
            parts.append("--no-default-features")
        if self.features:
            parts.extend(["--features", ",".join(self.features)])
        parts.extend(self.targets)
        return " ".join(parts)


@dataclass(frozen=True, order=True)
class NextestCrate:
    """PENDING_CI_ONLY key scoping a CI-first allowance to POSTGRES_CRATES only."""

    crate: str

    def describe(self) -> str:
        return f"nextest:{self.crate}"


def _normalize_features(specs: Iterable[str]) -> tuple[str, ...]:
    tokens = {
        token
        for spec in specs
        for token in re.split(r"[\s,]+", spec.strip())
        if token
    }
    return tuple(sorted(tokens))


def _split_command_segments(command: str) -> list[list[str]]:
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
    return segments


def _cargo_subcommand(words: list[str]) -> int | None:
    if "cargo" not in words:
        return None
    cargo_idx = words.index("cargo")
    if "echo" in words[:cargo_idx]:
        return None
    return next(
        (i for i in range(cargo_idx + 1, len(words)) if not words[i].startswith("+")),
        None,
    )


def _extract_clippy_passes_from_command(
    command: str, *, require_features: bool = False
) -> list[ClippyPass]:
    if "cargo" not in command or "clippy" not in command:
        return []
    passes: list[ClippyPass] = []
    for words in _split_command_segments(command):
        subcommand_idx = _cargo_subcommand(words)
        if subcommand_idx is None or words[subcommand_idx] != "clippy":
            continue
        packages: list[str] = []
        feature_specs: list[str] = []
        no_default_features = False
        targets: list[str] = []
        i = subcommand_idx + 1
        while i < len(words) and words[i] != "--":
            word = words[i]
            if word in {"-p", "--package"} and i + 1 < len(words):
                packages.append(words[i + 1])
                i += 2
            elif word.startswith("--package="):
                packages.append(word.split("=", 1)[1])
                i += 1
            elif word.startswith("-p") and len(word) > 2:
                packages.append(word[2:])
                i += 1
            elif word in {"-F", "--features"} and i + 1 < len(words):
                feature_specs.append(words[i + 1])
                i += 2
            elif word.startswith("--features="):
                feature_specs.append(word.split("=", 1)[1])
                i += 1
            elif word.startswith("-F") and len(word) > 2:
                feature_specs.append(word[2:])
                i += 1
            elif word == "--no-default-features":
                no_default_features = True
                i += 1
            elif word in BOOLEAN_TARGET_FLAGS:
                targets.append(word)
                i += 1
            elif word in NAMED_TARGET_FLAGS and i + 1 < len(words):
                targets.append(f"{word}={words[i + 1]}")
                i += 2
            elif any(word.startswith(f"{flag}=") for flag in NAMED_TARGET_FLAGS):
                targets.append(word)
                i += 1
            elif word in CLIPPY_VALUE_FLAGS and i + 1 < len(words):
                i += 2
            else:
                i += 1
        features = _normalize_features(feature_specs)
        normalized_targets = tuple(sorted(set(targets)))
        has_feature_override = bool(
            features or no_default_features or "--all-features" in normalized_targets
        )
        if require_features:
            if not packages or not has_feature_override:
                continue
        elif not packages:
            raise AssertionError(
                f"store-postgres clippy command has no -p/--package crate: {command!r}"
            )
        for pkg in packages:
            passes.append(
                ClippyPass(
                    crate=pkg,
                    features=features,
                    no_default_features=no_default_features,
                    targets=normalized_targets,
                )
            )
    return passes


def _extract_nextest_crates_from_command(command: str) -> list[str]:
    if "cargo" not in command or "nextest" not in command:
        return []
    crates: list[str] = []
    for words in _split_command_segments(command):
        subcommand_idx = _cargo_subcommand(words)
        if (
            subcommand_idx is None
            or words[subcommand_idx] != "nextest"
            or subcommand_idx + 1 >= len(words)
            or words[subcommand_idx + 1] != "run"
        ):
            continue
        packages: list[str] = []
        i = subcommand_idx + 2
        while i < len(words) and words[i] != "--":
            word = words[i]
            if word in {"-p", "--package"} and i + 1 < len(words):
                packages.append(words[i + 1])
                i += 2
            elif word.startswith("--package="):
                packages.append(word.split("=", 1)[1])
                i += 1
            elif word.startswith("-p") and len(word) > 2:
                packages.append(word[2:])
                i += 1
            elif word in NEXTEST_VALUE_FLAGS and i + 1 < len(words):
                i += 2
            else:
                i += 1
        if not packages:
            raise AssertionError(
                f"store-postgres nextest command has no -p/--package crate: {command!r}"
            )
        crates.extend(packages)
    return crates


def _iter_ci_store_postgres_commands(workflow_text: str) -> list[str]:
    lines = workflow_text.splitlines()
    job_starts = [
        i
        for i, line in enumerate(lines)
        if re.match(r"^  store-postgres(?:-[A-Za-z0-9_-]*)?:\s*(?:#.*)?$", line)
    ]
    if not job_starts:
        raise AssertionError("no store-postgres-* jobs found in intentd CI workflow")

    commands: list[str] = []
    for start in job_starts:
        end = next(
            (
                i
                for i in range(start + 1, len(lines))
                if re.match(r"^  [A-Za-z0-9_-]+:\s*(?:#.*)?$", lines[i])
            ),
            len(lines),
        )
        job_lines = lines[start + 1 : end]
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
                    commands.append(folded)
                else:
                    joined = re.sub(r"\\\n", " ", "\n".join(block))
                    commands.extend(joined.splitlines())
            else:
                if len(rest) >= 2 and rest[0] == rest[-1] and rest[0] in {"'", '"'}:
                    rest = rest[1:-1]
                commands.append(rest)
                i += 1
    return commands


def extract_ci_store_postgres_clippy_passes(workflow_text: str) -> list[ClippyPass]:
    passes: list[ClippyPass] = []
    for command in _iter_ci_store_postgres_commands(workflow_text):
        passes.extend(_extract_clippy_passes_from_command(command))
    if not passes:
        raise AssertionError("no cargo clippy passes found in store-postgres-* jobs")
    return passes


def extract_ci_postgres_clippy_crates(workflow_text: str) -> list[str]:
    return [p.crate for p in extract_ci_store_postgres_clippy_passes(workflow_text)]


def extract_ci_store_postgres_nextest_crates(workflow_text: str) -> list[str]:
    crates: list[str] = []
    for command in _iter_ci_store_postgres_commands(workflow_text):
        crates.extend(_extract_nextest_crates_from_command(command))
    unique = list(dict.fromkeys(crates))
    if not unique:
        raise AssertionError("no cargo nextest run crates found in store-postgres-* jobs")
    return unique


def _extract_makefile_recipe_lines(makefile_text: str, target: str) -> tuple[bool, list[str]]:
    lines = makefile_text.splitlines()
    target_re = re.compile(rf"^{re.escape(target)}\s*:(?!=)")
    found_target = False
    recipe_lines: list[str] = []
    i = 0
    while i < len(lines):
        if not target_re.match(lines[i]):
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
    return found_target, recipe_lines


def extract_makefile_clippy_passes(
    makefile_text: str,
    target: str = "clippy-postgres",
    *,
    require_features: bool = False,
) -> list[ClippyPass]:
    found_target, recipe_lines = _extract_makefile_recipe_lines(makefile_text, target)
    if not found_target:
        if require_features:
            return []
        raise AssertionError(f"{target} target not found in Makefile")

    passes: list[ClippyPass] = []
    for raw in recipe_lines:
        cleaned = re.sub(r"^[\s@\-+]+", "", raw)
        passes.extend(_extract_clippy_passes_from_command(cleaned, require_features=require_features))
    if not passes and not require_features:
        raise AssertionError(f"no cargo clippy passes found in Makefile {target} target")
    return passes


def extract_makefile_postgres_clippy_crates(makefile_text: str) -> list[str]:
    return [p.crate for p in extract_makefile_clippy_passes(makefile_text)]


def add_makefile_postgres_clippy_crate(makefile_text: str, crate: str) -> str:
    """Return the Makefile with one more clippy-postgres line, a copy of the
    target's last clippy command linting `crate`, for tests that must follow the list."""
    lines = makefile_text.splitlines(keepends=True)
    start = next((i for i, line in enumerate(lines) if re.match(r"^clippy-postgres\s*:(?!=)", line)), None)
    if start is None:
        raise AssertionError("clippy-postgres target not found in Makefile")
    # Same recipe shape as extract_makefile_clippy_passes: tab lines,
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
    clippy_cmds = [
        (first, end) for first, end in commands
        if _extract_clippy_passes_from_command(
            re.sub(r"^[\s@\-+]+", "", re.sub(r"\\\n\s*", " ", "".join(lines[first:end]))))
    ]
    if not clippy_cmds:
        raise AssertionError("no cargo clippy command in the Makefile clippy-postgres target")
    first, end = clippy_cmds[-1]
    block = "".join(lines[first:end])
    added, count = re.subn(r"(-p|--package)(\s+|=)[^\s\\]+", rf"\g<1>\g<2>{crate}", block, count=1)
    if count != 1:
        raise AssertionError(f"no -p/--package in the last clippy-postgres command: {block!r}")
    head = "".join(lines[:end])
    if not head.endswith("\n"):
        head += "\n"
    return head + added + "".join(lines[end:])


def extract_planner_clippy_passes(
    passes: tuple[tuple[str, str, tuple[str, ...]], ...],
) -> list[ClippyPass]:
    result: list[ClippyPass] = []
    for crate, feature, target_flags in passes:
        no_default_features = False
        targets: list[str] = []
        i = 0
        while i < len(target_flags):
            flag = target_flags[i]
            if flag == "--no-default-features":
                no_default_features = True
                i += 1
            elif flag in NAMED_TARGET_FLAGS and i + 1 < len(target_flags):
                targets.append(f"{flag}={target_flags[i + 1]}")
                i += 2
            else:
                targets.append(flag)
                i += 1
        result.append(
            ClippyPass(
                crate=crate,
                features=_normalize_features([feature]),
                no_default_features=no_default_features,
                targets=tuple(sorted(set(targets))),
            )
        )
    return result


# Crates or ClippyPasses that intentd CI's `store-postgres-*` jobs may run
# before the pinned monorepo Makefile, planner and POSTGRES_CRATES list them: a
# new step lands in intentd first, and until the pin includes that step the
# local lists cannot name it (the parity check rejects it as extra; a crate the
# pin lacks also fails check-makefile-targets). Self-expiring: once any local
# surface lists the pending item too, the parity check fails until it is removed
# here, and each entry carries a backstop date after which it fails anyway, so a
# finalize step that never happens cannot hide the drift for good.
PendingKey = str | ClippyPass | NextestCrate

PENDING_CI_ONLY: dict[PendingKey, str] = {}


def _pending_label(key: PendingKey) -> str:
    return key.describe() if isinstance(key, (ClippyPass, NextestCrate)) else key


def _is_pending_pass(clippy_pass: ClippyPass, pending: dict[PendingKey, str]) -> bool:
    return clippy_pass in pending or clippy_pass.crate in pending


def _is_pending_nextest_crate(crate: str, pending: dict[PendingKey, str]) -> bool:
    return crate in pending or NextestCrate(crate) in pending


def assert_store_postgres_parity(
    workflow_text: str,
    makefile_text: str,
    passes: tuple[tuple[str, str, tuple[str, ...]], ...],
    postgres_crates: Iterable[str] | None = None,
    pending_ci_only: dict[PendingKey, str] | None = None,
    today: str | None = None,
) -> None:
    if pending_ci_only is None:
        pending_ci_only = PENDING_CI_ONLY
    if today is None:
        import datetime

        today = datetime.date.today().isoformat()

    ci_passes = extract_ci_store_postgres_clippy_passes(workflow_text)
    makefile_passes = extract_makefile_clippy_passes(makefile_text, target="clippy-postgres")
    makefile_clippy_feature_passes = extract_makefile_clippy_passes(
        makefile_text, target="clippy", require_features=True
    )
    planner_passes = extract_planner_clippy_passes(passes)

    for label, found_passes in (
        ("packages/intentd/.github/workflows/ci.yml store-postgres-*", ci_passes),
        ("Makefile clippy-postgres", makefile_passes),
        ("scripts/check_changed.py FEATURE_CLIPPY_PASSES", planner_passes),
    ):
        if len(found_passes) != len(set(found_passes)):
            raise AssertionError(
                f"duplicate store-postgres clippy pass in {label}: {[p.describe() for p in found_passes]}"
            )

    ci_pass_set = set(ci_passes)
    makefile_pass_set = set(makefile_passes)
    clippy_feature_set = set(makefile_clippy_feature_passes)
    planner_pass_set = set(planner_passes)

    ci_nextest_crates: list[str] = []
    ci_whole_nextest: set[str] = set()
    local_pg_crates: set[str] = set()
    problems: list[str] = []

    if postgres_crates is not None:
        ci_nextest_crates = extract_ci_store_postgres_nextest_crates(workflow_text)
        ci_whole_nextest = set(ci_nextest_crates) - POSTGRES_PARTIAL_CRATES
        local_pg_crates = set(postgres_crates)
        split_in_local = sorted(local_pg_crates & POSTGRES_PARTIAL_CRATES)
        if split_in_local:
            problems.append(
                "scripts/resumable_nextest.py POSTGRES_CRATES must not list split crate(s): "
                + ", ".join(split_in_local)
            )

    ci_clippy_crates = {p.crate for p in ci_pass_set}
    local_clippy_crates = {p.crate for p in makefile_pass_set | (planner_pass_set - clippy_feature_set)}

    for key, until in sorted(pending_ci_only.items(), key=lambda kv: _pending_label(kv[0])):
        if isinstance(key, ClippyPass):
            if key in ci_pass_set and (key in makefile_pass_set or key in planner_pass_set):
                problems.append(
                    f"remove {key.describe()} from PENDING_CI_ONLY: intentd CI lints it and the "
                    "Makefile or planner lists it now (list it in both)"
                )
        elif isinstance(key, NextestCrate):
            if postgres_crates is not None and key.crate in ci_whole_nextest and key.crate in local_pg_crates:
                problems.append(
                    f"remove {key.describe()} from PENDING_CI_ONLY: intentd CI tests it and "
                    "POSTGRES_CRATES lists it now"
                )
        else:
            in_ci = key in ci_clippy_crates or (postgres_crates is not None and key in ci_whole_nextest)
            in_local = key in local_clippy_crates or (postgres_crates is not None and key in local_pg_crates)
            if in_ci and in_local:
                problems.append(
                    f"remove {key} from PENDING_CI_ONLY: intentd CI runs it and at least one "
                    "local list includes it now (list it in every applicable local surface)"
                )
        if today > until:
            problems.append(
                f"PENDING_CI_ONLY entry {_pending_label(key)} expired on {until}: add its local "
                "twin(s) and remove the entry"
            )

    missing_mk = sorted(p for p in ci_pass_set - makefile_pass_set if not _is_pending_pass(p, pending_ci_only))
    extra_mk = sorted(makefile_pass_set - ci_pass_set)
    if missing_mk:
        problems.append(
            "Makefile clippy-postgres is missing CI pass(es): "
            + ", ".join(p.describe() for p in missing_mk)
        )
    if extra_mk:
        problems.append(
            "Makefile clippy-postgres has extra pass(es) not in CI: "
            + ", ".join(p.describe() for p in extra_mk)
        )

    missing_planner_ci = sorted(
        p for p in ci_pass_set - planner_pass_set if not _is_pending_pass(p, pending_ci_only)
    )
    missing_planner_clippy = sorted(clippy_feature_set - planner_pass_set)
    extra_planner = sorted(planner_pass_set - ci_pass_set - clippy_feature_set)
    if missing_planner_ci:
        problems.append(
            "scripts/check_changed.py FEATURE_CLIPPY_PASSES is missing CI pass(es): "
            + ", ".join(p.describe() for p in missing_planner_ci)
        )
    if missing_planner_clippy:
        problems.append(
            "scripts/check_changed.py FEATURE_CLIPPY_PASSES is missing Makefile clippy pass(es): "
            + ", ".join(p.describe() for p in missing_planner_clippy)
        )
    if extra_planner:
        problems.append(
            "scripts/check_changed.py FEATURE_CLIPPY_PASSES has extra pass(es) not in CI: "
            + ", ".join(p.describe() for p in extra_planner)
        )

    if postgres_crates is not None:
        missing_pg = sorted(
            c for c in ci_whole_nextest - local_pg_crates if not _is_pending_nextest_crate(c, pending_ci_only)
        )
        extra_pg = sorted(local_pg_crates - ci_whole_nextest - POSTGRES_PARTIAL_CRATES)
        if missing_pg:
            problems.append(
                "scripts/resumable_nextest.py POSTGRES_CRATES is missing CI crate(s): "
                + ", ".join(missing_pg)
            )
        if extra_pg:
            problems.append(
                "scripts/resumable_nextest.py POSTGRES_CRATES has extra crate(s) not in CI: "
                + ", ".join(extra_pg)
            )

    if problems:
        summary = [f"clippy: {[p.describe() for p in ci_passes]}"]
        if postgres_crates is not None:
            summary.append(f"nextest: {ci_nextest_crates}")
        raise AssertionError(
            "store-postgres-* parity drift against packages/intentd/.github/workflows/ci.yml "
            f"({'; '.join(summary)}):\n  - " + "\n  - ".join(problems)
        )


def assert_postgres_clippy_parity(
    workflow_text: str,
    makefile_text: str,
    passes: tuple[tuple[str, str, tuple[str, ...]], ...],
    pending_ci_only: dict[PendingKey, str] | None = None,
    today: str | None = None,
) -> None:
    assert_store_postgres_parity(
        workflow_text,
        makefile_text,
        passes,
        postgres_crates=None,
        pending_ci_only=pending_ci_only,
        today=today,
    )
