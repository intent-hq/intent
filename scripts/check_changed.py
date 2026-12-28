#!/usr/bin/env python3
"""Run cargo fmt --check, cargo shear --deny-warnings, and cargo clippy (-D warnings) for changed crates and dependents.

    check_changed.py --repo-root DIR --intentd-dir DIR [--base REF]
                     [--build-jobs N] [--compact 0|1] [--dry-run 0|1]

Selects only the crates under crates/ changed since merge-base(HEAD, BASE)
(committed, staged, unstaged, and untracked files), plus all transitive reverse
dependents of crates whose library-affecting files changed. Reverse dependencies
come from packages/intentd's scripts/changed-tests.sh --print-edges, which CI's
check-rdeps-parity.py keeps in sync with cargo metadata.

Exit codes:
  0  nothing to check, DRY_RUN printed the plan, or fmt + shear + clippy passed
  2  usage, git, or changed-tests.sh error
  3  manifest, lockfile, toolchain, cargo/lint config, or build.rs changed
     (caller should fall back to the full `make check`)
  4  cannot resolve BASE (unknown ref or disconnected history)
  *  failing cargo fmt, cargo-shear preflight, cargo shear, or cargo clippy exit code
"""
from __future__ import annotations

import argparse
from collections import deque
import os
from pathlib import Path
import shlex
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import shared_build_dir  # noqa: E402

LABEL = "check-changed"

FALLBACK_ROOT_FILES = frozenset({
    "Cargo.toml",
    "Cargo.lock",
    "rust-toolchain.toml",
    "rustfmt.toml",
    ".rustfmt.toml",
    "clippy.toml",
    ".clippy.toml",
})
FALLBACK_CRATE_FILES = frozenset({"Cargo.toml", "build.rs"})
NON_LIB_TOP_DIRS = frozenset({"tests", "benches", "examples"})

# Mirrors Makefile's `clippy` (repository-test-fixtures) and `clippy-postgres`
# passes so feature-gated code in selected crates is never silently skipped
# (intentd#3672, intentd#3846, intentd#3855, intentd#4501, intentd#4701).
FEATURE_CLIPPY_PASSES: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    ("intentd", "repository-test-fixtures", ("--tests",)),
    ("intent-store", "postgres", ("--all-targets",)),
    ("intentd-server", "postgres", ("--all-targets",)),
    ("intent-services", "nats", ("--no-default-features", "--lib")),
    ("intentd-router", "postgres", ("--all-targets",)),
    ("intent-accounts", "postgres", ("--all-targets",)),
    ("intent-repo-engine", "postgres", ("--all-targets",)),
    ("intentd-repos", "postgres", ("--all-targets",)),
)


def log(message: str) -> None:
    print(f"[{LABEL}] {message}", flush=True)


def die(code: int, message: str) -> int:
    print(f"[{LABEL}] {message}", file=sys.stderr, flush=True)
    return code


def is_truthy(value: str | None) -> bool:
    return bool(value) and value.strip() not in ("", "0")


def is_fallback_path(path: str) -> bool:
    if path in FALLBACK_ROOT_FILES or path.startswith(".cargo/"):
        return True
    parts = path.split("/")
    return len(parts) == 3 and parts[0] == "crates" and parts[2] in FALLBACK_CRATE_FILES


def classify_crate_path(intentd_dir: Path, path: str) -> tuple[str, bool] | None:
    """Return (crate_name, propagates_to_dependents) for a path under crates/<c>/."""
    parts = path.split("/")
    if len(parts) < 3 or parts[0] != "crates":
        return None
    crate = parts[1]
    crate_dir = intentd_dir / "crates" / crate
    if not (crate_dir / "Cargo.toml").is_file():
        return None
    subpath = "/".join(parts[2:])
    if not (crate_dir / "src" / "lib.rs").is_file():
        return crate, False
    if parts[2] in NON_LIB_TOP_DIRS:
        return crate, False
    if subpath == "src/main.rs" or subpath.startswith("src/bin/"):
        return crate, False
    return crate, True


