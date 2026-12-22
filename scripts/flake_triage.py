#!/usr/bin/env python3
"""Three-way stress triage of a merge-queue ejection (`make flake-triage`).

When a PR is ejected by a test it did not touch, the question is whose fault
the failure is. This runs `make test-stress` on three intentd revisions, each
in its own detached worktree, and compares the failure counts:

  main    BASE (default: a fresh origin/main)
  merged  BASE plus the PR head (a --no-ff merge), the tree the queue tests
  pr      the PR head alone

and prints a Markdown table with one verdict per test: "fails on main",
"caused by this PR" or "inconclusive". The merged run is compared with main
(one-sided Fisher exact test on failing runs, p < 0.05); the PR-alone run only
adds notes (a failure that needs newer main, or one main already fixed). After
the verdict, it checks GitHub (read-only, fail-soft) for open intentd PRs and
PRs merged in the last 48 hours that modify the failing tests' source files.

E is a nextest filterset. RUN=<GitHub Actions run URL> reads the run's failed
logs with gh, builds E from the tests whose final status failed (a test that
passed on retry did not eject anything) and from the tests a `cargo test` step
failed (the transfer contract script runs its test that way; the stress runs
still use nextest), and takes the PR from the merge-queue
branch name (gh-readonly-queue/main/pr-<N>-<sha>). Unless BASE is set, it then
replays that queue entry: main is the <sha> it was built on and merged is the
run's own head commit, so PRs queued ahead and later pushes to main or the PR
do not change what is compared.

The worktrees live at stable paths under GATE_CACHE_DIR/flake-triage/worktrees/
<checkout hash>/{main,merged,pr}; a lock keeps two triages of one checkout
apart. Each holds its own Cargo build (13-20 GiB), so the run deletes them when
it ends, failed or not. KEEP=1 keeps them so a repeat run builds incrementally.
Every run also deletes other checkouts' sets idle for seven days (kept, or left
by a killed run) unless a triage holds their lock. A revision whose tree matches
one already stressed is not run again. Each run's output and a report
(report.md, report.json) are kept under GATE_CACHE_DIR/flake-triage/runs/<id>/
for seven days.

With a postgres FEATURES, each stress run gets its own throwaway Postgres
(PG=1) unless PG or INTENT_STORE_TEST_PG_URL is set: without a database the
Postgres tests skip, and every revision would report no failures.

Exit status: 0 with a verdict, 1 when the main or merged stress run did not
complete or its load or stalls did not hold (the verdict is then
inconclusive), 2 on a usage or setup error.
"""

from __future__ import annotations

import argparse
import contextlib
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import fcntl
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
import time
import uuid

if __package__:
    from .nextest_stress import ANSI_RE, PASS_STATUSES
    from . import required_features
    from . import scratch_postgres
else:
    from nextest_stress import ANSI_RE, PASS_STATUSES
    import required_features
    import scratch_postgres

LABEL = "[flake-triage]"
FAILS_ON_MAIN = "fails on main"
CAUSED_BY_PR = "caused by this PR"
INCONCLUSIVE = "inconclusive"
# A test the filter selected that never failed anywhere: it takes no part in the verdict.
NO_FAILURES = "no failures"
ALPHA = 0.05
ROLES = ("main", "merged", "pr")
# make test-stress knobs passed through unchanged; make test-stress validates the rest.
STRESS_ARGS = ("COUNT", "LOAD", "LOAD_CPUS", "LOAD_CORES", "STALL", "STALL_MS", "STALL_EVERY_MS",
               "MAX_FAILS", "MAX_MINUTES", "NICE", "LOAD_IO_MBPS", "PG", "FEATURES", "HERMETIC", "TEST_THREADS", "BUILD_JOBS")
MAX_AGE_SECONDS = 7 * 24 * 60 * 60
DEFAULT_REPO = "intent-hq/intentd"
OVERLAP_PR_LIMIT = "100"
OVERLAP_MERGED_HOURS = 48
OVERLAP_GH_TIMEOUT = 30
OVERLAP_PR_FIELDS = "number,title,url,state,isDraft,headRefName,isCrossRepository,mergedAt,files"
# The stress run has its own session, so these reach only this script, which then stops it.
STOP_SIGNALS = (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)

RUN_URL_RE = re.compile(
    r"^https://github\.com/(?P<repo>[\w.-]+/[\w.-]+)/actions/runs/(?P<run>\d+)"
    r"(?:/attempts/(?P<attempt>\d+))?(?:/job/(?P<job>\d+))?(?:/attempts/(?P<attempt2>\d+))?/?(?:[?#].*)?$")
QUEUE_BRANCH_RE = re.compile(r"^gh-readonly-queue/.+/pr-(?P<pr>\d+)-(?P<base>[0-9a-f]{7,})$")
# `gh run view --log-failed` prefixes every line with "<job>\t<step>\t<timestamp> ".
LOG_PREFIX_RE = re.compile(r"^(?P<job>[^\t\n]*)\t[^\t\n]*\t\d{4}-\d\d-\d\dT[\d:.]+Z ?")
# ...and prints each color code's escape byte as the text "^[".
LOG_COLOR_RE = re.compile(r"(?:\x1b|\^\[)\[[0-9;?]*[A-Za-z]")
# A nextest status line: "  TRY 2 FAIL [   2.063s] (12042/18563) intentd::bin/intentd mod::test".
STATUS_RE = re.compile(
    r"^\s*(?P<retry>TRY \d+ )?(?P<status>[A-Z][A-Z0-9 +-]*?)\s+\[[^\]]*\]\s+(?:\[[^\]]*\]\s+)?(?:\([^)]*\)\s+)?"
    r"(?P<binary>\S+)\s+(?P<test>\S+)\s*$")
# nextest 0.9.151 prints a long word for a test's only try (status_str) and a
# short one after "TRY n " (short_status_str): TIMEOUT and TMT, FAIL + LEAK and FL+LK.
FAIL_STATUSES = {"FAIL", "FAIL + LEAK", "FL+LK", "LEAK-FAIL", "LKFAIL", "TIMEOUT", "TMT", "ABORT", "XFAIL"}
# A signal is "SIG<name>", or the bare name after "TRY n "; one nextest has no
# name for is "ABORT SIG <number>", or "SIG <number>" after "TRY n ".
RETRY_SIGNALS = {"HUP", "INT", "QUIT", "ILL", "TRAP", "ABRT", "FPE", "KILL", "SEGV", "PIPE", "ALRM", "TERM"}
# `cargo test` (the transfer contract script) prints the test binary's own
# report, then names the binary in a rerun hint. nextest prints the same report
# for each failed try, but never the hint.
LIBTEST_START_RE = re.compile(r"^running \d+ tests?$")
# Cargo names each test binary before it runs it, with or without a libtest report to follow.
CARGO_RUNNING_RE = re.compile(r"^\s+Running \S.* \(.+\)$")
LIBTEST_FAILED_RE = re.compile(r"^test (?P<test>\S+)(?: - should panic)? \.\.\. FAILED$")
LIBTEST_LISTED_RE = re.compile(r"^ {4}(?P<test>\S+)$")
CARGO_RERUN_RE = re.compile(
    r"^error: test failed, to rerun pass `-p (?P<package>\S+) --(?P<kind>lib|bin|test|example|bench)(?: (?P<target>\S+))?`$")
RECORD_RE = re.compile(r"^\[test-stress\] record: (?P<path>.+?)\s*$")


class TriageError(Exception):
    """A usage or setup error: nothing was stressed."""


def say(message: str) -> None:
    print(f"{LABEL} {message}", flush=True)


# --- inputs -----------------------------------------------------------------

def parse_run_url(url: str) -> tuple[str | None, str, str | None, str | None]:
    """(repo, run id, job id, attempt) of a GitHub Actions run URL or bare run id."""
    url = url.strip()
    if url.isdigit():
        return None, url, None, None
    match = RUN_URL_RE.match(url)
    if not match:
        raise TriageError(f"RUN={url!r} is not a GitHub Actions run URL "
                          "(https://github.com/<owner>/<repo>/actions/runs/<id>[/job/<id>])")
    return match["repo"], match["run"], match["job"], match["attempt"] or match["attempt2"]


def queue_pr(head_branch: str) -> int | None:
    match = QUEUE_BRANCH_RE.match(head_branch or "")
    return int(match["pr"]) if match else None


def queue_base(head_branch: str) -> str | None:
    """The commit a merge-queue entry was built on (main, or the entry queued ahead of it)."""
    match = QUEUE_BRANCH_RE.match(head_branch or "")
    return match["base"] if match else None


def failing_tests(log: str) -> list[tuple[str, str]]:
    """(binary id, test) of every test whose last status in some job's log is a failure, in first-seen order.

    --log-failed joins the logs of every failed job, so a pass in one job must not hide a failure in another.
    A `cargo test` failure counts once Cargo's rerun hint names its binary; nextest has no retry for it to pass.
    """
    last: dict[tuple[str, str, str, str], bool] = {}
    # Per job: the tests the test binary now reporting has failed, and whether its failures list is open.
    reports: dict[str, tuple[list[str], bool]] = {}
    for raw in log.splitlines():
        prefix = LOG_PREFIX_RE.match(raw)
        job = prefix["job"] if prefix else ""
        line = LOG_COLOR_RE.sub("", raw[prefix.end():] if prefix else raw).replace("\r", "")
        match = STATUS_RE.match(line)
        if match:
            status = match["status"]
            if status in PASS_STATUSES:
                last[(job, "nextest", match["binary"], match["test"])] = False
            elif (status in FAIL_STATUSES or status.startswith(("SIG", "ABORT SIG "))
                  or (match["retry"] and status in RETRY_SIGNALS)):
                last[(job, "nextest", match["binary"], match["test"])] = True
            continue
        failed, listing = reports.get(job, ([], False))
        rerun = CARGO_RERUN_RE.match(line)
        if LIBTEST_START_RE.match(line) or CARGO_RUNNING_RE.match(line):
            reports[job] = ([], False)
        elif rerun:
            binary = rerun["package"] if rerun["kind"] == "lib" else (
                f"{rerun['package']}::{rerun['target']}" if rerun["kind"] == "test"
                else f"{rerun['package']}::{rerun['kind']}/{rerun['target']}")
            for test in failed:
                last[(job, "cargo", binary, test)] = True
            reports[job] = ([], False)
        elif line == "failures:":
            reports[job] = (failed, True)
        else:
            named = LIBTEST_FAILED_RE.match(line) or (listing and LIBTEST_LISTED_RE.match(line))
            if named and named["test"] not in failed:
                failed.append(named["test"])
            # The failures list ends at the first line that is neither blank nor a name.
            reports[job] = (failed, listing and (bool(named) or not line.strip()))
    return list(dict.fromkeys(key[2:] for key, failed in last.items() if failed))


# A test needs its crate's postgres feature to build when its file, its
# module or its function sits behind #[cfg(... feature = "postgres" ...)];
# mixed binaries such as intentd-server::status_extras hold both kinds.
POSTGRES_CFG = re.compile(r'feature\s*=\s*"postgres"')
FILE_GATE = re.compile(r'^#!\[cfg\([^\n]*feature\s*=\s*"postgres"', re.MULTILINE)


def gated_item(lines: list[str], name: str) -> bool:
    decl = re.compile(rf"^\s*(?:pub(?:\([^)]*\))?\s+)?(?:mod|(?:async\s+)?fn)\s+{re.escape(name)}\b")
    for index, line in enumerate(lines):
        if not decl.match(line):
            continue
        above = index - 1
        while above >= 0 and lines[above].strip().startswith(("#[", "///", "//")):
            if lines[above].strip().startswith("#[") and POSTGRES_CFG.search(lines[above]):
                return True
            above -= 1
    return False


def postgres_gated(intentd: Path, binary: str, test: str) -> bool:
    crate, _, target = binary.partition("::")
    if target.startswith("bin/"):
        return False
    if target:
        candidates = (intentd / "crates" / crate / "tests" / f"{target}.rs",
                      intentd / "crates" / crate / "tests" / target / "main.rs")
    else:
        candidates = (intentd / "crates" / crate / "src" / "lib.rs",)
    source = next((path for path in candidates if path.is_file()), None)
    if source is None:
        return False
    text = source.read_text(encoding="utf-8", errors="replace")
    if target and FILE_GATE.search(text):
        return True
    lines = text.splitlines()
    segments = test.split("::")
    # A lib's deeper modules live in other files; its root names only the first.
    return any(gated_item(lines, name) for name in (segments if target else segments[:1]))


def postgres_features(intentd: Path, tests: list[tuple[str, str]]) -> list[str]:
    """The postgres features the failing tests need to build at all."""
    features: list[str] = []
    for binary, test in tests:
        feature = binary.partition("::")[0] + "/postgres"
        if feature not in features and postgres_gated(intentd, binary, test):
            features.append(feature)
    return features


def required_test_features(intentd: Path, tests: list[tuple[str, str]]) -> list[str]:
    """Cargo features the failing tests need: Cargo required-features plus postgres #[cfg] gates."""
    features = required_features.features_for_binaries(intentd, tests)
    for feature in postgres_features(intentd, tests):
        if feature not in features:
            features.append(feature)
    return features


def filterset_for(tests: list[tuple[str, str]]) -> str:
    return " | ".join(f"(binary_id(={binary}) & test(={test}))" for binary, test in tests)


INCLUDE_RE = re.compile(r'\binclude!\s*\(\s*"([^"]+)"\s*\)')