def collect_changed_paths(intentd_dir: Path, base: str) -> tuple[list[str] | None, int]:
    try:
        merge_base = subprocess.run(
            ["git", "-C", str(intentd_dir), "merge-base", "HEAD", base],
            capture_output=True, text=True, stdin=subprocess.DEVNULL, check=False,
        )
    except OSError as error:
        return None, die(2, f"cannot run git: {error}")
    if merge_base.returncode != 0:
        return None, die(
            4, f"cannot resolve BASE '{base}'; run 'git fetch origin main' or set BASE=<ref>"
        )
    base_sha = merge_base.stdout.strip()

    paths: set[str] = set()
    for git_args in (
        ["diff", "--name-only", "-z", "--no-renames", base_sha, "--"],
        ["ls-files", "-z", "--others", "--exclude-standard"],
    ):
        run = subprocess.run(
            ["git", "-C", str(intentd_dir), *git_args],
            capture_output=True, stdin=subprocess.DEVNULL, check=False,
        )
        if run.returncode != 0:
            err = run.stderr.decode(errors="replace").strip()
            return None, die(2, f"git {' '.join(git_args)} failed (exit {run.returncode}): {err}")
        for raw in run.stdout.split(b"\0"):
            if raw:
                paths.add(os.fsdecode(raw))
    return sorted(paths), 0


def load_reverse_edges(intentd_dir: Path) -> tuple[dict[str, set[str]] | None, int]:
    script = intentd_dir / "scripts" / "changed-tests.sh"
    if not script.is_file():
        return None, die(2, f"missing dependency scanner: {script}")
    try:
        run = subprocess.run(
            ["bash", str(script), "--print-edges"],
            cwd=str(intentd_dir), capture_output=True, text=True,
            stdin=subprocess.DEVNULL, check=False,
        )
    except OSError as error:
        return None, die(2, f"cannot run {script} --print-edges: {error}")
    if run.returncode != 0:
        detail = run.stderr.strip() or f"exit {run.returncode}"
        return None, die(2, f"{script} --print-edges failed: {detail}")

    reverse: dict[str, set[str]] = {}
    for line in run.stdout.splitlines():
        if not line:
            continue
        fields = line.split("\t")
        if len(fields) != 2 or not fields[0] or not fields[1]:
            return None, die(2, f"unexpected --print-edges line from {script}: {line!r}")
        dependent, dependency = fields
        reverse.setdefault(dependency, set()).add(dependent)
    return reverse, 0


def transitive_dependents(roots: set[str], reverse_edges: dict[str, set[str]]) -> set[str]:
    visited: set[str] = set()
    queue = deque(sorted(roots))
    while queue:
        current = queue.popleft()
        for dependent in sorted(reverse_edges.get(current, ())):
            if dependent not in visited:
                visited.add(dependent)
                queue.append(dependent)
    return visited