def _strip_line_comments(text: str) -> str:
    return re.sub(r"//[^\n]*", "", text)


def _has_inline_module(code: str, module: str) -> bool:
    return bool(re.search(rf"\bmod\s+{re.escape(module)}\s*\{{", code))


def _contains_ident(code: str, name: str) -> bool:
    return bool(name) and bool(re.search(rf"\b{re.escape(name)}\b", code))


def _path_attr(text: str, module: str) -> str | None:
    pattern = re.compile(
        r'#\[\s*path\s*=\s*"([^"]+)"\s*\]\s*(?:(?:#\[[^\n]*\]|//[^\n]*)\s*)*'
        rf"(?:pub(?:\([^)]*\))?\s+)?mod\s+{re.escape(module)}\s*;"
    )
    match = pattern.search(text)
    return match.group(1) if match else None


def _target_roots(intentd: Path, binary: str) -> list[Path]:
    crate, _, target = binary.partition("::")
    crate_dir = intentd / "crates" / crate
    if not target:
        return [crate_dir / "src" / "lib.rs"]
    if target.startswith("bin/"):
        name = target[4:]
        return [crate_dir / "src" / "bin" / f"{name}.rs",
                crate_dir / "src" / "bin" / name / "main.rs",
                crate_dir / "src" / "main.rs"]
    if target.startswith("example/"):
        name = target[8:]
        return [crate_dir / "examples" / f"{name}.rs",
                crate_dir / "examples" / name / "main.rs"]
    if target.startswith("bench/"):
        name = target[6:]
        return [crate_dir / "benches" / f"{name}.rs",
                crate_dir / "benches" / name / "main.rs"]
    return [crate_dir / "tests" / f"{target}.rs",
            crate_dir / "tests" / target / "main.rs"]


def test_source_file(intentd: Path, binary: str, test: str) -> str | None:
    """Repo-relative POSIX path of the Rust source file defining `binary` `test`, or None."""
    root = intentd.resolve()
    current = next((path for path in _target_roots(intentd, binary) if path.is_file()), None)
    if current is None:
        return None
    is_root = True
    inline: list[str] = []

    def within_repo(path: Path) -> Path | None:
        try:
            resolved = path.resolve()
        except OSError:
            return None
        return resolved if resolved.is_file() and resolved.is_relative_to(root) else None

    parts = test.split("::")
    module_segs, test_fn = parts[:-1], parts[-1]
    for seg in module_segs:
        text = current.read_text(encoding="utf-8", errors="replace")
        code = _strip_line_comments(text)
        if is_root or current.name == "mod.rs":
            base_dirs = [current.parent]
            if is_root and current.stem not in ("lib", "main"):
                base_dirs.append(current.parent / current.stem)
        else:
            base_dirs = [current.parent / current.stem]
        search_dirs = [base.joinpath(*inline) for base in base_dirs]
        nxt = None
        rel = _path_attr(text, seg)
        if rel:
            for directory in [current.parent, *search_dirs]:
                nxt = within_repo(directory / rel)
                if nxt is not None:
                    break
        if nxt is None:
            for directory in search_dirs:
                for candidate in (directory / f"{seg}.rs", directory / seg / "mod.rs"):
                    nxt = within_repo(candidate)
                    if nxt is not None:
                        break
                if nxt is not None:
                    break
        if nxt is None:
            if not _has_inline_module(code, seg):
                return None
            inline.append(seg)
        else:
            current = nxt
            is_root = False
            inline = []

    resolved = within_repo(current)
    if resolved is None:
        return None
    code = _strip_line_comments(resolved.read_text(encoding="utf-8", errors="replace"))
    if _contains_ident(code, test_fn):
        return resolved.relative_to(root).as_posix()
    for rel in INCLUDE_RE.findall(code):
        included = within_repo(resolved.parent / rel)
        if included is None:
            continue
        inc_code = _strip_line_comments(included.read_text(encoding="utf-8", errors="replace"))
        if _contains_ident(inc_code, test_fn):
            return included.relative_to(root).as_posix()
    return None


def test_source_files(roots: list[Path], tests: list[tuple[str, str]]) -> list[str]:
    """Unique repo-relative source files for `tests`, collecting verified locations across `roots`."""
    existing_roots = [root for root in roots if root.is_dir()]
    found: list[str] = []
    for binary, test in tests:
        for root in existing_roots:
            path = test_source_file(root, binary, test)
            if path and path not in found:
                found.append(path)
    return found


def failing_test_pairs(
    tests: list[dict], names: list[str], run_tests: list[tuple[str, str]]
) -> list[tuple[str, str]]:
    """(binary, test) pairs for failing tests, falling back to selected tests when none failed."""
    known = set(names)
    pairs: list[tuple[str, str]] = []
    for test in tests:
        name = test["test"]
        if test["verdict"] != NO_FAILURES and name in known and " " in name:
            pair = tuple(name.split(" ", 1))
            if pair not in pairs:
                pairs.append(pair)
    for pair in run_tests:
        if pair not in pairs:
            pairs.append(pair)
    if not pairs:
        for name in names:
            if " " in name:
                pair = tuple(name.split(" ", 1))
                if pair not in pairs:
                    pairs.append(pair)
    return pairs


def parse_iso_utc(value: str) -> datetime | None:
    text = (value or "").strip()
    if not text:
        return None
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _sanitize_title(title: str) -> str:
    return re.sub(r"[\x00-\x1f\x7f]+", " ", title or "").strip()


def match_overlapping_prs(
    rows: list[dict],
    target_files: set[str],
    *,
    cutoff: datetime,
    own_pr: int | None = None,
    own_branch: str | None = None,
) -> list[dict]:
    """Filter PR rows to open and recently merged PRs touching `target_files`."""
    by_number: dict[int, dict] = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        number = row.get("number")
        if not isinstance(number, int) or isinstance(number, bool):
            continue
        if own_pr is not None and number == own_pr:
            continue
        raw_state = str(row.get("state") or "").upper()
        if raw_state == "OPEN":
            state = "open"
        elif raw_state == "MERGED":
            state = "merged"
        else:
            continue
        if (state == "open" and own_branch and row.get("headRefName") == own_branch
                and not row.get("isCrossRepository")):
            continue
        merged_at_raw = row.get("mergedAt") if state == "merged" else None
        if state == "merged":
            merged_at = parse_iso_utc(str(merged_at_raw or ""))
            if merged_at is None or merged_at < cutoff:
                continue
            merged_at_str: str | None = merged_at.strftime("%Y-%m-%dT%H:%M:%SZ")
        else:
            merged_at_str = None
        files = row.get("files")
        paths = {item["path"] for item in files if isinstance(item, dict) and isinstance(item.get("path"), str)} \
            if isinstance(files, list) else set()
        shared = sorted(target_files & paths)
        if not shared:
            continue
        entry = {
            "number": number,
            "title": _sanitize_title(str(row.get("title") or "")),
            "url": str(row.get("url") or "").strip(),
            "state": state,
            "is_draft": bool(row.get("isDraft")) if state == "open" else False,
            "merged_at": merged_at_str,
            "files": shared,
        }
        existing = by_number.get(number)
        if existing is None or (existing["state"] == "open" and state == "merged"):
            by_number[number] = entry
    return sorted(by_number.values(), key=lambda pr: (0 if pr["state"] == "open" else 1, -pr["number"]))


def _gh_pr_list(repo: str, extra_args: list[str]) -> tuple[list[dict] | None, str | None]:
    command = ["gh", "pr", "list", "--repo", repo, *extra_args,
               "--limit", OVERLAP_PR_LIMIT, "--json", OVERLAP_PR_FIELDS]
    try:
        result = subprocess.run(command, capture_output=True, text=True, timeout=OVERLAP_GH_TIMEOUT)
    except FileNotFoundError:
        return None, "gh CLI not found"
    except subprocess.TimeoutExpired:
        return None, f"gh pr list timed out after {OVERLAP_GH_TIMEOUT}s"
    except OSError as error:
        return None, str(error)
    if result.returncode != 0:
        detail = (result.stderr.strip() or result.stdout.strip() or f"gh exited {result.returncode}").splitlines()[0]
        return None, detail
    try:
        rows = json.loads(result.stdout)
    except ValueError:
        return None, "unexpected JSON from gh pr list"
    if not isinstance(rows, list):
        return None, "unexpected JSON from gh pr list"
    return rows, None


def find_overlapping_prs(
    repo: str,
    target_files: list[str],
    *,
    own_pr: int | None = None,
    own_branch: str | None = None,
    now: datetime | None = None,
) -> tuple[list[dict] | None, str | None]:
    """Read-only, fail-soft GitHub check for open and recently merged PRs touching `target_files`."""
    if not target_files:
        return [], None
    current_time = now or datetime.now(timezone.utc)
    cutoff = current_time - timedelta(hours=OVERLAP_MERGED_HOURS)
    cutoff_iso = cutoff.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    open_rows, error = _gh_pr_list(repo, ["--state", "open"])
    if error is not None:
        return None, f"could not check overlapping PRs on GitHub ({error})"
    merged_rows, merged_error = _gh_pr_list(repo, ["--state", "merged", "--search", f"merged:>={cutoff_iso}"])
    warning = f"could not check recently merged PRs on GitHub ({merged_error})" if merged_error is not None else None
    rows = [*(open_rows or []), *(merged_rows or [])]
    overlaps = match_overlapping_prs(rows, set(target_files), cutoff=cutoff, own_pr=own_pr, own_branch=own_branch)
    return overlaps, warning


def format_overlapping_prs(overlaps: list[dict]) -> list[str]:
    lines: list[str] = []
    for pr in overlaps:
        ref = f"[#{pr['number']}]({pr['url']})" if pr["url"] else f"#{pr['number']}"
        if pr["state"] == "open":
            label = "open, draft" if pr.get("is_draft") else "open"
        else:
            label = f"merged {pr['merged_at']}" if pr.get("merged_at") else "merged"
        files = ", ".join(f"`{path}`" for path in pr["files"])
        lines.append(f"- {ref} ({label}): {pr['title']} — {files}")
    return lines


def gh(*args: str) -> str:
    try:
        result = subprocess.run(["gh", *args], capture_output=True, text=True, timeout=300)
    except FileNotFoundError:
        raise TriageError("RUN= needs the gh CLI (run make bootstrap-dev-host, then gh auth login)") from None
    if result.returncode != 0:
        raise TriageError(f"gh {' '.join(args)} failed: {result.stderr.strip() or result.stdout.strip()}")
    return result.stdout


def read_run(url: str) -> tuple[str, dict, list[tuple[str, str]]]:
    """Repo, run metadata and the failing tests of a run."""
    repo, run, job, attempt = parse_run_url(url)
    repo = repo or DEFAULT_REPO
    if repo.rsplit("/", 1)[-1] != "intentd":
        raise TriageError(f"RUN is a {repo} run, but make flake-triage stresses intentd tests")
    meta = json.loads(gh("run", "view", run, "--repo", repo, "--json", "headBranch,event,headSha,url",
                         *(["--attempt", attempt] if attempt else [])))
    if job:
        log = gh("run", "view", "--job", job, "--repo", repo, "--log-failed")
    else:
        log = gh("run", "view", run, "--repo", repo, "--log-failed", *(["--attempt", attempt] if attempt else []))
    return repo, meta, failing_tests(log)


# --- statistics and verdict -----------------------------------------------

def p_worse(failed: int, runs: int, base_failed: int, base_runs: int) -> float:
    """One-sided Fisher exact p-value that `failed/runs` fails more often than `base_failed/base_runs`."""
    total, failures = runs + base_runs, failed + base_failed
    if failures == 0 or runs == 0 or base_runs == 0:
        return 1.0
    hits = sum(math.comb(failures, k) * math.comb(total - failures, runs - k)
               for k in range(failed, min(failures, runs) + 1))
    return hits / math.comb(total, runs)


@dataclass
class Cell:
    """One test on one revision: state is ran, absent, conflict, error or invalid."""
    state: str
    runs: int = 0
    failed: int = 0
    detail: str = ""

    def text(self) -> str:
        if self.state == "ran":
            return f"{self.failed}/{self.runs}"
        return {"absent": "not present", "conflict": "merge conflict"}.get(self.state, self.state)


def significantly_worse(cell: Cell, base: Cell) -> bool:
    return (cell.failed * base.runs > base.failed * cell.runs
            and p_worse(cell.failed, cell.runs, base.failed, base.runs) < ALPHA)