def build_clippy_commands(crates: list[str], build_jobs: str) -> list[list[str]]:
    jobs = ["--jobs", build_jobs.strip()] if build_jobs.strip() else []
    default_cmd = ["cargo", "clippy", "--no-deps"]
    for crate in crates:
        default_cmd.extend(["-p", crate])
    default_cmd.extend(["--all-targets", *jobs, "--", "-D", "warnings"])

    commands = [default_cmd]
    selected = set(crates)
    for crate, feature, target_flags in FEATURE_CLIPPY_PASSES:
        if crate in selected:
            commands.append([
                "cargo", "clippy", "--no-deps", "-p", crate,
                *target_flags, "--features", feature, *jobs, "--", "-D", "warnings",
            ])
    return commands


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--repo-root", required=True)
    parser.add_argument("--intentd-dir", required=True)
    parser.add_argument("--base", default="origin/main")
    parser.add_argument("--build-jobs", default="")
    parser.add_argument("--compact", default="0")
    parser.add_argument("--dry-run", default="0")
    args = parser.parse_args(argv)

    repo_root = Path(args.repo_root).resolve()
    intentd_dir = Path(args.intentd_dir)
    if not intentd_dir.is_absolute():
        intentd_dir = repo_root / intentd_dir
    intentd_dir = intentd_dir.resolve()
    base = args.base.strip() or "origin/main"
    dry_run = is_truthy(args.dry_run)
    compact = is_truthy(args.compact)

    paths, code = collect_changed_paths(intentd_dir, base)
    if code != 0 or paths is None:
        return code

    fallback_paths = [p for p in paths if is_fallback_path(p)]
    if fallback_paths:
        print(
            f"[{LABEL}] build-wide change(s) vs {base} need the full check -- run 'make check':",
            file=sys.stderr, flush=True,
        )
        for path in fallback_paths:
            print(f"  {path}", file=sys.stderr, flush=True)
        return 3

    changed_crates: set[str] = set()
    propagating_crates: set[str] = set()
    for path in paths:
        classified = classify_crate_path(intentd_dir, path)
        if classified is None:
            continue
        crate, propagates = classified
        changed_crates.add(crate)
        if propagates:
            propagating_crates.add(crate)

    if not changed_crates:
        log(f"nothing to check (no Rust crate changes vs {base})")
        return 0

    dependents: list[str] = []
    if propagating_crates:
        reverse_edges, code = load_reverse_edges(intentd_dir)
        if code != 0 or reverse_edges is None:
            return code
        found = transitive_dependents(propagating_crates, reverse_edges)
        dependents = sorted(
            c for c in found - changed_crates
            if (intentd_dir / "crates" / c / "Cargo.toml").is_file()
        )

    selected_crates = sorted(changed_crates | set(dependents))
    fmt_cmd = ["cargo", "fmt", "--check"]
    shear_cmd = ["cargo", "shear", "--deny-warnings"]
    clippy_cmds = build_clippy_commands(selected_crates, args.build_jobs)

    log(f"changed crates: {', '.join(sorted(changed_crates))}")
    if dependents:
        log(f"dependents: {', '.join(dependents)}")
    log(shlex.join(fmt_cmd))
    log(shlex.join(shear_cmd))
    for clippy_cmd in clippy_cmds:
        log(shlex.join(clippy_cmd))

    if dry_run:
        return 0

    try:
        fmt_run = subprocess.run(fmt_cmd, cwd=str(intentd_dir), check=False)
    except OSError as error:
        return die(2, f"cannot run cargo fmt: {error}")
    if fmt_run.returncode != 0:
        return fmt_run.returncode

    shear_preflight = repo_root / "scripts" / "bootstrap-dev-host.sh"
    if not shear_preflight.is_file():
        return die(2, f"missing cargo-shear preflight: {shear_preflight}")
    try:
        preflight_run = subprocess.run(
            ["bash", str(shear_preflight), "--check-cargo-shear"],
            cwd=str(repo_root), check=False,
        )
    except OSError as error:
        return die(2, f"cannot run cargo-shear preflight: {error}")
    if preflight_run.returncode != 0:
        return preflight_run.returncode

    try:
        shear_run = subprocess.run(shear_cmd, cwd=str(intentd_dir), check=False)
    except OSError as error:
        return die(2, f"cannot run cargo shear: {error}")
    if shear_run.returncode != 0:
        return shear_run.returncode

    env = shared_build_dir.prepare_env(dict(os.environ), intentd_dir)
    if compact:
        env["COMPACT"] = "1"
    sccache_helper = repo_root / "scripts" / "with-sccache.sh"
    if sccache_helper.is_file():
        try:
            subprocess.run(
                ["bash", str(sccache_helper), "--ensure-server", "--cwd", str(intentd_dir)],
                cwd=str(intentd_dir), env=env, check=False,
            )
        except OSError:
            pass
    for clippy_cmd in clippy_cmds:
        if compact:
            exec_cmd = [
                sys.executable, "-S", "-B",
                str(repo_root / "scripts" / "resumable_nextest.py"),
                "--compact-cargo",
                *clippy_cmd,
            ]
        else:
            exec_cmd = clippy_cmd
        try:
            returncode = shared_build_dir.run_command(
                exec_cmd, env, target="check-changed", cwd=str(intentd_dir),
            )
        except OSError as error:
            return die(2, f"cannot run cargo clippy: {error}")
        if returncode != 0:
            return returncode
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