def verdict(main: Cell, merged: Cell, pr: Cell) -> tuple[str, list[str]]:
    notes: list[str] = []
    treated, name = merged, "merged"
    if merged.state == "conflict":
        notes.append("the PR does not merge cleanly onto main, so the PR head stands in for the merged tree")
        treated, name = pr, "PR head"
    if main.state in ("error", "invalid"):
        return INCONCLUSIVE, notes + [f"the main run did not complete ({main.detail or main.state})"]
    if treated.state != "ran" and treated.state != "absent":
        return INCONCLUSIVE, notes + [f"the {name} run did not complete ({treated.detail or treated.state})"]
    if treated.state == "absent":
        return INCONCLUSIVE, notes + [f"the test is not in the {name} tree"]
    rate = f"{treated.failed}/{treated.runs}"
    if main.state == "absent":
        if treated.failed:
            return CAUSED_BY_PR, notes + [f"the test is not on main and fails {rate} with this PR"]
        return INCONCLUSIVE, notes + ["the test is not on main and never failed with this PR"]
    pr_ran = treated is merged and pr.state == "ran"
    if significantly_worse(treated, main):
        result = CAUSED_BY_PR
        if main.failed:
            notes.append(f"main also fails {main.failed}/{main.runs}, but this PR makes it worse ({rate})")
        if pr_ran and not significantly_worse(pr, main):
            notes.append(f"it fails only once merged with main ({rate}; PR alone {pr.failed}/{pr.runs}): "
                         "the PR interacts with a newer main change, so update the branch to reproduce it")
    elif main.failed:
        result = FAILS_ON_MAIN
    elif treated.failed:
        result = INCONCLUSIVE
        notes.append(f"{rate} with the PR against 0/{main.runs} on main is too few failures to tell; raise COUNT")
    else:
        result = INCONCLUSIVE
        notes.append("no revision failed; raise COUNT or try LOAD=1 or STALL=1")
    if result != CAUSED_BY_PR and pr_ran and pr.failed and not merged.failed:
        notes.append(f"it fails on the PR branch alone ({pr.failed}/{pr.runs}) but not merged with main: "
                     "main may already have the fix, so update the branch")
    return result, notes


def overall(verdicts: list[str]) -> str:
    if CAUSED_BY_PR in verdicts:
        return CAUSED_BY_PR
    if verdicts and all(v == FAILS_ON_MAIN for v in verdicts):
        return FAILS_ON_MAIN
    return INCONCLUSIVE


# --- git ---------------------------------------------------------------------

def git(cwd: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess:
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GIT_MERGE_AUTOEDIT": "no"}
    result = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, env=env)
    if check and result.returncode != 0:
        raise TriageError(f"git {' '.join(args)} failed in {cwd}: {result.stderr.strip()}")
    return result


def rev_parse(cwd: Path, ref: str) -> str | None:
    result = git(cwd, "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}", check=False)
    return result.stdout.strip() if result.returncode == 0 else None


def fetch(src: Path, remote: str, refspec: str) -> bool:
    return git(src, "fetch", "--quiet", "--no-tags", remote, refspec, check=False).returncode == 0


def resolve_base(src: Path, remote: str, base: str) -> tuple[str, str]:
    base = base or f"{remote}/main"
    if base.startswith(f"{remote}/"):
        branch = base[len(remote) + 1:]
        if not fetch(src, remote, f"+refs/heads/{branch}:refs/remotes/{base}"):
            say(f"WARNING: could not fetch {base}; using the local copy")
    commit = rev_parse(src, base)
    if commit is None and fetch(src, remote, base):
        commit = rev_parse(src, "FETCH_HEAD")
    if commit is None:
        raise TriageError(f"BASE={base} is not a commit in {src} or on {remote}")
    return commit, "BASE" if commit.startswith(base.lower()) else base


def resolve_queue_commit(src: Path, remote: str, sha: str) -> str | None:
    """The merge-queue commit a run tested; its branch is usually deleted, so fetch it by SHA."""
    commit = rev_parse(src, sha)
    if commit is None and fetch(src, remote, f"+{sha}:refs/flake-triage/queue"):
        commit = rev_parse(src, "refs/flake-triage/queue")
    return commit


def resolve_pr(src: Path, remote: str, pr: int) -> str:
    ref = f"refs/flake-triage/pr-{pr}"
    if not fetch(src, remote, f"+refs/pull/{pr}/head:{ref}"):
        raise TriageError(f"could not fetch PR #{pr}'s head (refs/pull/{pr}/head) from {remote}")
    return rev_parse(src, ref)


def resolve_branch(src: Path, remote: str, branch: str) -> str:
    ref = "refs/flake-triage/branch"
    if fetch(src, remote, f"+refs/heads/{branch}:{ref}"):
        return rev_parse(src, ref)
    commit = rev_parse(src, branch)
    if commit is None:
        raise TriageError(f"BRANCH={branch} is neither on {remote} nor a local ref in {src}")
    say(f"WARNING: {branch} is not on {remote}; using the local ref")
    return commit


def worktree_root(cache_dir: Path, src: Path) -> Path:
    owner = hashlib.sha256(os.fsencode(src.resolve())).hexdigest()[:16]
    return cache_dir / "flake-triage" / "worktrees" / owner


def common_dir(path: Path) -> str | None:
    result = git(path, "rev-parse", "--path-format=absolute", "--git-common-dir", check=False)
    return result.stdout.strip() if result.returncode == 0 else None


def checkout(src: Path, path: Path, commit: str) -> None:
    """Detach `path` at `commit`, reusing an earlier worktree (and its ignored build outputs) when it is ours."""
    if (path / ".git").exists() and common_dir(path) == common_dir(src):
        git(path, "merge", "--abort", check=False)
        git(path, "reset", "--quiet", "--hard")
        git(path, "clean", "--quiet", "-fd")
        git(path, "checkout", "--quiet", "--detach", "--force", commit)
        return
    if path.exists():
        shutil.rmtree(path)
    git(src, "worktree", "prune")
    path.parent.mkdir(parents=True, exist_ok=True)
    git(src, "worktree", "add", "--quiet", "--detach", "--force", str(path), commit)


def merge(path: Path, head: str) -> bool:
    result = git(path, "-c", "user.name=flake-triage", "-c", "user.email=flake-triage@localhost",
                 "-c", "commit.gpgsign=false", "-c", "core.hooksPath=/dev/null",
                 "merge", "--quiet", "--no-ff", "--no-edit", "-m", "flake-triage: merge the PR head into main",
                 head, check=False)
    if result.returncode != 0:
        git(path, "merge", "--abort", check=False)
        return False
    return True


@contextlib.contextmanager
def triage_lock(root: Path):
    root.mkdir(parents=True, exist_ok=True)
    with open(root / "lock", "w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise TriageError(f"another make flake-triage is using {root}; wait for it to finish") from None
        yield


@contextlib.contextmanager
def shielded():
    """Hold off a repeated Ctrl-C or kill until a stop or cleanup has finished."""
    previous = {sig: signal.signal(sig, signal.SIG_IGN) for sig in STOP_SIGNALS}
    try:
        yield
    finally:
        for sig, handler in previous.items():
            signal.signal(sig, handler)


def remove_worktrees(root: Path, owner: str | None = None) -> None:
    """Delete a set's worktrees and their build outputs; the caller holds its lock."""
    owners = {common_dir(root / role) for role in ROLES if (root / role / ".git").exists()} | {owner}
    for entry in root.iterdir():
        if entry.name != "lock":
            if entry.is_dir() and not entry.is_symlink():
                shutil.rmtree(entry, ignore_errors=True)
            else:
                entry.unlink(missing_ok=True)
    for owner in owners - {None}:
        subprocess.run(["git", "--git-dir", owner, "worktree", "prune"], capture_output=True)


def sweep_idle(worktrees: Path, own: Path) -> None:
    """Delete other checkouts' sets that no triage holds and none used for MAX_AGE_SECONDS."""
    if not worktrees.is_dir():
        return
    cutoff = time.time() - MAX_AGE_SECONDS
    for root in worktrees.iterdir():
        if root == own or not root.is_dir() or root.is_symlink():
            continue
        stamp = root / "lock" if (root / "lock").exists() else root
        with contextlib.suppress(OSError):
            if stamp.stat().st_mtime >= cutoff or all(entry.name == "lock" for entry in root.iterdir()):
                continue
            # The lock file stays: deleting it would let a triage starting now lock a different inode.
            with open(root / "lock", "a") as lock:
                try:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    continue
                remove_worktrees(root)
            say(f"deleted idle worktrees {root}")


# --- stress runs ---------------------------------------------------------------

@dataclass
class Revision:
    role: str
    commit: str
    describe: str
    tree: str = ""
    state: str = "pending"
    detail: str = ""
    record: str = ""
    summary: dict | None = None
    same_as: str = ""

    def cell(self, test: str) -> Cell:
        if self.state != "ran":
            return Cell(self.state, detail=self.detail)
        entry = (self.summary or {}).get("by_test", {}).get(test)
        return Cell("ran", entry["runs"], entry["failed"]) if entry else Cell("absent")

    def result(self) -> str:
        if self.same_as:
            prefix = f"same tree as {self.same_as}: "
        else:
            prefix = ""
        if self.state == "ran":
            summary = self.summary or {}
            text = f"{summary.get('failed_iterations', 0)}/{summary.get('iterations', 0)} iterations failed"
        elif self.state == "absent":
            text = "the filter selects no test"
        elif self.state == "conflict":
            text = "the PR does not merge cleanly onto main"
        else:
            text = f"did not complete ({self.detail})"
        return prefix + text

    def failures(self) -> str:
        failures = (self.summary or {}).get("failures") or {}
        top = list(failures.items())[:3]
        return ", ".join(f"{where} ×{count}" for where, count in top)


def child_env() -> dict[str, str]:
    # A clean top-level make: the outer make's command-line variables must not reach it.
    return {k: v for k, v in os.environ.items() if k not in {"MAKEFLAGS", "MFLAGS", "MAKELEVEL", "MAKEOVERRIDES"}}


def stop(process: subprocess.Popen) -> None:
    """Stop the stress run's whole process group: TERM, a grace period, then KILL for any straggler."""
    with shielded():
        with contextlib.suppress(ProcessLookupError):
            os.killpg(process.pid, signal.SIGTERM)
        with contextlib.suppress(subprocess.TimeoutExpired):
            process.wait(timeout=30)
        with contextlib.suppress(ProcessLookupError):
            os.killpg(process.pid, signal.SIGKILL)
        process.wait()


def stress(revision: Revision, path: Path, args, stress_args: list[str], run_dir: Path) -> None:
    # The verdicts compare per-test rates over fixed sample sizes, so no early stop unless asked:
    # MAX_FAILS counts every test's failures and would cut the run short for one noisy test.
    named = {item.partition("=")[0] for item in stress_args}
    fixed = [f"{name}={value}" for name, value in (("MAX_FAILS", "all"), ("MAX_MINUTES", "0")) if name not in named]
    command = ["make", "-C", str(args.repo_root), "--no-print-directory", "test-stress",
               f"INTENTD_DIR={path}", f"E={args.filterset}", f"GATE_CACHE_DIR={args.cache_dir}", *stress_args,
               *fixed]
    record = None
    with open(run_dir / f"{revision.role}.log", "w", encoding="utf-8") as log:
        # A stop signal during Popen would leave a build nothing stops: hold it until `process` exists.
        # Restoring the handlers is inside the try that stops it: a signal landing right after the
        # restore, before the try, would leave the build running (it ejected intent-hq/intent#11791).
        # Once it does, hold passes signals on, so one left installed by a signal that cut the restore short
        # does not swallow the next.
        pending: list[int] = []
        process = None
        previous: dict = {}

        def hold(signum, frame):
            if process is None:
                pending.append(signum)
            elif callable(previous[signum]):
                previous[signum](signum, frame)
            elif previous[signum] != signal.SIG_IGN:
                signal.signal(signum, signal.SIG_DFL)
                signal.raise_signal(signum)

        previous.update({sig: signal.signal(sig, hold) for sig in STOP_SIGNALS})
        try:
            try:
                process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                           errors="replace", env=child_env(), start_new_session=True)
            finally:
                for sig, handler in previous.items():
                    signal.signal(sig, handler)
            if pending:
                signal.raise_signal(pending[0])
            for line in process.stdout:
                sys.stdout.write(line)
                sys.stdout.flush()
                log.write(line)
                match = RECORD_RE.match(ANSI_RE.sub("", line))
                if match:
                    record = match["path"]
        except BaseException:
            # Stop the whole build before the worktrees it writes to are deleted.
            if process is not None:
                stop(process)
            raise
        code = process.wait()
    summary = None
    if record:
        with contextlib.suppress(OSError, ValueError):
            summary = json.loads((Path(record) / "summary.json").read_text(encoding="utf-8"))
    revision.record = record or str(run_dir / f"{revision.role}.log")
    if summary is None:
        revision.state, revision.detail = "error", f"exit {code}, no stress summary; see {run_dir / revision.role}.log"
        return
    revision.summary = summary
    status = summary.get("exit_code")
    failed = any(entry.get("failed") for entry in summary.get("by_test", {}).values())
    # A failed test exits 100 (nextest's code) or 1 (a failure nextest itself exited 0 on), even if
    # the load or stalls did not hold.
    if summary.get("load_failures"):
        invalid = "a load worker stopped early"
    elif summary.get("stall_failures"):
        invalid = "the stall helper stopped early"
    elif summary.get("stall") and summary.get("iterations") and not summary.get("stalls"):
        invalid = "no stall froze a test"
    else:
        invalid = "the load or stalls did not hold" if status == 3 else ""
    if status == 4:
        revision.state = "absent"
    elif invalid:
        revision.state, revision.detail = "invalid", f"INVALID: {invalid}; see {revision.record}"
    elif status == 0 or (status in (1, 100) and failed):
        revision.state = "ran"
    else:
        revision.state, revision.detail = "error", f"exit {status}; see {revision.record}"


# --- report ----------------------------------------------------------------------

def prune(runs_dir: Path) -> None:
    if not runs_dir.is_dir():
        return
    cutoff = time.time() - MAX_AGE_SECONDS
    for entry in runs_dir.iterdir():
        with contextlib.suppress(OSError):
            if entry.is_dir() and entry.stat().st_mtime < cutoff:
                shutil.rmtree(entry)


def markdown(title: str, revisions: dict[str, Revision], tests: list[dict], notes: list[str]) -> str:
    lines = [f"## {title}", "", "| revision | commit | result | failures | record |", "|---|---|---|---|---|"]
    for role in ROLES:
        rev = revisions[role]
        lines.append(f"| {role} | {rev.commit[:10]} {rev.describe} | {rev.result()} | {rev.failures()} | "
                     f"{rev.record} |")
    lines += ["", "| test | main | merged | pr | verdict |", "|---|---|---|---|---|"]
    for test in tests:
        cells = " | ".join(Cell(**test["cells"][role]).text() for role in ROLES)
        lines.append(f"| `{test['test']}` | {cells} | {test['verdict']} |")
    if notes:
        lines.append("")
        lines += [f"- {note}" for note in notes]
    return "\n".join(lines) + "\n"


def database(args) -> None:
    """Give a postgres FEATURES a throwaway database per stress run (PG=1).

    Without one every Postgres test skips and passes on all three revisions,
    so the triage would report no failures anywhere.
    """
    knobs = dict(item.partition("=")[::2] for item in args.stress_arg)
    postgres = "postgres" in knobs.get("FEATURES", "")
    if knobs.get("PG") == "1" and not postgres:
        raise TriageError("PG=1 needs a postgres FEATURES (intent-store/postgres or intentd-server/postgres)")
    if postgres and "PG" not in knobs and not os.environ.get("INTENT_STORE_TEST_PG_URL"):
        args.stress_arg.append("PG=1")
        say("postgres FEATURES: each stress run gets a throwaway Postgres (PG=1; PG=0 opts out)")
    if "PG=1" in args.stress_arg:
        try:
            scratch_postgres.find_bin_dir("flake-triage")
        except scratch_postgres.Failure as failure:
            raise TriageError(f"PG=1: {failure}; or pass PG=0 to triage without a database") from None


def triage(args) -> int:
    for item in args.stress_arg:
        name, _, value = item.partition("=")
        if name not in STRESS_ARGS:
            raise TriageError(f"--stress-arg {name}= is not a make test-stress knob this command passes on "
                              f"({', '.join(STRESS_ARGS)})")
        if name == "COUNT" and not (value.isdigit() and int(value) > 0):
            raise TriageError(f"COUNT must be a positive integer, got {value!r}")
        if name in ("LOAD", "STALL", "PG") and value not in ("0", "1"):
            raise TriageError(f"{name} must be 0 or 1, got {value!r}")
    if args.pr and args.branch:
        raise TriageError("pass PR=<number> or BRANCH=<ref>, not both")
    if args.pr and not args.pr.isdigit():
        raise TriageError(f"PR must be a number, got {args.pr!r}")
    if args.run:
        parse_run_url(args.run)
    elif not args.filterset:
        raise TriageError("make flake-triage needs E='<nextest filterset>' or RUN=<merge_group run URL>")
    elif not (args.pr or args.branch):
        raise TriageError("make flake-triage needs PR=<number> or BRANCH=<ref> for the intentd change")

    repo = DEFAULT_REPO
    queue_head = ""
    run_tests: list[tuple[str, str]] = []
    if args.run:
        repo, meta, run_tests = read_run(args.run)
        head_branch = meta.get("headBranch") or ""
        say(f"run {meta.get('url') or args.run}: {meta.get('event')} on {head_branch}")
        if not (args.pr or args.branch):
            number = queue_pr(head_branch)
            if number is not None:
                args.pr = str(number)
            elif head_branch:
                args.branch = head_branch
            else:
                raise TriageError("the run names no branch; pass PR=<number> or BRANCH=<ref>")
        if not args.filterset:
            if not run_tests:
                raise TriageError("found no failed nextest or cargo test test in the run's failed logs "
                                  "(a build or setup failure?); pass E='<nextest filterset>'")
            say("failing tests: " + ", ".join(f"{binary} {test}" for binary, test in run_tests))
            args.filterset = filterset_for(run_tests)
            features = required_test_features(Path(args.repo_root) / args.intentd_dir, run_tests)
            if features and not any(item.startswith("FEATURES=") for item in args.stress_arg):
                args.stress_arg.append("FEATURES=" + " ".join(features))
                say(f"the failing tests build only with FEATURES={' '.join(features)}; using it")
        # Replay the queue entry itself: its base and the merged commit it tested. An explicit BASE
        # asks for a different main, so the PR is merged onto that instead.
        if not args.base and meta.get("event") == "merge_group" and queue_base(head_branch) and meta.get("headSha"):
            args.base, queue_head = queue_base(head_branch), meta["headSha"]

    if args.filterset and not any(item.startswith("FEATURES=") for item in args.stress_arg):
        inferred, _ = required_features.auto_features_for_filterset(
            Path(args.repo_root) / args.intentd_dir, args.filterset, include_postgres=True
        )
        if inferred:
            args.stress_arg.append("FEATURES=" + " ".join(inferred))
            say(f"the selected tests build only with FEATURES={' '.join(inferred)}; using it")

    database(args)

    repo_root = Path(args.repo_root)
    src = (repo_root / args.intentd_dir).resolve()
    cache_dir = Path(args.cache_dir).expanduser()
    root = worktree_root(cache_dir, src)
    sweep_idle(root.parent, root)
    with triage_lock(root):
        try:
            return run_triage(args, src, root, cache_dir, repo, queue_head, run_tests)
        finally:
            if args.keep_worktrees:
                say(f"kept the worktrees in {root} (KEEP=1)")
            else:
                with shielded():
                    remove_worktrees(root, common_dir(src))


def run_triage(
    args, src: Path, root: Path, cache_dir: Path, repo: str, queue_head: str,
    run_tests: list[tuple[str, str]] | tuple[tuple[str, str], ...] = (),
) -> int:
    base, base_name = resolve_base(src, args.remote, args.base)
    if args.pr:
        target = f"{repo} PR #{args.pr}"
        head = resolve_pr(src, args.remote, int(args.pr))
    else:
        target = f"{repo} {args.branch}"
        head = resolve_branch(src, args.remote, args.branch)
    revisions = {
        "main": Revision("main", base, "the queue base" if queue_head else base_name),
        "merged": Revision("merged", "", "main + the PR head, as the merge queue tests it"),
        "pr": Revision("pr", head, "the PR head"),
    }
    if queue_head:
        queued = resolve_queue_commit(src, args.remote, queue_head)
        if queued:
            revisions["merged"].commit = queued
            revisions["merged"].describe = "the merge-queue commit the run tested"
        else:
            say(f"WARNING: could not fetch the queue commit {queue_head[:10]}; "
                "rebuilding merged as the queue base + the PR head")
    knobs = ", ".join(args.stress_arg) or "make test-stress defaults"
    say(f"{target} against {base_name} {base[:10]} ({knobs}); E={args.filterset}")
    runs_dir = cache_dir / "flake-triage" / "runs"
    prune(runs_dir)
    run_dir = runs_dir / uuid.uuid4().hex
    run_dir.mkdir(parents=True)
    seen: dict[str, Revision] = {}
    remerge = not revisions["merged"].commit
    for role in ROLES:
        rev = revisions[role]
        path = root / role
        if role == "merged" and remerge:
            checkout(src, path, base)
            if not merge(path, head):
                rev.state = "conflict"
                say("merged: the PR does not merge cleanly onto main; skipping it")
                continue
            rev.commit = git(path, "rev-parse", "HEAD").stdout.strip()
        rev.tree = git(src, "rev-parse", f"{rev.commit}^{{tree}}").stdout.strip()
        if rev.tree in seen:
            same = seen[rev.tree]
            rev.same_as, rev.state, rev.detail = same.role, same.state, same.detail
            rev.summary, rev.record = same.summary, same.record
            say(f"{role}: same tree as {same.role}; not stressed again")
            continue
        if not (role == "merged" and remerge):
            checkout(src, path, rev.commit)
        say(f"{role}: stressing {rev.commit[:10]} ({rev.describe}) in {path}")
        stress(rev, path, args, args.stress_arg, run_dir)
        seen[rev.tree] = rev

    names: list[str] = []
    for role in ROLES:
        for name in (revisions[role].summary or {}).get("by_test", {}):
            if name not in names:
                names.append(name)
    tests, notes = [], []
    for name in names or ["(the selected tests)"]:
        cells = {role: revisions[role].cell(name) for role in ROLES}
        healthy = (any(c.state == "ran" for c in cells.values())
                   and all(c.state in ("ran", "absent") and not c.failed for c in cells.values()))
        if healthy:
            result, test_notes = NO_FAILURES, []
        else:
            result, test_notes = verdict(cells["main"], cells["merged"], cells["pr"])
        tests.append({"test": name, "verdict": result, "notes": test_notes,
                      "cells": {role: vars(cell) for role, cell in cells.items()}})
        prefix = f"{name}: " if len(names) > 1 else ""
        notes += [prefix + note for note in test_notes]
    deciding = [test["verdict"] for test in tests if test["verdict"] != NO_FAILURES]
    final = overall(deciding)
    if not deciding:
        notes.append("no revision failed; raise COUNT or try LOAD=1 or STALL=1")
    title = f"Flake triage: {target} vs {base_name} {base[:10]}"
    report = markdown(title, revisions, tests, notes)
    report_data = {
        "verdict": final, "repo": repo, "pr": int(args.pr) if args.pr else None, "branch": args.branch or None,
        "run": args.run or None, "base": base_name, "filterset": args.filterset, "stress_args": args.stress_arg,
        "revisions": {role: {"commit": rev.commit, "tree": rev.tree, "state": rev.state, "detail": rev.detail,
                             "same_as": rev.same_as or None, "record": rev.record, "summary": rev.summary}
                      for role, rev in revisions.items()},
        "tests": tests,
        "test_files": [],
        "overlapping_prs": None,
        "overlapping_prs_warning": None,
    }
    (run_dir / "report.md").write_text(report, encoding="utf-8")
    (run_dir / "report.json").write_text(json.dumps(report_data, indent=2) + "\n", encoding="utf-8")
    print("\n" + report, flush=True)
    say(f"verdict: {final}")

    target_pairs = failing_test_pairs(tests, names, list(run_tests))
    worktree_roots = [root / role for role in ROLES]
    test_files = test_source_files(worktree_roots, target_pairs) or test_source_files([src], target_pairs)
    if test_files:
        overlaps, overlap_warning = find_overlapping_prs(
            repo, test_files, own_pr=int(args.pr) if args.pr else None, own_branch=args.branch or None)
        report_data["test_files"] = test_files
        report_data["overlapping_prs"] = overlaps
        report_data["overlapping_prs_warning"] = overlap_warning
        extra_md: list[str] = []
        if overlap_warning:
            say(f"WARNING: {overlap_warning}")
            extra_md.append(f"- Warning: {overlap_warning}")
        if overlaps:
            say(f"overlapping PRs (open or merged in last {OVERLAP_MERGED_HOURS}h):")
            formatted = format_overlapping_prs(overlaps)
            for line in formatted:
                print(line, flush=True)
            extra_md.extend(formatted)
        elif overlaps is not None and not overlap_warning:
            say(f"overlapping PRs (open or merged in last {OVERLAP_MERGED_HOURS}h): none")
        if extra_md:
            section = f"\n### Overlapping PRs (open or merged in last {OVERLAP_MERGED_HOURS}h)\n\n" + "\n".join(extra_md) + "\n"
            (run_dir / "report.md").write_text(report + section, encoding="utf-8")
        (run_dir / "report.json").write_text(json.dumps(report_data, indent=2) + "\n", encoding="utf-8")

    say(f"report: {run_dir}")
    compared = revisions["pr"] if revisions["merged"].state == "conflict" else revisions["merged"]
    incomplete = any(rev.state in ("error", "invalid") for rev in (revisions["main"], compared))
    return 1 if incomplete else 0


def terminate(signum: int, _frame) -> None:
    # Unwind like Ctrl-C, so the stress run is stopped and the worktrees are deleted.
    raise SystemExit(128 + signum)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n", 1)[0])
    parser.add_argument("--repo-root", required=True)
    parser.add_argument("--intentd-dir", default="packages/intentd")
    parser.add_argument("--cache-dir", required=True)
    parser.add_argument("--remote", default="origin")
    parser.add_argument("--filterset", default="", help="nextest filterset (make E=)")
    parser.add_argument("--pr", default="", help="intentd PR number (make PR=)")
    parser.add_argument("--branch", default="", help="intentd branch or ref (make BRANCH=)")
    parser.add_argument("--run", default="", help="GitHub Actions run URL (make RUN=)")
    parser.add_argument("--base", default="", help="main revision (make BASE=; default a fresh origin/main)")
    parser.add_argument("--keep-worktrees", action="store_true",
                        help="keep the worktrees and their builds for the next run (make KEEP=1)")
    parser.add_argument("--stress-arg", action="append", default=[], metavar="NAME=VALUE",
                        help="make test-stress variable, e.g. COUNT=200")
    args = parser.parse_args(argv)
    for sig in (signal.SIGTERM, signal.SIGHUP):
        signal.signal(sig, terminate)
    try:
        return triage(args)
    except TriageError as error:
        print(f"{LABEL} ERROR: {error}", file=sys.stderr, flush=True)
        return 2
    except KeyboardInterrupt:
        print(f"{LABEL} ERROR: interrupted", file=sys.stderr, flush=True)
        return 130


if __name__ == "__main__":
    sys.exit(main())
