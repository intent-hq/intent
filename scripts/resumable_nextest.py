#!/usr/bin/env python3
"""Run nextest with an opt-in, complete-tree-keyed passed-test record.

`--no-fail-fast 1` forwards `--no-fail-fast` to every `cargo nextest run` and
keeps running the remaining `--plan` selections after one fails; the exit
status is then the first non-zero plan status.

Build outputs use stable per-checkout children under Cargo's configured target
and build directories. This isolates make test/test-changed from other checkout
builds; coverage and custom bare-Cargo scripts still manage their own output ownership.
After a run that listed and executed its selections, superseded hashes of the
listed test executables are deleted from those children only (see
prune_stale_executables); this never changes the run's status or records.

Resume identity includes the exact child RUST_MIN_STACK setting, also saved in
test-stack.json: null means unset, distinct from an empty string or explicit value.

Receipt schemas (independent of the tree-key schema): full runs live under
TREE/attempts/UUID; planned runs under TREE/changed/PLAN/attempts/UUID. The shared
TREE/passed.jsonl and scope-level complete markers remain mutable coordination
state. New complete markers contain the successful execution's UUID; legacy
receipts are never upgraded into synthetic historical attempts. Schema 3 keeps
resume identities in a tool-owned test group (nextest >= 0.9.133), with only a
constant-size exclusion on the CLI; schemas 1/2 retain their original validation.

run.json is created before journal reads/listing and updated only by its owner.
Its null finished_at/exit_code means the runner never observed its own finish.
results are written before launching each child, with relative config, events
and JUnit paths, command, selection_index (1-based), and nullable native_exit_code
and finished_at. Native status is the Popen wait result (negative for signals);
result exit_code remains null when streaming raises, even if cleanup reaps the
child. events-N.jsonl retains stdout lines, flushed before journal updates.
listing-N.json retains nextest's inventory, including ignored/filter metadata;
listing-N-run-ignored.json, kept only when nextest skipped filter evaluation for
ignored tests, re-lists the selection with --run-ignored all so an ignored test
counts only when the filter really matches it;
selection_membership holds listed binary/test pairs, or null before discovery.
resume_candidates is the initial shared credit; resumed_tests is the credit
used after listing, or null when not resolved. Completed-resume receipts contain
no child results and point to resume_source_attempt when the marker has one.
coverage.json (coverage_schema=1) is the completion authority: active is partitioned
into executed-passed, resumed-passed, ignored, failed and unfinished, with inactive
filtered identities separate. selections retain native outcomes and retry events;
legitimate selection overlap is counted once globally but every selection must
finish. Shared journal entries add attempt (tree-relative path), selection_index,
and event_line. Only matching raw passes from compatible receipts grant resume
credit; unreferenced legacy credit is rerun, never upgraded or rewritten. Available
JUnit must agree; absent JUnit is explicitly reported and does not erase reliable
streamed passes. Old run.json counters remain native per-child diagnostic totals,
not unique coverage totals. A completed shortcut revalidates its execution source
and records that source on the report, including each selection's evidence owner.
No later invocation repairs unfinished receipts; only tree expiry removes them.

`--features LIST` (make test-select / test-stress FEATURES=...) builds the one
`--filterset` selection with those Cargo features, e.g. `intent-store/postgres`
for the feature-gated Postgres store tests; without it they compile to empty
binaries and the filter matches nothing, which fails the run.
`--extra-filterset EXPR` adds a second workspace selection run after it, with
the same features, minus the --filterset tests: make test-select's source lints,
kept apart so an E that matches nothing still fails, and not run twice when E
already selects them (that selection may then match nothing and pass).

`--stress-count N` (make test-stress) hands one `--filterset` to
scripts/nextest_stress.py: the same fixtures and Cargo outputs, N iterations with
retries off, an optional `--load 1` CPU + fsync load confined to `--load-cores`
CPUs, optional `--stall 1` random SIGSTOP/SIGCONT pauses of the test processes,
and no resume records.
"""

from __future__ import annotations

import argparse
import contextlib
from datetime import datetime, timezone
import hashlib
import importlib.util
import json
import math
import os
from pathlib import Path
import re
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
import uuid
import xml.etree.ElementTree as ET
try:
    import fcntl
except ImportError:  # Windows: no flock, so never prune.
    fcntl = None
# Cargo accepts TOML 1.1, which older stdlib tomllib versions cannot parse.
# Use the pinned parser offline, including direct-script/importlib invocation.
if __package__:
    from ._vendor import tomli as cargo_toml
    from . import gate_storage
else:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from _vendor import tomli as cargo_toml
    import gate_storage

# Schema 2 isolated executables across checkouts (#6496); schema 3 also separates
# effective test policy. Schema 4 binds passes to the child's stack setting;
# earlier records cannot establish that the requested stack was tested.
SCHEMA_VERSION = 4
RESUME_GROUP = "@tool:intent-gate:resumed"
RESUME_GROUP_FILTER = f"not group(={RESUME_GROUP})"
RESUME_NEXTEST_VERSION = "0.9.133"
MAX_AGE_SECONDS = 7 * 24 * 60 * 60
KEY_RE = re.compile(r"^[0-9a-f]{64}$")
RUST_FLAG_ENV = {"RUSTFLAGS", "CARGO_ENCODED_RUSTFLAGS", "CARGO_BUILD_RUSTFLAGS"}
RETRY_SUFFIX_RE = re.compile(r"#[0-9]+$")
DEFAULT_LABEL = "test-intentd"
TEST_OUTCOMES = ("ok", "failed", "ignored")
# Outcomes appended to passed.jsonl; a failure supersedes an earlier pass.
RECORDED_OUTCOMES = ("ok", "failed")


def run(command: list[str], cwd: Path, env: dict[str, str] | None = None) -> str:
    result = subprocess.run(
        command, cwd=cwd, env=env, text=True, stdout=subprocess.PIPE, check=True
    )
    return result.stdout.strip()


def worktree_tree(repo: Path) -> str:
    with tempfile.TemporaryDirectory(prefix="intent-gate-index-") as temp_dir:
        index = Path(temp_dir) / "index"
        env = os.environ.copy()
        env["GIT_INDEX_FILE"] = str(index)
        run(["git", "read-tree", "HEAD"], repo, env)
        run(["git", "add", "-A"], repo, env)
        return run(["git", "write-tree"], repo, env)


def required_hash(path: Path) -> str:
    if not path.is_file():
        raise RuntimeError(f"required tree-key input is missing: {path}")
    return run(["git", "hash-object", str(path)], path.parent)


def submodule_heads(repo_root: Path) -> list[dict[str, str]]:
    output = run(
        ["git", "config", "-f", ".gitmodules", "--get-regexp", r"^submodule\..*\.path$"],
        repo_root,
    )
    heads = []
    for line in output.splitlines():
        path = line.split(maxsplit=1)[1]
        checkout = repo_root / path
        if (checkout / ".git").exists():
            head = run(["git", "rev-parse", "HEAD"], checkout)
        else:
            head = run(["git", "rev-parse", f"HEAD:{path}"], repo_root)
        heads.append({"path": path, "head": head})
    return sorted(heads, key=lambda item: item["path"])


COMMIT_RE = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")


def intentd_identity(intentd_dir: Path) -> dict[str, str | None]:
    """Path, HEAD commit and branch of the tested intentd tree, for gate records.

    Read from the git files without a git process, so recording starts nothing;
    an unreadable tree records a null head and branch.
    """
    path = Path(intentd_dir).resolve()
    head = branch = None
    try:
        git_dir = path / ".git"
        if git_dir.is_file():
            pointer = git_dir.read_text().strip()
            if not pointer.startswith("gitdir:"):
                raise ValueError(pointer)
            git_dir = (path / pointer.removeprefix("gitdir:").strip()).resolve()
        common = git_dir
        if (git_dir / "commondir").is_file():
            common = (git_dir / (git_dir / "commondir").read_text().strip()).resolve()
        value = (git_dir / "HEAD").read_text().strip()
        if value.startswith("ref: "):
            ref = value.removeprefix("ref: ")
            loose = next((p for p in (git_dir / ref, common / ref) if p.is_file()), None)
            if loose is not None:
                head = loose.read_text().strip()
            elif (common / "packed-refs").is_file():
                head = next((line.split(" ", 1)[0] for line in (common / "packed-refs").read_text().splitlines()
                             if line.endswith(f" {ref}")), None)
            branch = ref.removeprefix("refs/heads/")
        else:
            head, branch = value, "(detached)"
    except (OSError, ValueError):
        pass
    if head is None or not COMMIT_RE.fullmatch(head):
        head = branch = None
    return {"path": str(path), "head": head, "branch": branch}


def rust_flags() -> dict[str, str]:
    return {
        name: value
        for name, value in os.environ.items()
        if name in RUST_FLAG_ENV
        or (name.startswith("CARGO_TARGET_") and name.endswith("_RUSTFLAGS"))
    }


def cargo_configs(cwd: Path) -> dict[Path, bytes]:
    """Cargo's config search paths (legacy config wins over config.toml).

    Include external configs in resume identity as well: changing a home/parent
    rustflags setting must not reuse a completed run from the old configuration.
    """
    configs: dict[Path, bytes] = {}

    def read(path: Path, ancestors: frozenset[Path] = frozenset()) -> None:
        # Includes are relative to the logical config path Cargo opened, not
        # a symlink's destination. Canonical paths are only for cycle checks.
        path = path.absolute()
        canonical = path.resolve()
        if canonical in ancestors:
            raise RuntimeError(f"cyclic Cargo config include: {path}")
        if path in configs or not path.is_file():
            return
        configs[path] = path.read_bytes()
        # Cargo accepts a leading UTF-8 BOM; keep raw bytes above for hashing.
        data = cargo_toml.loads(configs[path].decode("utf-8-sig"))
        for include in data.get("include", []):
            name = include if isinstance(include, str) else include["path"]
            read(path.parent / name, ancestors | {canonical})

    directories = [cwd / ".cargo", *(parent / ".cargo" for parent in cwd.parents)]
    cargo_home = Path(os.environ.get("CARGO_HOME", str(Path.home() / ".cargo")))
    # Cargo interprets relative CARGO_HOME from its invocation directory, which
    # differs from the runner's monorepo cwd for nextest list/run commands.
    directories.append(cwd / cargo_home)
    for directory in directories:
        legacy = directory / "config"
        read(legacy if legacy.is_file() else directory / "config.toml")
    return configs


def compact_config(cwd: Path) -> list[str]:
    """Override profiles, never Rust flags, so Cargo keeps its flag precedence.

    A caller explicitly setting -C debuginfo/incremental in Rust flags can
    defeat these profile settings. Preserve that choice instead of replacing
    RUSTFLAGS and accidentally hiding target/build flags from Cargo config.
    """
    if os.environ.get("COMPACT") != "1":
        return []
    documents = [(cwd / "Cargo.toml").read_bytes(), *cargo_configs(cwd).values()]
    packages = {"*"}
    for document in documents:
        profiles = cargo_toml.loads(document.decode("utf-8-sig")).get("profile", {})
        # test inherits dev; set both sides of every package override.
        for profile in ("dev", "test"):
            packages.update(profiles.get(profile, {}).get("package", {}))
    args = []
    for profile in ("dev", "test"):
        prefixes = [f"profile.{profile}", f"profile.{profile}.build-override"]
        prefixes.extend(f"profile.{profile}.package.{json.dumps(name)}" for name in sorted(packages))
        for prefix in prefixes:
            # debug=0 otherwise enables Cargo's implicit strip pass. Keep the
            # manifest's no-strip workaround for macOS proc-macro dylibs.
            args.extend(["--config", f"{prefix}.debug=0", "--config", f'{prefix}.strip="none"'])
    return args


def compact_env() -> dict[str, str]:
    env = os.environ.copy()
    if env.get("COMPACT") == "1":
        env["CARGO_INCREMENTAL"] = "0"
    return env


def announce_compact() -> None:
    if os.environ.get("COMPACT") == "1":
        print("[compact] COMPACT=1: CARGO_INCREMENTAL=0; dev/test debug=0 "
              "(including package/build overrides), strip=none. "
              "Caller Rust flags are unchanged; explicit debug/incremental flags take precedence.",
              flush=True)


def build_settings(cwd: Path) -> dict[str, object]:
    env = compact_env()
    return {
        "compact-config": compact_config(cwd),
        "environment": {name: value for name, value in env.items()
                        if name in {"CARGO_INCREMENTAL", "CARGO_TARGET_DIR", "CARGO_BUILD_TARGET_DIR",
                                    "CARGO_BUILD_BUILD_DIR"} or name.startswith("CARGO_PROFILE_")
                        or name.startswith("INTENT_PARALLEL_")},
        "cargo-configs": {str(path): hashlib.sha256(data).hexdigest()
                          for path, data in cargo_configs(cwd).items()},
    }


CALLBACK_FIXTURE_ENV = "INTENT_ACP_CALLBACK_ADAPTER_FIXTURE"
CALLBACK_FIXTURE_SUITES: dict[str, tuple[str, ...]] = {
    "intent-acp": ("callback_registration::tests::",),
    "intent-services": ("agent_manager::repository_origin::callback_delivery::tests::",),
}
CALLBACK_PACKAGES = set(CALLBACK_FIXTURE_SUITES)


def _plan_callback_fixture_mode(plan: list[str]) -> str:
    """Classify one nextest selection without compiling.

    Returns "none" when static package/target flags exclude every callback
    library target, "listing" when a filterset (-E/--filterset/--filter-expr)
    may narrow selection away from callback suites and should be decided from
    `cargo nextest list`, and "always" when the fixture is required up front.
    """
    packages: set[str] = set()
    targets: set[str] = set()
    workspace = False
    has_filterset = False
    args = iter(plan)
    for arg in args:
        if arg.startswith("--package="):
            packages.add(arg.partition("=")[2])
        elif arg in ("-p", "--package"):
            packages.add(next(args, ""))
        elif arg in ("--test", "--bin"):
            if not next(args, ""):
                return "always"
            targets.add(arg)
        elif arg.startswith(("--test=", "--bin=")):
            flag, _, value = arg.partition("=")
            if not value:
                return "always"
            targets.add(flag)
        elif arg in ("--lib", "--bins", "--tests"):
            targets.add(arg)
        elif arg in ("--features", "-F"):
            if not next(args, ""):
                return "always"
        elif arg.startswith(("--features=", "-F")):
            pass
        elif arg in ("--all-features", "--no-default-features"):
            pass
        elif arg == "--workspace":
            workspace = True
        elif arg in ("-E", "--filterset", "--filter-expr"):
            if not next(args, ""):
                return "always"
            has_filterset = True
        elif arg.startswith(("--filterset=", "--filter-expr=")):
            if not arg.partition("=")[2]:
                return "always"
            has_filterset = True
        elif arg.startswith("-E") and len(arg) > 2:
            if not arg[2:].removeprefix("="):
                return "always"
            has_filterset = True
        elif arg == "--run-ignored":
            if not next(args, ""):
                return "always"
        elif arg.startswith("--run-ignored="):
            if not arg.partition("=")[2]:
                return "always"
        else:
            return "always"
    if not workspace and packages and all(re.fullmatch(r"[A-Za-z0-9_-]+", p) for p in packages):
        if not (packages & CALLBACK_PACKAGES) or (
            targets and not (targets & {"--lib", "--tests"})
        ):
            return "none"
    return "listing" if has_filterset else "always"


def callback_fixture_mode(plans: list[list[str]]) -> str:
    """Whether `plans` require the callback fixture always, never, or per listing."""
    if not plans:
        return "always"
    modes = [_plan_callback_fixture_mode(plan) for plan in plans]
    if "always" in modes:
        return "always"
    if "listing" in modes:
        return "listing"
    return "none"


def test_needs_callback_fixture(binary_id: str, test_name: str) -> bool:
    """True when (binary_id, test_name) belongs to a callback-fixture suite."""
    prefixes = CALLBACK_FIXTURE_SUITES.get(binary_id)
    return bool(prefixes and any(test_name.startswith(prefix) for prefix in prefixes))


def listing_needs_callback_fixture(list_output: str) -> bool:
    """True when any matched runnable test in a `cargo nextest list` JSON needs the fixture."""
    members, _ = inventory(list_output)
    return any(
        test_needs_callback_fixture(binary_id, test_name)
        for binary_id, test_name in runnable(members)
    )


def needs_callback_fixture(
    plans: list[list[str]], listings: list[str] | None = None
) -> bool:
    """Recognize the changed-test planner's selectors without compiling, or inspect listings.

    --tests includes library unit tests in Cargo; --test NAME and --bins do not.
    Unknown flags and package globs/specs are conservative: require the fixture
    rather than trying to duplicate Cargo/nextest selection. Filterset
    expressions (-E/--filterset/--filter-expr) stay conservative without
    listings and check the matched runnable tests when `listings` are provided.
    Cargo features (make test-changed FEATURES=...) change no target selection.
    """
    mode = callback_fixture_mode(plans)
    if mode == "none":
        return False
    if mode == "always" or not listings:
        return True
    return any(listing_needs_callback_fixture(listing) for listing in listings)


# Ready-entry prefix prepare() publishes; test_resumable_nextest pins it to the component.
CALLBACK_READY_PREFIX = "callback-fixture-v1-linux-x64-"


def callback_cache_dir() -> Path:
    return Path.home() / ".cache/intent/acp-callback-fixture"


def callback_build_log() -> Path:
    """A new log per build: gates sharing one HOME must not truncate each other's."""
    directory = callback_cache_dir().parent
    directory.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix="acp-callback-fixture-build-", suffix=".log", dir=directory)
    os.close(fd)
    return Path(name)


# CI's source build (archive download, npm ci, tsc) takes minutes, not hours.
CALLBACK_BUILD_TIMEOUT = 3600


def callback_setup_help(intentd_dir: Path) -> str:
    # The prepare script refuses inherited NODE_OPTIONS (e.g. a Datadog host
    # preload), so every recipe clears it for that one command.
    command = ["env", "-u", "NODE_OPTIONS", sys.executable, "-I", "-B", "-S",
               str(intentd_dir / "scripts/prepare-acp-callback-fixture.py"),
               "--cache-dir", str(callback_cache_dir())]
    lines = []
    if os.environ.get("NODE_OPTIONS"):
        # Name the host preload as the blocker for the manual route; the value
        # is not echoed (it may carry host paths or tokens).
        lines.append("NODE_OPTIONS is set in this shell (often a host preload such as a monitoring "
                     "tracer); the prepare script refuses it, so run the commands below as "
                     "printed (they start with env -u NODE_OPTIONS).")
    lines += [
        f"Set {CALLBACK_FIXTURE_ENV} to a verified fixture (Linux x64, descriptor-pinned Node).",
        "Native macOS is not supported by this fixture. Use an existing authorized Linux x64 host.",
        "Complete checkout, tools and gate recipe: CONTRIBUTING.md#linux-x64-callback-gates",
        "With the variable unset, make test, test-changed, test-select, gate, coverage-all and",
        f"coverage-changed use the ready cache under {callback_cache_dir()}, building it from",
        "verified source like CI when missing (network required), with an installed pinned Node",
        "(for example under nvm) first on PATH. A rejected cache must be rebuilt, never edited.",
        "To prepare explicitly on that Linux host, then retry",
        "(env -u NODE_OPTIONS clears host Node preloads, which the prepare script refuses):",
    ]
    for description, flags in (
        ("Existing cache, offline", ["--offline"]),
        ("Local pinned bundle, offline", ["--bundle", "/path/to/pinned-bundle.tar.gz"]),
        ("Source build, network required", ["--build-from-source"]),
    ):
        lines.append(f"  {description}:")
        # Split assignment from export so a failed provisioner is not hidden by
        # export's exit status. Every path inside substitution is shell-quoted.
        lines.append(f'    {CALLBACK_FIXTURE_ENV}="$({shlex.join(command + flags)})"'
                     f" && export {CALLBACK_FIXTURE_ENV}")
    return "\n".join(lines)


def load_callback_validator(intentd_dir: Path):
    path = intentd_dir / "scripts/prepare-acp-callback-fixture.py"
    spec = importlib.util.spec_from_file_location("intent_callback_fixture", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    # Preflight must not create an untracked scripts/__pycache__ in intentd:
    # changed-test planning treats it as a build-wide change. Execute source
    # directly, preserving module metadata without reading or writing bytecode.
    # Its own sibling loads (download_retry.py since intentd#3103) use the
    # normal loader, so suppress their bytecode writes as well.
    saved = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    try:
        exec(compile(path.read_bytes(), str(path), "exec"), module.__dict__)
    finally:
        sys.dont_write_bytecode = saved
    return module


@contextlib.contextmanager
def without_node_options():
    """Hide host NODE_OPTIONS from the in-process component checks only.

    Host agents (e.g. Datadog's dd-trace preload) inject NODE_OPTIONS into every
    shell, and the component's platform_check refuses it. The validator runs its
    own Node children with NODE_OPTIONS="", and fixture-gated nextest runs drop
    it (run_nextest), so hiding it here loses no protection.
    """
    saved = os.environ.pop("NODE_OPTIONS", None)
    try:
        yield
    finally:
        if saved is not None:
            os.environ["NODE_OPTIONS"] = saved


@contextlib.contextmanager
def pinned_node_first(validator, descriptor):
    """Put an installed descriptor-pinned Node first on PATH for this block.

    The component's node_tool only names such an install in its mismatch
    error; the gate applies it so a shell whose default Node differs runs like
    CI. node_tool still verifies the version on every later check.
    """
    directory = None
    path = os.environ.get("PATH")
    if shutil.which("node", path=path or os.defpath) is None:
        # node_tool refuses before its installed-pin lookup when no node is on PATH.
        finder = getattr(validator, "matching_node_dir", None)
        if finder is not None:
            directory = finder(descriptor["tools"]["node"], {"PATH": path or os.defpath})
    else:
        with tempfile.TemporaryDirectory(prefix="intent-callback-node-") as temp:
            work = Path(temp)
            try:
                validator.node_tool(descriptor, work, validator.environment(work))
            except getattr(validator, "NodeVersionMismatch", ()) as error:
                directory = error.matching
            except validator.InvalidFixture:
                pass  # The checks inside the block report it with the setup help.
    if directory is None:
        yield
        return
    print(f"[gate] callback fixture: using Node {descriptor['tools']['node']} from {directory} "
          "(first on PATH for this run)", file=sys.stderr, flush=True)
    os.environ["PATH"] = f"{directory}{os.pathsep}{path}" if path else str(directory)
    try:
        yield
    finally:
        if path is None:
            os.environ.pop("PATH", None)
        else:
            os.environ["PATH"] = path


def callback_validator_if_supported(intentd_dir: Path):
    """The component validator on a supported host, else None."""
    try:
        validator = load_callback_validator(intentd_dir)
    except OSError:
        return None
    try:
        with without_node_options():
            validator.platform_check()
    except validator.InvalidFixture:
        return None
    return validator


def callback_node_context(intentd_dir: Path):
    validator = callback_validator_if_supported(intentd_dir)
    if validator is None:
        return contextlib.nullcontext()
    try:
        descriptor, _manifest = validator.configuration(validator.DEFAULT_DESCRIPTOR)
    except validator.InvalidFixture:
        # Validation below reports the descriptor error with the setup help.
        return contextlib.nullcontext()
    return pinned_node_first(validator, descriptor)


def prepare_cached_callback_fixture(intentd_dir: Path) -> str | None:
    """Prepare from the verified cache, building it first when missing.

    Only the component's own routes run: --offline re-verifies an existing
    ready entry and never repairs it; with no entry, --build-from-source
    builds and verifies one exactly as CI does. Returns None on hosts the
    fixture does not support.
    """
    script = intentd_dir / "scripts/prepare-acp-callback-fixture.py"
    if not script.is_file():
        return None
    validator = load_callback_validator(intentd_dir)
    try:
        with without_node_options():
            validator.platform_check()
    except validator.InvalidFixture:
        # Unsupported host: keep the plain unset-variable error and recipe.
        return None
    try:
        descriptor, _manifest = validator.configuration(validator.DEFAULT_DESCRIPTOR)
    except validator.InvalidFixture as error:
        raise RuntimeError(str(error)) from error
    cache = callback_cache_dir()
    ready = cache / (CALLBACK_READY_PREFIX + descriptor["manifest"]["sha256"])
    env = {name: value for name, value in os.environ.items() if name != "NODE_OPTIONS"}
    if not ready.is_dir():
        return build_callback_fixture(script, cache, env)
    result = subprocess.run(
        [sys.executable, "-I", "-B", "-S", str(script), "--offline", "--cache-dir", str(cache)],
        env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=900)
    root = result.stdout.strip()
    if result.returncode != 0 or not root:
        detail = (result.stderr.strip().splitlines() or [f"exit {result.returncode}"])[-1]
        detail = detail.removeprefix("callback fixture: ")
        raise RuntimeError(f"verified cache {ready} could not be prepared offline: {detail}")
    print(f"[gate] callback fixture: prepared offline from verified cache {root}",
          file=sys.stderr, flush=True)
    return root


def run_callback_build(command: list[str], *, env: dict[str, str], stderr) -> subprocess.CompletedProcess:
    """Run the component build; on timeout SIGTERM it first so its own cleanup stops npm/tsc."""
    child = subprocess.Popen(command, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                             stderr=stderr, text=True)
    try:
        stdout, _ = child.communicate(timeout=CALLBACK_BUILD_TIMEOUT)
    except subprocess.TimeoutExpired:
        child.terminate()
        try:
            child.communicate(timeout=60)
        except subprocess.TimeoutExpired:
            child.kill()
            child.communicate()
        raise
    return subprocess.CompletedProcess(command, child.returncode, stdout, None)


def build_callback_fixture(script: Path, cache: Path, env: dict[str, str]) -> str:
    log = callback_build_log()
    print(f"[gate] callback fixture: no verified cache under {cache}; building it from verified "
          f"source like CI (network required, a few minutes; log: {log})", file=sys.stderr, flush=True)
    with log.open("w") as stream:
        result = run_callback_build(
            [sys.executable, "-I", "-B", "-S", str(script), "--build-from-source", "--cache-dir", str(cache)],
            env=env, stderr=stream)
    root = result.stdout.strip()
    if result.returncode != 0 or not root:
        lines = log.read_text(errors="replace").strip().splitlines()
        detail = (lines or [f"exit {result.returncode}"])[-1].removeprefix("callback fixture: ")
        raise RuntimeError(f"no verified cache under {cache}, and the fixture could not be built "
                           f"from source: {detail} (full log: {log})")
    print(f"[gate] callback fixture: built and verified {root}", file=sys.stderr, flush=True)
    return root


def callback_fixture_identity(intentd_dir: Path) -> dict[str, str]:
    """Verify explicit or offline-cached content on every affected launch.

    With the fixture variable unset, the verified cache is used (built from
    source once when missing, never repaired). An installed pinned Node is put
    first on PATH for these checks; prepare_test_env does the same for tests.
    The component owns all inventory, lock, descriptor and runtime validation.
    Validation precedes Cargo metadata and all resume reads, even fast resumes.
    """
    try:
        with callback_node_context(intentd_dir):
            return verified_callback_identity(intentd_dir)
    except (OSError, ImportError, RuntimeError, ValueError, KeyError,
            subprocess.TimeoutExpired) as error:
        raise RuntimeError(f"callback fixture: {error}\n{callback_setup_help(intentd_dir)}") from error


def verified_callback_identity(intentd_dir: Path) -> dict[str, str]:
    value = os.environ.get(CALLBACK_FIXTURE_ENV)
    if not value:
        value = prepare_cached_callback_fixture(intentd_dir)
    if not value:
        raise RuntimeError(f"{CALLBACK_FIXTURE_ENV} is unset or empty")
    validator = load_callback_validator(intentd_dir)
    try:
        with without_node_options():
            validator.platform_check()
        descriptor, manifest = validator.configuration(validator.DEFAULT_DESCRIPTOR)
        # Resolve relative inputs against the Cargo invocation directory;
        # pass the absolute path onward because nextest uses each crate cwd.
        root = intentd_dir / value
        validator.validate_fixture(root, descriptor, manifest)
        with tempfile.TemporaryDirectory(prefix="intent-callback-preflight-") as temp:
            work = Path(temp)
            node = validator.node_tool(descriptor, work, validator.environment(work))
        return {
            "root": str(root.resolve()),
            "descriptor": validator.digest(validator.DEFAULT_DESCRIPTOR),
            "manifest": descriptor["manifest"]["sha256"],
            "node": str(node),
            "node-sha256": validator.digest(node),
        }
    except validator.InvalidFixture as error:
        raise RuntimeError(str(error)) from error


TIMEOUT_MULTIPLIER_ENV = "INTENTD_TEST_TIMEOUT_MULTIPLIER"
MAX_TIMEOUT_MULTIPLIER = 20.0
# Rust's str::trim strips Unicode White_Space; Python's str.strip also strips
# U+001C..U+001F, which Rust keeps (and then fails to parse).
RUST_WHITESPACE = ("\t\n\x0b\x0c\r \x85\xa0\u1680" + "".join(map(chr, range(0x2000, 0x200B)))
                   + "\u2028\u2029\u202f\u205f\u3000")
# The grammar of Rust's `<f64 as FromStr>`: ASCII digits only, no digit
# separators or hex, case-insensitive inf/infinity/nan.
RUST_F64 = re.compile(r"[+-]?(?:inf|infinity|nan|(?:[0-9]+\.?[0-9]*|\.[0-9]+)(?:e[+-]?[0-9]+)?)",
                      re.IGNORECASE | re.ASCII)


def timeout_multiplier(setting: str | None) -> float:
    """The stretch the tests apply for an INTENTD_TEST_TIMEOUT_MULTIPLIER value.

    Mirrors `timeout_multiplier` in packages/intentd/crates/intentd-test-support/
    src/timeout.rs (`trim().parse::<f64>()`): unset, unparsable or non-finite
    means 1, values below 1 are raised to 1 and values above 20 capped.
    """
    text = (setting or "").strip(RUST_WHITESPACE)
    value = float(text) if RUST_F64.fullmatch(text) else 1.0
    if not math.isfinite(value):
        value = 1.0
    return min(max(value, 1.0), MAX_TIMEOUT_MULTIPLIER)


def timeout_description(env: dict[str, str]) -> str:
    """`test time limits x3 (INTENTD_TEST_TIMEOUT_MULTIPLIER=3)`, so a slow
    pass (or a strict one) is visible in the run output and summary."""
    setting = env.get(TIMEOUT_MULTIPLIER_ENV)
    source = (f"{TIMEOUT_MULTIPLIER_ENV} unset" if setting is None
              else f"{TIMEOUT_MULTIPLIER_ENV}={shlex.quote(setting)}")
    return f"test time limits x{timeout_multiplier(setting):g} ({source})"


def test_stack_identity(env: dict[str, str]) -> dict[str, object]:
    # Preserve unset (null), empty and explicit values without assuming a Rust
    # default or changing the child's setting. Version the evidence contract.
    return {"version": 1, "RUST_MIN_STACK": env.get("RUST_MIN_STACK")}


TRANSFER_FIXTURE_ENV = "TRANSFER_SELECTION_FIXTURE_ROOT"
TRANSFER_FIXTURE_PATH = "docs/protocol/fixtures/transfer-selection"


def needs_transfer_fixture(plans: list[list[str]]) -> bool:
    """Recognize planner targets; unknown Cargo selectors fail conservatively."""
    if not plans:
        return True
    for plan in plans:
        packages, targets = set(), set()
        args = iter(plan)
        for arg in args:
            if arg.startswith("--package="):
                packages.add(arg.partition("=")[2])
            elif arg in ("-p", "--package"):
                packages.add(next(args, ""))
            elif arg in ("--test", "--bin"):
                if not next(args, ""):
                    return True
                targets.add(arg)
            elif arg in ("--lib", "--bins", "--tests"):
                targets.add(arg)
            elif arg in ("--features", "-F"):
                next(args, "")
            elif arg.startswith(("--features=", "-F")):
                pass
            else:
                return True
        if not packages or any(not re.fullmatch(r"[A-Za-z0-9_-]+", p) for p in packages):
            return True
        # Cargo --tests includes lib tests; a named integration test does not.
        if "intent-services" in packages and (not targets or targets & {"--lib", "--tests"}):
            return True
    return False


def transfer_fixture_identity(repo_root: Path) -> dict[str, str]:
    """Validate canonical inputs before Cargo or resume; this proves integrity only."""
    canonical = repo_root / TRANSFER_FIXTURE_PATH
    value = os.environ.get(TRANSFER_FIXTURE_ENV, str(canonical))
    try:
        if not value.strip() or not Path(value).is_absolute():
            raise RuntimeError(f"{TRANSFER_FIXTURE_ENV} must be a non-empty absolute path")
        root = Path(value).resolve(strict=True)
        if root != canonical.resolve(strict=True):
            raise RuntimeError("fixtures and validator must belong to this monorepo checkout")
        checker = repo_root / "scripts/check-transfer-selection-contract.mjs"
        # Node resolves '..' lexically; validate the physical directory Rust
        # will read, while retaining the caller's spelling for child forwarding.
        result = subprocess.run(["node", str(checker), "--fixture-root", str(root)],
                                cwd=repo_root, text=True, capture_output=True, check=False)
        if result.returncode:
            raise RuntimeError(result.stderr.strip() or result.stdout.strip() or "validator failed")
        # Include content even when the canonical directory contains symlinks,
        # whose targets are not represented by the monorepo Git tree.
        return {"root": value, "validator": required_hash(checker), **{
            name: required_hash(root / name) for name in (
                "contract.json", "public-sessions.json", "public-sessions.desktop-control-v1.json")}}
    except (OSError, RuntimeError, ValueError) as error:
        command = (f"{TRANSFER_FIXTURE_ENV}={shlex.quote(str(canonical))} "
                   + shlex.join(["make", "-C", str(repo_root), "check-transfer-selection-contract"]))
        raise RuntimeError(
            f"transfer-selection fixture: {error}\n"
            "Restore the canonical fixtures from this monorepo checkout, then validate:\n"
            f"  {command}\n"
            f"Unset {TRANSFER_FIXTURE_ENV} to use that default, or set it to the same absolute directory."
        ) from error


def tree_key(repo_root: Path, intentd_dir: Path, output_args: list[str] | None = None,
             fixture_identity: dict[str, str] | None = None,
             transfer_identity: dict[str, str] | None = None,
             *, child_env: dict[str, str] | None = None,
             features: list[str] | None = None) -> str:
    inputs = tree_inputs(repo_root, intentd_dir, output_args, fixture_identity,
                         transfer_identity, child_env=child_env, features=features)
    encoded = json.dumps(inputs, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(encoded).hexdigest()


def tree_inputs(repo_root: Path, intentd_dir: Path, output_args: list[str] | None = None,
                fixture_identity: dict[str, str] | None = None,
                transfer_identity: dict[str, str] | None = None,
                *, child_env: dict[str, str] | None = None,
                features: list[str] | None = None) -> dict[str, object]:
    """Everything a pass depends on; [`tree_key`] hashes it."""
    intentd_dir = intentd_dir.resolve()
    test_env = nextest_env() if child_env is None else child_env
    inputs = {
        "source-root": str(intentd_dir),
        "cargo-outputs": output_args,
        "callback-fixture": fixture_identity,
        "transfer-fixture": transfer_identity,
        "schema": SCHEMA_VERSION,
        "root-tree": worktree_tree(repo_root),
        "intentd-tree": worktree_tree(intentd_dir),
        "submodules": submodule_heads(repo_root),
        "rust-toolchain.toml": required_hash(intentd_dir / "rust-toolchain.toml"),
        "Cargo.lock": required_hash(intentd_dir / "Cargo.lock"),
        ".config/nextest.toml": required_hash(intentd_dir / ".config/nextest.toml"),
        "rustc": run(["rustc", "-vV"], intentd_dir),
        "cargo": run(["cargo", "-V"], intentd_dir),
        "nextest": run(["cargo", "nextest", "--version"], intentd_dir),
        "rustflags": rust_flags(),
        "build-settings": build_settings(intentd_dir),
        # Canonical launchers arm the shared component wrapper before invoking
        # us. Direct runner callers keep their own environment: record that
        # exact value (including unset vs empty), never assume canonical policy.
        "test-policy": {"INTENTD_ASSERT_BOUND_CALLER": os.environ.get("INTENTD_ASSERT_BOUND_CALLER")},
        "test-stack": test_stack_identity(test_env),
    }
    # The make test targets default INTENTD_TEST_TIMEOUT_MULTIPLIER to 3; a pass
    # under stretched time limits must not credit a run at another stretch, or
    # the reverse. Keyed by the stretch the tests apply, so `3` and `3.0` share
    # credit. Added only for a stretch other than 1: x1 runs (unset, `1`, or
    # invalid; direct runner callers and records made before the make default)
    # keep their existing keys, while default make runs start x3 records.
    factor = timeout_multiplier(test_env.get(TIMEOUT_MULTIPLIER_ENV))
    if factor != 1.0:
        inputs["test-timeout"] = {"multiplier": factor}
    # `make test HERMETIC=1` runs inside intentd's no-provider-CLI sandbox:
    # its passes must not credit an ordinary run, or the reverse. Added only
    # for sandboxed runs so ordinary records keep their existing keys.
    # INTENT_GATE_HERMETIC is internal: only the Makefile's HERMETIC wrapper
    # sets it. A run that skipped the sandbox self-check is a different mode.
    # FEATURES=... builds other test executables (a feature can add, remove or
    # change tests), and the tree's passed.jsonl is shared by every selection,
    # so feature builds get a tree of their own: their passes never credit a
    # default run, or the reverse. Added only with features, so default
    # records keep their existing keys.
    if features:
        inputs["cargo-features"] = features
    if os.environ.get("INTENT_GATE_HERMETIC") == "1":
        inputs["hermetic"] = {
            "HIDE_NODE": os.environ.get("HIDE_NODE") == "1",
            "SKIP_SELF_CHECK": os.environ.get("SKIP_SELF_CHECK") == "1",
        }
    return inputs


def prune(cache_dir: Path, now: float | None = None) -> None:
    cutoff = (time.time() if now is None else now) - MAX_AGE_SECONDS
    if not cache_dir.exists():
        return
    for entry in cache_dir.iterdir():
        if KEY_RE.fullmatch(entry.name) and entry.is_dir() and not entry.is_symlink():
            if entry.stat().st_mtime < cutoff:
                shutil.rmtree(entry)


def load_outcomes(record: Path) -> dict[tuple[str, str], str]:
    """Latest recorded outcome per test for this tree.

    The record is append-only and shared by every run on the tree, so a later
    `failed` line supersedes an earlier pass of the same test. Lines without an
    `outcome` field predate failure recording and are passes.
    """
    outcomes: dict[tuple[str, str], str] = {}
    if not record.is_file():
        return outcomes
    with record.open(encoding="utf-8") as lines:
        for line in lines:
            try:
                item = json.loads(line)
                test = (item["binary_id"], item["test"])
                outcome = item.get("outcome", "ok")
                if not all(isinstance(value, str) and value for value in test):
                    continue
            except (json.JSONDecodeError, KeyError, TypeError, AttributeError):
                continue
            outcomes[test] = outcome
    return outcomes


def load_passed(record: Path) -> set[tuple[str, str]]:
    return {test for test, outcome in load_outcomes(record).items() if outcome == "ok"}


def exact_regex(value: str) -> str:
    return "/^" + re.escape(value).replace("/", r"\/") + "$/"


def remaining_filter(passed: set[tuple[str, str]]) -> str:
    tests_by_binary: dict[str, list[str]] = {}
    for binary, test in sorted(passed):
        tests_by_binary.setdefault(binary, []).append(test)
    terms = []
    for binary, tests in tests_by_binary.items():
        test_terms = " | ".join(f"test({exact_regex(test)})" for test in tests)
        terms.append(f"(binary_id({exact_regex(binary)}) and ({test_terms}))")
    return "not (" + " | ".join(terms) + ")"


def resume_selection(selection: list[str], passed: set[tuple[str, str]],
                     *, expression: str | None = None) -> list[str]:
    """Intersect each user filterset with resume exclusions, preserving defaults.

    Nextest unions repeated -E arguments, so appending an exclusion expression
    would broaden selection. Leave project profiles (and default()) to nextest;
    --ignore-default-filter then still overrides only the project's default.
    """
    if not passed:
        return list(selection)
    remaining = remaining_filter(passed) if expression is None else expression
    result = []
    found = False
    args = iter(selection)
    for arg in args:
        if arg == "--":
            if not found:
                result.extend(["-E", remaining])
            return [*result, arg, *args]
        if arg in ("-E", "--filterset", "--filter-expr"):
            expression = next(args, None)
            if expression is None:
                raise ValueError("missing filterset expression")
        elif arg.startswith(("--filterset=", "--filter-expr=")):
            expression = arg.split("=", 1)[1]
        elif arg.startswith("-E"):
            expression = arg[2:].removeprefix("=")
        else:
            result.append(arg)
            continue
        result.extend(["-E", f"({expression}) and ({remaining})"])
        found = True
    if not found:
        result.extend(["-E", remaining])
    return result


def test_binary_ids(list_output: str) -> dict[tuple[str, str], str]:
    return inventory(list_output)[1]


def strict_json(text: str):
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise ValueError(f"duplicate JSON key: {key}")
            result[key] = value
        return result
    return json.loads(text, object_pairs_hook=pairs)


def ignored_filter_pending(text: str) -> bool:
    """True when nextest skipped filter evaluation for an ignored test.

    nextest reports an #[ignore] test as mismatch reason "ignored" before it
    evaluates the user's filter, so such a listing cannot say whether the
    filter matched the test.
    """
    return any(metadata.get("filter-match", {}).get("reason") == "ignored"
               for suite in strict_json(text)["rust-suites"].values()
               for metadata in suite["testcases"].values())


def run_ignored_selection(selection: list[str]) -> list[str]:
    """The selection re-listed with every ignored test evaluated against its filter."""
    result, skip = [], False
    for token in selection:
        if skip:
            skip = False
        elif token == "--run-ignored":
            skip = True
        elif not token.startswith("--run-ignored="):
            result.append(token)
    return [*result, "--run-ignored", "all"]


def filter_matched(text: str) -> set[tuple[str, str]]:
    """Identities whose filter-match is "matches" in a --run-ignored all listing."""
    return {(suite["binary-id"], test)
            for suite in strict_json(text)["rust-suites"].values()
            for test, metadata in suite["testcases"].items()
            if metadata.get("filter-match", {"status": "matches"})["status"] == "matches"}


def ignored_listing_name(index: int) -> str:
    return f"listing-{index}-run-ignored.json"


def load_inventory(directory: Path, index: int):
    """A saved selection's inventory, using its --run-ignored all re-listing when kept.

    Receipts written before that re-listing existed keep their original
    semantics so their saved empty-run policy still validates.
    """
    text = (directory / f"listing-{index}.json").read_text()
    relisted = directory / ignored_listing_name(index)
    matched = filter_matched(relisted.read_text()) if relisted.exists() else None
    return inventory(text, matched)


def inventory(text: str, ignored_matches: set[tuple[str, str]] | None = None):
    """Identity plus activation metadata; duplicates within a listing are invalid.

    A test nextest skipped as ignored counts toward the selection only when
    ignored_matches (from a --run-ignored all listing of the same selection)
    shows the user's filter matched it. None keeps the legacy reading, where
    every such test counts.
    """
    data = strict_json(text)
    identities, aliases = {}, {}
    for suite in data["rust-suites"].values():
        binary = suite["binary-id"]
        alias = f'{suite["package-name"]}::{suite["binary-name"]}'
        for test, metadata in suite["testcases"].items():
            identity = (binary, test)
            if not all(isinstance(value, str) and value for value in identity):
                raise ValueError("invalid test identity")
            if identity in identities or (alias, test) in aliases:
                raise ValueError("duplicate or ambiguous listed identity")
            filtering = metadata.get("filter-match", {"status": "matches"})
            match = filtering["status"]
            if match not in ("matches", "mismatch") or type(metadata.get("ignored", False)) is not bool:
                raise ValueError("unknown inventory activation metadata")
            unevaluated = match == "mismatch" and filtering.get("reason") == "ignored"
            ignored_filter = unevaluated and (ignored_matches is None or identity in ignored_matches)
            identities[identity] = {"active": match == "matches" or ignored_filter,
                "unevaluated": unevaluated,
                "ignored": metadata.get("ignored", False), "annotation_known": "ignored" in metadata,
                "skipped": ignored_filter or ("filter-match" not in metadata and metadata.get("ignored", False)),
                "filter_known": "filter-match" in metadata, "alias": alias}
            aliases[alias, test] = binary
    return identities, aliases


def skipped_only(members: dict) -> bool:
    """True when a selection matched real tests and every one is skipped by default.

    An empty selection (nothing active) is not skipped-only: it usually means a
    selection or change-map bug, so it keeps nextest's fail-closed default.
    """
    active = [meta for meta in members.values() if meta["active"]]
    return bool(active) and all(meta["skipped"] for meta in active)


def runnable(members: dict) -> set:
    """Identities a selection actually runs: active and not skipped by default."""
    return {identity for identity, meta in members.items() if meta["active"] and not meta["skipped"]}


# --extra-filterset's selection: what E already ran may leave it empty.
OPTIONAL_NO_TESTS = ["--no-tests", "pass"]


def no_tests_args(resumed: set, members: dict) -> list[str]:
    """nextest's empty-run policy for one selection.

    An empty run passes only when this selection reused passes of its own
    runnable members, and warns when it matched only skipped tests. Another
    selection's reused passes never excuse a selection that matched nothing.
    """
    if not resumed.isdisjoint(runnable(members)):
        return ["--no-tests", "pass"]
    if skipped_only(members):
        return ["--no-tests", "warn"]
    return []


CATEGORIES = ("executed-passed", "resumed-passed", "ignored", "failed", "unfinished")
COMPATIBILITY_FIELDS = ("tree_key", "cargo_output_args", "cargo_config_args", "test_stack",
                        "callback_fixture", "transfer_fixture")


def identity_set(rows):
    if not isinstance(rows, list):
        raise ValueError("missing identity membership")
    result = set()
    for row in rows:
        if not isinstance(row, (list, tuple)) or len(row) != 2 or not all(isinstance(x, str) and x for x in row):
            raise ValueError("invalid identity membership")
        if tuple(row) in result:
            raise ValueError("duplicate identity membership")
        result.add(tuple(row))
    return result


def receipt_inventories(directory: Path, receipt: dict):
    inventories = []
    aliases = {}
    selections = receipt["selections"]
    if not selections or len(receipt["selection_membership"]) != len(selections):
        raise ValueError("missing selection membership")
    for index in range(1, len(selections) + 1):
        members, names = load_inventory(directory, index)
        if set(members) != identity_set(receipt["selection_membership"][index - 1]):
            raise ValueError("listing and recorded membership differ")
        for name, binary in names.items():
            if name in aliases and aliases[name] != binary:
                raise ValueError("ambiguous identity across selections")
            aliases[name] = binary
        inventories.append(members)
    return inventories



def validate_result_config(directory: Path, receipt: dict, result: dict, resumed: set, members: dict) -> None:
    index = result["selection_index"]
    for field in ("native_exit_code", "exit_code"):
        if result[field] is not None and type(result[field]) is not int:
            raise ValueError("invalid native status evidence")
    planned = receipt["plan_key"] is not None
    config = f"nextest-{index}.toml" if planned else "nextest.toml"
    junit = f"junit-{index}.xml" if planned else "junit.xml"
    if result["config"] != config or result["junit"] != junit:
        raise ValueError("result paths disagree with selection")
    expected_profile = {"inherits": "default", "junit": {"path": junit}}
    if resumed and receipt["receipt_schema"] == 1:
        expected_profile["default-filter"] = remaining_filter(resumed)
    expected = {"store": {"dir": str(directory.parent)},
                "profile": {receipt["attempt_id"]: expected_profile}}
    if resumed and receipt["receipt_schema"] == 3:
        expected["nextest-version"] = RESUME_NEXTEST_VERSION
        expected["test-groups"] = {RESUME_GROUP: {"max-threads": 1}}
        expected_profile["overrides"] = [{"filter": f"not ({remaining_filter(resumed)})",
                                           "test-group": RESUME_GROUP}]
    if cargo_toml.loads((directory / config).read_text()) != expected:
        raise ValueError("saved nextest config disagrees with receipt")
    selection = receipt["selections"][index - 1]
    if receipt["receipt_schema"] in (2, 3):
        selection = resume_selection(selection, resumed, expression=(
            RESUME_GROUP_FILTER if receipt["receipt_schema"] == 3 else None))
    command = ["cargo", "nextest", "run", *selection,
               "--build-jobs", receipt["build_jobs"], "--test-threads", receipt["test_threads"],
               "--tool-config-file", f"intent-gate:{directory / config}",
               "--profile", receipt["attempt_id"], "--message-format", "libtest-json-plus",
               "--message-format-version", "0.1", *receipt["cargo_config_args"], *receipt["cargo_output_args"]]
    if receipt["no_fail_fast"]:
        command.append("--no-fail-fast")
    # An older receipt for a skipped-only selection carries no flag and fails
    # here; that run exited 4, so at most its sibling selections' passes rerun.
    command.extend(OPTIONAL_NO_TESTS if index in receipt.get("optional_selections", ())
                   else no_tests_args(resumed, members))
    if result["command"] != command or result["plan"] != " ".join(receipt["selections"][index - 1]):
        raise ValueError("saved command disagrees with receipt")

def selection_evidence(directory: Path, result: dict, members: dict, resumed: set):
    """Replay terminal events; retries replace failures, duplicate terminals fail closed.

    A missing JUnit is honest for interrupted children. Available JUnit must
    corroborate raw outcomes; it may additionally record a started test's abort
    after interrupted stdout ends. That is failure evidence, never pass credit.
    """
    index = result["selection_index"]
    if result["events"] != f"events-{index}.jsonl":
        raise ValueError("unexpected events path")
    aliases = {(meta["alias"], test): (binary, test)
               for (binary, test), meta in members.items()}
    suite_aliases = {meta["alias"] for meta in members.values()}
    outcomes, history, frames, summaries, started = {}, {}, {}, [], set()
    if (not (directory / result["events"]).exists() and
            all(result[field] is None for field in ("native_exit_code", "exit_code", "finished_at")) and
            not (directory / result["junit"]).exists()):
        # The receipt precedes opening stdout. Loss in that window supplies no
        # outcome for this child, but must not erase another child's raw pass.
        return {}, {}, "absent"
    with (directory / result["events"]).open() as stream:
        for line_number, line in enumerate(stream, 1):
            try:
                event = strict_json(line)
            except ValueError:
                # Abrupt loss can truncate the final line; it is never evidence.
                if not line.endswith("\n") and result.get("native_exit_code") != 0:
                    continue
                raise ValueError("malformed raw event")
            if not isinstance(event, dict):
                raise ValueError("invalid raw event")
            if event.get("type") == "suite" and event.get("event") == "started":
                metadata = event.get("nextest", {})
                alias = f'{metadata.get("crate")}::{metadata.get("test_binary")}'
                if alias not in suite_aliases:
                    raise ValueError("unknown suite frame")
                if alias in frames and not frames[alias]["closed"]:
                    raise ValueError("overlapping suite frames")
                frames[alias] = {"closed": False, "outcomes": {}}
            if event.get("type") == "suite" and event.get("event") in ("ok", "failed"):
                summary = suite_ignored_count(line)
                if summary is None or summary[0] not in suite_aliases:
                    raise ValueError("invalid terminal suite summary")
                frame = frames.setdefault(summary[0], {"closed": False, "outcomes": {}})
                if frame["closed"]:
                    raise ValueError("duplicate suite summary")
                frame["closed"] = True
                summaries.append((summary[0], event, frame["outcomes"]))
            if event.get("type") != "test":
                continue
            if event.get("event") not in (*TEST_OUTCOMES, "started"):
                raise ValueError("unknown terminal test outcome")
            name = event.get("name", "")
            alias, sep, test = name.partition("$")
            retry = RETRY_SUFFIX_RE.search(test)
            test = RETRY_SUFFIX_RE.sub("", test)
            identity = aliases.get((alias, test))
            if (sep and identity is not None and not members[identity]["active"] and
                    members[identity].get("unevaluated") and event["event"] in ("started", "ignored")):
                # nextest announces every test it skips as ignored, before and
                # regardless of the filter; such a test outside the filter is
                # not selection evidence. A reported pass or failure still is.
                continue
            if (not sep or identity is None or not members[identity]["active"] or
                    identity in resumed and not members[identity]["skipped"]):
                raise ValueError(f"unselected or resumed terminal event: {name}")
            frame = frames.setdefault(alias, {"closed": False, "outcomes": {}})
            if frame["closed"]:
                raise ValueError("test event outside an open suite frame")
            if event["event"] == "started":
                started.add(identity)
                continue
            if ((members[identity]["skipped"] and event["event"] != "ignored") or
                    (members[identity]["filter_known"] and not members[identity]["skipped"] and event["event"] == "ignored")):
                raise ValueError("terminal outcome disagrees with selection metadata")
            ordinal = int(retry.group()[1:]) if retry else 1
            previous = history.get(identity, [])
            if ordinal < 1 or (previous and (ordinal != previous[-1]["retry"] + 1 or previous[-1]["outcome"] != "failed")):
                raise ValueError(f"duplicate or invalid retry terminal: {name}")
            previous.append({"outcome": event["event"], "retry": ordinal, "event_line": line_number})
            history[identity] = previous
            outcomes[identity] = event["event"]
            frame["outcomes"][identity] = event["event"]
    for alias, summary, frame_outcomes in summaries:
        count = summary["ignored"]
        for field, outcome in (("passed", "ok"), ("failed", "failed")):
            if field in summary:
                observed_count = sum(value == outcome and members[identity]["alias"] == alias
                                     for identity, value in frame_outcomes.items())
                if type(summary[field]) is not int or summary[field] != observed_count:
                    raise ValueError(f"{field} suite total disagrees with raw outcomes")
        # Native suite totals count annotations, even with --run-ignored all or
        # expression filters. Only selection metadata identifies skipped tests.
        annotated = {identity for identity, meta in members.items() if meta["alias"] == alias and meta["ignored"]}
        legacy_observed = {identity for identity, outcome in outcomes.items()
                          if outcome == "ignored" and members[identity]["alias"] == alias and not members[identity]["annotation_known"]}
        if count != len(annotated | legacy_observed):
            raise ValueError("ignored summary cannot be reconciled to exact identities")
        ignored = {identity for identity, meta in members.items()
                   if meta["alias"] == alias and meta["active"] and meta["skipped"]}
        for identity in ignored:
            if identity in outcomes and outcomes[identity] != "ignored":
                raise ValueError("ignored inventory disagrees with execution")
            outcomes[identity] = "ignored"
    junit_path = directory / result["junit"]
    if result["junit"] not in ("junit.xml", f"junit-{index}.xml"):
        raise ValueError("unexpected JUnit path")
    junit_status = "absent"
    if junit_path.exists():
        xml = ET.parse(junit_path).getroot()
        if xml.tag not in ("testsuites", "testsuite"):
            raise ValueError("invalid JUnit root")
        junit, aborted = {}, set()
        for suite in xml.iter("testsuite"):
            for case in suite.findall("testcase"):
                identity = (suite.get("name"), case.get("name"))
                if identity not in members or identity in junit:
                    raise ValueError("unknown or duplicate JUnit identity")
                junit[identity] = ("failed" if case.find("failure") is not None or case.find("error") is not None
                                   else "ignored" if case.find("skipped") is not None else "ok")
                if any(node.get("type") == "test abort" for node in case.findall("failure") + case.findall("error")):
                    aborted.add(identity)
        if len(list(xml.iter("testcase"))) != len(junit):
            raise ValueError("unmapped JUnit cases")
        # nextest may finish cancellation bookkeeping after stdout capture was
        # interrupted. Preserve corroborated passes and expose those failures
        # explicitly, without inventing a terminal event or successful child.
        extra = junit.keys() - outcomes.keys()
        if extra:
            if (result["native_exit_code"] in (None, 0) or result["exit_code"] == 0 or
                    not extra <= aborted & started or any(
                        not members[i]["active"] or members[i]["skipped"] or i in resumed for i in extra)):
                raise ValueError("unexplained JUnit outcomes absent from raw events")
            outcomes.update({identity: "failed" for identity in extra})
        # Nextest omits ignored cases in JUnit; either omission or explicit skipped is valid.
        expected = {identity: outcome for identity, outcome in outcomes.items() if outcome != "ignored"}
        if {i: o for i, o in junit.items() if o != "ignored"} != expected or any(
                outcomes.get(i) != o for i, o in junit.items()):
            raise ValueError("JUnit and raw outcomes disagree")
        junit_status = "validated-partial" if extra else "validated"
    return outcomes, history, junit_status


class Evidence:
    """One invocation's memoized validation of direct execution references."""
    def __init__(self, tree: Path, current: dict):
        self.tree, self.current = tree, current
        self.cache = {}

    def read(self, reference: str):
        if reference in self.cache:
            value = self.cache[reference]
            if isinstance(value, Exception):
                # Do not grow a cached exception's traceback once per test.
                raise ValueError(str(value)) from None
            return value
        try:
            value = self._read(reference)
        except (OSError, ValueError, KeyError, TypeError, IndexError, AttributeError, ET.ParseError) as error:
            self.cache[reference] = error
            raise
        self.cache[reference] = value
        return value

    def _read(self, reference: str):
        parts = Path(reference).parts
        if not (len(parts) == 2 and parts[0] == "attempts" or
                len(parts) == 4 and parts[0] == "changed" and KEY_RE.fullmatch(parts[1]) and parts[2] == "attempts"):
            raise ValueError("invalid attempt reference")
        if not re.fullmatch(r"[0-9a-f]{32}", parts[-1]):
            raise ValueError("invalid attempt ID")
        directory = self.tree / reference
        if directory.resolve() != directory.absolute():
            raise ValueError("attempt reference follows a symlink")
        receipt = strict_json((directory / "run.json").read_text())
        if type(receipt.get("receipt_schema")) is not int or receipt["receipt_schema"] not in (1, 2, 3) or receipt.get("attempt_id") != directory.name:
            raise ValueError("unsupported or mismatched receipt")
        if receipt.get("exit_code") is not None and type(receipt["exit_code"]) is not int:
            raise ValueError("invalid receipt exit status")
        if receipt.get("kind") != "execution" or any(
                field not in receipt or receipt[field] != self.current[field] for field in COMPATIBILITY_FIELDS):
            raise ValueError("incompatible attempt evidence")
        expected_plan = parts[1] if len(parts) == 4 else None
        if receipt["plan_key"] != expected_plan or (expected_plan is not None and
                plan_key(receipt["selections"]) != expected_plan) or (
                expected_plan is None and receipt["selections"] != [["--workspace"]]):
            raise ValueError("mismatched plan identity")
        if strict_json((directory / "test-stack.json").read_text()) != receipt["test_stack"]:
            raise ValueError("stack evidence disagrees with receipt")
        inventories = receipt_inventories(directory, receipt)
        resumed = identity_set(receipt["resumed_tests"])
        results = {}
        for result in receipt["results"]:
            index = result["selection_index"]
            if type(index) is not int or index in results or not 1 <= index <= len(inventories):
                raise ValueError("duplicate or invalid result selection")
            validate_result_config(directory, receipt, result, resumed, inventories[index - 1])
            outcomes, history, junit = selection_evidence(directory, result, inventories[index - 1], resumed)
            results[index] = (outcomes, history, junit)
        return receipt, inventories, results

    def credit(self, row: dict):
        receipt, inventories, results = self.read(row["attempt"])
        identity = (row["binary_id"], row["test"])
        if type(row["selection_index"]) is not int or type(row["event_line"]) is not int:
            raise ValueError("invalid event reference")
        outcomes, history, _ = results[row["selection_index"]]
        last_index = max(index for index, (outcomes, _, _) in results.items()
                         if identity in outcomes and outcomes[identity] != "ignored")
        if row["selection_index"] != last_index:
            raise ValueError("pass reference was superseded in this attempt")
        if outcomes.get(identity) != "ok" or history[identity][-1]["event_line"] != row["event_line"]:
            raise ValueError("pass reference does not identify a final raw pass")
        return identity


def eligible_credits(record: Path, evidence: Evidence):
    latest, errors, references = {}, [], set()
    if record.exists():
        for line in record.read_text().splitlines():
            try:
                row = strict_json(line)
                identity = (row["binary_id"], row["test"])
                if not all(isinstance(x, str) and x for x in identity):
                    raise ValueError("invalid journal identity")
                if "attempt" in row:
                    reference = (row["attempt"], row["selection_index"], row["event_line"])
                    if reference in references:
                        raise ValueError("duplicate journal event reference")
                    references.add(reference)
                latest[identity] = row
            except (ValueError, KeyError, TypeError, AttributeError):
                # Unknown malformed records could hide a later failure. Drop
                # earlier credit, but allow fresh evidence appended afterwards.
                latest.clear()
                errors.append("malformed or duplicate shared journal record")
                continue
    credits = {}
    for identity, row in latest.items():
        if row.get("outcome", "ok") != "ok":
            continue
        try:
            if evidence.credit(row) != identity:
                raise ValueError("journal identity mismatch")
            credits[identity] = row
        except (OSError, ValueError, KeyError, TypeError, IndexError, AttributeError, ET.ParseError) as error:
            errors.append(f"{identity}: {error}")
    return credits, errors


def coverage_report(directory: Path, receipt: dict, credits: dict):
    categories = {name: set() for name in CATEGORIES}
    report = {"coverage_schema": 1, "attempt_id": receipt["attempt_id"],
              "tree_key": receipt["tree_key"], "plan_key": receipt["plan_key"], "kind": "execution",
              "membership_complete": False, "complete": False, "errors": [], "active": [], "inactive_filtered": [],
              "categories": {}, "resume_sources": [], "selections": []}
    active, inactive, executed, failed, ignored, unfinished = (set() for _ in range(6))
    try:
        inventories = receipt_inventories(directory, receipt)
        report["membership_complete"] = True
        resumed = identity_set(receipt["resumed_tests"])
        for members in inventories:
            active.update(i for i, meta in members.items() if meta["active"])
            inactive.update(i for i, meta in members.items() if not meta["active"])
        if not resumed <= active or not resumed <= credits.keys():
            raise ValueError("resumed membership has no eligible pass reference")
        results = {result["selection_index"]: result for result in receipt["results"]}
        if len(results) != len(receipt["results"]) or not set(results) <= set(range(1, len(inventories) + 1)):
            raise ValueError("duplicate or invalid result selection")
        all_obligations = True
        for index, members in enumerate(inventories, 1):
            selected = {i for i, meta in members.items() if meta["active"]}
            outcomes, history, junit = {}, {}, "absent"
            result = results.get(index)
            if result is not None:
                try:
                    validate_result_config(directory, receipt, result, resumed, members)
                    outcomes, history, junit = selection_evidence(directory, result, members, resumed)
                except (OSError, ValueError, KeyError, TypeError, AttributeError, ET.ParseError) as error:
                    report["errors"].append(f"selection {index}: {error}")
            executed.update(i for i, o in outcomes.items() if o == "ok")
            failed.update(i for i, o in outcomes.items() if o == "failed")
            ignored.update(i for i, o in outcomes.items() if o == "ignored")
            missing = selected - outcomes.keys() - resumed
            unfinished.update(missing)
            if (missing or result is None or result["native_exit_code"] != 0 or
                    result["exit_code"] != 0 or not result["finished_at"]):
                all_obligations = False
            report["selections"].append({"selection_index": index, "evidence_attempt": receipt["attempt_id"], "active": sorted(selected),
                "unfinished": sorted(missing), "native_exit_code": result["native_exit_code"] if result else None,
                "junit": junit, "outcomes": [{"identity": identity, "outcome": outcome,
                "source": "raw" if identity in history else "junit" if outcome == "failed" else "suite-summary",
                "events": history.get(identity, [])} for identity, outcome in sorted(outcomes.items())]})
        categories["failed"] = failed
        categories["unfinished"] = unfinished - failed
        categories["executed-passed"] = executed - failed - unfinished
        categories["resumed-passed"] = resumed - failed - executed - unfinished
        categories["ignored"] = ignored - failed - executed - resumed - unfinished
        report["resume_sources"] = [credits[i] for i in sorted(resumed)]
        report["complete"] = all_obligations and not failed and not report["errors"] and receipt["exit_code"] == 0 and bool(receipt["finished_at"])
    except (OSError, ValueError, KeyError, TypeError, IndexError, AttributeError, ET.ParseError) as error:
        report["errors"].append(str(error))
        # Discovery itself may be interrupted. Preserve the identities we can
        # still prove; membership_complete=false distinguishes unknown remainder.
        if not report["membership_complete"]:
            for index in range(1, len(receipt["selections"]) + 1):
                try:
                    members, _ = load_inventory(directory, index)
                    if set(members) != identity_set(receipt["selection_membership"][index - 1]):
                        continue
                    active.update(i for i, meta in members.items() if meta["active"])
                    inactive.update(i for i, meta in members.items() if not meta["active"])
                except (OSError, ValueError, KeyError, TypeError, IndexError, AttributeError):
                    continue
    categories["unfinished"].update(active - set().union(*categories.values()))
    report.update(active=sorted(active), inactive_filtered=sorted(inactive - active),
                  categories={name: sorted(rows) for name, rows in categories.items()})
    return report


def parse_recorded_event(
    line: str, binary_ids: dict[tuple[str, str], str]
) -> tuple[str, str, str] | None:
    """Return (binary_id, test, outcome) for a pass or failure event, else None."""
    try:
        event = json.loads(line)
    except json.JSONDecodeError:
        return None
    if not isinstance(event, dict) or event.get("type") != "test":
        return None
    outcome = event.get("event")
    if outcome not in RECORDED_OUTCOMES:
        return None
    suite, separator, test = event.get("name", "").partition("$")
    if not separator or not suite or not test:
        raise RuntimeError(f"unexpected nextest test identifier: {event.get('name')!r}")
    test = RETRY_SUFFIX_RE.sub("", test)
    binary_id = binary_ids.get((suite, test))
    if binary_id is None:
        raise RuntimeError(f"nextest test identifier was not listed: {event.get('name')!r}")
    return binary_id, test, outcome


def record_line(binary_id: str, test: str, outcome: str) -> str:
    item: dict[str, str] = {"binary_id": binary_id, "test": test}
    if outcome != "ok":
        item["outcome"] = outcome
    return json.dumps(item) + "\n"


def test_outcome(line: str) -> tuple[str, str] | None:
    """Return (test identifier without retry suffix, outcome) for a final test event."""
    try:
        event = json.loads(line)
    except json.JSONDecodeError:
        return None
    if not isinstance(event, dict) or event.get("type") != "test":
        return None
    outcome = event.get("event")
    if outcome not in TEST_OUTCOMES:
        return None
    return RETRY_SUFFIX_RE.sub("", event.get("name", "")), outcome


def suite_ignored_count(line: str) -> tuple[str, int] | None:
    """Read a completed libtest-json-plus suite's ignored total and identity."""
    try:
        event = json.loads(line)
    except json.JSONDecodeError:
        return None
    if not isinstance(event, dict) or event.get("type") != "suite":
        return None
    if event.get("event") not in ("ok", "failed"):
        return None
    metadata = event.get("nextest")
    ignored = event.get("ignored")
    if not isinstance(metadata, dict) or type(ignored) is not int or ignored < 0:
        return None
    crate, binary = metadata.get("crate"), metadata.get("test_binary")
    if not isinstance(crate, str) or not crate or not isinstance(binary, str) or not binary:
        return None
    return f"{crate}::{binary}", ignored


def tally(
    outcomes: dict[str, str], suite_ignored: dict[str, int] | None = None
) -> dict[str, int]:
    counts = {"passed": 0, "failed": 0, "ignored": 0}
    individual_ignored: dict[str, int] = {}
    for name, outcome in outcomes.items():
        counts["passed" if outcome == "ok" else outcome] += 1
        if outcome == "ignored":
            suite = name.partition("$")[0]
            individual_ignored[suite] = individual_ignored.get(suite, 0) + 1
    # Nextest can omit individual ignored events. Fill only the shortfall for
    # each completed suite; unfinished suites keep their individual counts.
    # filtered_out (including resumed tests) is deliberately not an ignored count.
    for suite, ignored in (suite_ignored or {}).items():
        counts["ignored"] += max(0, ignored - individual_ignored.get(suite, 0))
    return counts


def split_plans(plans: list[str] | None) -> list[list[str]]:
    return [shlex.split(plan) for plan in plans or []]


def plan_key(plans: list[list[str]]) -> str:
    encoded = json.dumps([" ".join(plan) for plan in plans]).encode()
    return hashlib.sha256(encoded).hexdigest()


def summary_line(label: str, counts: dict[str, int], resumed: int,
                 env: dict[str, str] | None = None) -> str:
    return (
        f"[{label}] summary: {counts['passed']} passed, {counts['failed']} failed, "
        f"{counts['ignored']} skipped/ignored, {resumed} resumed "
        "(tests already passed for this tree); "
        f"{timeout_description(os.environ if env is None else env)}"
    )


POSTGRES_URL_ENV = "INTENT_STORE_TEST_PG_URL"
# Crates whose Postgres suites run in intentd CI's store-postgres-* jobs, plus
# the store's Postgres binaries and module (its *_lint binaries build and run
# without Postgres).
POSTGRES_CRATES = frozenset({
    "intentd-server",
    "intentd-router",
    "intent-accounts",
    "intent-repo-engine",
    "intentd-repos",
})
POSTGRES_STORE_BINARY_RE = re.compile(r"intent-store::(postgres_backend(?!\w*_lint)\w*|postgres_neki)")


def needs_postgres(binary_id: str, test: str) -> bool:
    if binary_id.partition("::")[0] in POSTGRES_CRATES:
        return True
    if binary_id == "intent-store":
        return test.startswith("postgres::")
    return POSTGRES_STORE_BINARY_RE.fullmatch(binary_id) is not None


def postgres_report(categories: dict, env: dict) -> dict:
    """How many selected tests need Postgres and how many ran against one.

    `make ... PG=1` sets INTENT_STORE_TEST_PG_URL; without it those tests
    skip and pass, so a run without a database ran none of them.
    """
    on = bool(env.get(POSTGRES_URL_ENV))
    need = {tuple(i) for rows in categories.values() for i in rows if needs_postgres(*i)}
    ran = {tuple(i) for name in ("executed-passed", "failed") for i in categories.get(name, ())} & need
    return {"on": on, "need": len(need), "ran": len(ran) if on else 0}


def postgres_line(label: str, report: dict) -> str:
    return (f"[{label}] postgres: {'on' if report['on'] else 'off'} "
            f"({report['need']} tests need it, {report['ran']} ran)")


def utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def write_atomic(path: Path, text: str) -> None:
    temporary = path.with_suffix(".tmp")
    temporary.write_text(text, encoding="utf-8")
    temporary.replace(path)


def write_tool_config(
    path: Path,
    cache_dir: Path,
    profile: str,
    junit: str = "junit.xml",
    *, passed: set[tuple[str, str]] | None = None,
) -> None:
    lines = [
        "[store]",
        f"dir = {json.dumps(str(cache_dir))}",
        f"[profile.{profile}]",
        'inherits = "default"',
    ]
    lines.extend([f"[profile.{profile}.junit]", f"path = {json.dumps(junit)}", ""])
    if passed:
        # Profile-specific group assignment precedes inherited project groups.
        # Only resumed tests are reassigned, and none of those will execute.
        # Default filters and all settings for executed tests remain inherited.
        lines[0:0] = [f"nextest-version = {json.dumps(RESUME_NEXTEST_VERSION)}"]
        lines.extend([f"[test-groups.{json.dumps(RESUME_GROUP)}]", "max-threads = 1",
                      f"[[profile.{profile}.overrides]]",
                      f"filter = {json.dumps(f'not ({remaining_filter(passed)})')}",
                      f"test-group = {json.dumps(RESUME_GROUP)}", ""])
    write_atomic(path, "\n".join(lines))


def nextest_env() -> dict[str, str]:
    env = os.environ.copy()
    env["NEXTEST_EXPERIMENTAL_LIBTEST_JSON"] = "1"
    # nextest draws its progress bar on stderr whenever stderr is a TTY; under a
    # PTY-backed script runner that fills the captured output with redraws.
    env.setdefault("NEXTEST_HIDE_PROGRESS_BAR", "1")
    return env


def invalidate_completion_markers(run_dir: Path) -> None:
    """Remove the tree-level `complete` and every planned `changed/*/complete`.

    A marker only proves that the tests it covered passed on this tree as far as
    the shared passed.jsonl records them. Once a failure is observed, or once the
    journal is about to be truncated, that evidence is gone for every run on the
    tree, so no marker may outlive it.
    """
    (run_dir / "complete").unlink(missing_ok=True)
    changed = run_dir / "changed"
    if changed.is_dir():
        for marker in changed.glob("*/complete"):
            marker.unlink(missing_ok=True)


def is_json_event(line: str) -> bool:
    """True for a machine event line; the events file keeps it, the terminal does not.

    nextest prints its readable PASS/FAIL lines and summary on stderr, which the
    runner inherits. Echoing thousands of stdout events made callers pipe the
    gate through `tail`, hiding its exit code. Anything else on stdout still
    reaches the terminal.
    """
    if not line.lstrip().startswith("{"):
        return False
    try:
        return isinstance(json.loads(line), dict)
    except ValueError:
        return False


def stream_nextest(
    command: list[str],
    cwd: Path,
    env: dict[str, str],
    binary_ids: dict[tuple[str, str], str],
    descriptor: int,
    outcomes: dict[str, str],
    suite_ignored: dict[str, int],
    run_dir: Path,
    events,
    result: dict[str, object],
) -> int:
    process = subprocess.Popen(command, cwd=cwd, env=env, text=True, stdout=subprocess.PIPE)
    assert process.stdout is not None
    try:
        for line_number, line in enumerate(process.stdout, 1):
            events.write(line)
            events.flush()
            if not is_json_event(line):
                sys.stdout.write(line)
                sys.stdout.flush()
            outcome = test_outcome(line)
            if outcome is not None:
                outcomes[outcome[0]] = outcome[1]
            ignored = suite_ignored_count(line)
            if ignored is not None:
                suite_ignored[ignored[0]] = ignored[1]
            recorded = parse_recorded_event(line, binary_ids)
            if recorded is not None:
                if recorded[2] != "ok":
                    # Persist the invalidation at the moment of failure, before the
                    # journal line, so an interrupt cannot leave a marker resting on
                    # a pass this failure has just superseded.
                    invalidate_completion_markers(run_dir)
                row = json.loads(record_line(*recorded))
                row.update(attempt=str(Path(events.name).parent.relative_to(run_dir)),
                           selection_index=result["selection_index"], event_line=line_number)
                os.write(descriptor, (json.dumps(row) + "\n").encode())
        status = process.wait()
        result.update(native_exit_code=status, finished_at=utc_now())
        return status
    except BaseException:
        process.terminate()
        result.update(native_exit_code=process.wait(), finished_at=utc_now())
        raise


def completed_attempt(record_dir: Path) -> str | None:
    """Only new markers point to receipts; legacy markers have no attempt ID."""
    value = (record_dir / "complete").read_text(encoding="utf-8").strip()
    return value if re.fullmatch(r"[0-9a-f]{32}", value) else None



class Terminated(BaseException):
    """Raised by the SIGTERM handler so `finally` blocks run before the runner exits."""

    def __init__(self, signum: int) -> None:
        super().__init__(f"terminated by signal {signum}")
        self.signum = signum


@contextlib.contextmanager
def terminate_on_signal():
    if threading.current_thread() is not threading.main_thread():
        yield
        return

    def handler(signum, _frame):
        raise Terminated(signum)

    previous = signal.signal(signal.SIGTERM, handler)
    try:
        yield
    finally:
        signal.signal(signal.SIGTERM, previous)


HANDLED_ERROR_EXIT = 2


def failure_exit_code(error: BaseException) -> int:
    """The process exit code an exception escaping the nextest phase produces."""
    if isinstance(error, subprocess.CalledProcessError):
        return error.returncode
    if isinstance(error, KeyboardInterrupt):
        return 130
    if isinstance(error, Terminated):
        return 128 + error.signum
    if isinstance(error, (OSError, RuntimeError)):
        return HANDLED_ERROR_EXIT
    # Anything else propagates unhandled, which exits the interpreter with 1.
    return 1


def isolated_output_args(cwd: Path, config: list[str], env: dict[str, str]) -> list[str]:
    """Keep another checkout's Cargo writer out of this gate's executable paths.

    Resolve both output roots through Cargo so config includes and environment
    precedence remain Cargo's responsibility. Keep the chosen storage volumes,
    but use a stable per-checkout child for warm builds across repeated gates.
    A separate build-dir must be isolated too: it contains the test executables.
    """
    metadata = json.loads(run(
        ["cargo", "metadata", "--no-deps", "--format-version", "1", *config], cwd, env
    ))
    owner = hashlib.sha256(os.fsencode(cwd.resolve())).hexdigest()
    def owned(key: str) -> str:
        path = metadata[key]
        if not isinstance(path, str) or not Path(path).is_absolute():
            raise RuntimeError(f"Cargo metadata returned an invalid {key}: {path!r}")
        root = Path(path).resolve()
        # Reusing a printed output path must not keep nesting intent-gates.
        if root.parent.name == "intent-gates" and KEY_RE.fullmatch(root.name):
            root = root.parent.parent
        return str(root / "intent-gates" / owner)
    target = owned("target_directory")
    build = owned("build_directory") if "build_directory" in metadata else target
    return ["--target-dir", target, "--config", f"build.build-dir={json.dumps(build, ensure_ascii=False)}"]


# Cargo names hashed outputs `<crate>-<16 hex>` and never deletes superseded ones.
HASHED_OUTPUT_RE = re.compile(r"^(?P<stem>[A-Za-z0-9_]+)-(?P<digest>[0-9a-f]{16})$")
STALE_COMPANIONS = (".d", ".dwp", ".dSYM")


def gate_output_roots(output_args: list[str]) -> list[Path]:
    """The gate-owned intent-gates/<owner> roots named by isolated_output_args."""
    roots = []
    for flag, value in zip(output_args, output_args[1:]):
        if flag == "--target-dir":
            roots.append(Path(value))
        elif flag == "--config" and value.startswith("build.build-dir="):
            roots.append(Path(json.loads(value.split("=", 1)[1])))
    return [root for root in dict.fromkeys(roots)
            if root.is_absolute() and root.parent.name == "intent-gates" and KEY_RE.fullmatch(root.name)]


def acquire_gate_lock(output_args: list[str]) -> int | None:
    """Hold a shared lock while this gate may execute its outputs.

    Pruning takes it exclusively, so one gate never deletes executables that
    another gate of the same checkout is still about to start.
    """
    roots = gate_output_roots(output_args)
    if not roots or fcntl is None:
        return None
    # Lock the directory itself: a lock file would be an untracked tree input
    # when the target directory lives unignored inside the checkout.
    # No lock only means no pruning; Cargo reports unusable outputs itself.
    # The lock also stamps the tree as in use, keeping gate_storage sweeps away.
    # A separate build-dir tree holds the test executables, so lock it too: a
    # sweep of its intent-gates parent must not see it idle mid-gate.
    descriptor = gate_storage.lock_shared(roots[0])
    if descriptor is not None and len(roots) > 1:
        try:
            extras = [extra for extra in map(gate_storage.lock_shared, roots[1:]) if extra is not None]
        except BaseException:
            gate_storage.release(descriptor)
            raise
        if extras:
            EXTRA_GATE_LOCKS[descriptor] = extras
    return descriptor


# Shared locks on further output roots, keyed by the primary gate-lock descriptor.
EXTRA_GATE_LOCKS: dict[int, list[int]] = {}


def release_gate_lock(descriptor: int | None) -> None:
    """Stamp the trees as just used (idle time starts now) and drop the gate locks."""
    if descriptor is None:
        return
    try:
        for extra in EXTRA_GATE_LOCKS.pop(descriptor, []):
            gate_storage.release(extra)
    finally:
        gate_storage.release(descriptor)


def apply_storage_policy(output_args: list[str], label: str) -> None:
    """Before building: cap this checkout's tree and reclaim idle trees on low disk."""
    gate_storage.before_build(gate_output_roots(output_args), label)


def whole_workspace(selections: list[list[str]]) -> bool:
    """Whether every selection resolves features like a full `--workspace` build.

    Extra Cargo features (FEATURES=...) build different test executables, so
    such a run must keep the default build's executables, as a package scope does.
    """
    return all("--workspace" in selection and not any(
        arg in ("-p", "--package", "-F", "--features", "--all-features")
        or arg.startswith(("--package=", "-p", "--features=", "-F"))
        for arg in selection) for selection in selections)


# Cargo feature names (optionally `package/feature`), separated by commas or spaces.
FEATURES_RE = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_+./-]*(?:[ ,]+[A-Za-z0-9_][A-Za-z0-9_+./-]*)*")


def cargo_features(value: str) -> str:
    """--features: one Cargo feature list, normalized to comma-separated."""
    value = value.strip(" ,")
    if not FEATURES_RE.fullmatch(value):
        raise argparse.ArgumentTypeError(
            f"expected Cargo features such as 'intent-store/postgres', got {value!r}")
    return ",".join(part for part in re.split(r"[ ,]+", value) if part)


def selection_features(selections: list[list[str]]) -> list[str]:
    """The Cargo feature arguments of every selection, normalized for the tree key."""
    found: set[str] = set()
    for selection in selections:
        args = iter(selection)
        for arg in args:
            if arg in ("--features", "-F"):
                found.update(f"feature:{name}" for name in re.split(r"[ ,]+", next(args, "")) if name)
            elif arg.startswith(("--features=", "-F")):
                value = arg.split("=", 1)[1] if arg.startswith("--features=") else arg[2:].removeprefix("=")
                found.update(f"feature:{name}" for name in re.split(r"[ ,]+", value) if name)
            elif arg in ("--all-features", "--no-default-features"):
                found.add(arg)
    return sorted(found)


def filterset_selection(filterset: str, features: str | None = None) -> list[str]:
    """The one workspace selection for --filterset, with --features when asked."""
    return ["--workspace", *(["--features", features] if features else []), "-E", filterset]


NO_MATCH_HINT = ("check the filter (test names include their module path, "
                 "e.g. test(=module::name) or test(/name$/)); a test behind a Cargo "
                 "feature needs it enabled, e.g. FEATURES=intent-store/postgres")


def _load_required_features():
    try:
        if __package__:
            from . import required_features
        else:
            import required_features
        return required_features
    except ImportError:
        return None


def auto_required_features(
    intentd_dir: Path, filterset: str, features: str | None
) -> tuple[list[str], list[str]]:
    helper = _load_required_features()
    if helper is None:
        return [], []
    return helper.auto_features_for_filterset(intentd_dir, filterset, features)


def add_features_to_selection(selection: list[str], extra: list[str]) -> list[str]:
    helper = _load_required_features()
    if helper is None:
        return list(selection)
    return helper.add_features_to_selection(selection, extra)


def no_match_hint(intentd_dir: Path, selection: list[str], env: dict[str, str] | None = None) -> str:
    helper = _load_required_features()
    if helper is not None:
        hint = helper.missing_features_hint(intentd_dir, selection, env=env)
        if hint:
            return hint
    return NO_MATCH_HINT


def open_paths(candidates: list[Path]) -> set[str] | None:
    """Resolved paths any inspectable process has open or is executing; None if unknown."""
    proc = Path("/proc")
    if (proc / "self" / "fd").is_dir():
        found = set()
        for pid in proc.iterdir():
            if not pid.name.isdigit():
                continue
            links = [pid / "exe"]
            with contextlib.suppress(OSError):
                links.extend((pid / "fd").iterdir())
            for link in links:
                with contextlib.suppress(OSError):
                    found.add(os.readlink(link).removesuffix(" (deleted)"))
        return found
    if shutil.which("lsof") is None or not candidates:
        return None if candidates else set()
    result = subprocess.run(["lsof", "-w", "-Fn", "--", *map(str, candidates)],
                            capture_output=True, text=True, check=False)
    if result.returncode not in (0, 1):
        return None
    return {line[1:] for line in result.stdout.splitlines() if line.startswith("n")}


def is_test_unit(profile: Path, stem: str, digest: str) -> bool:
    """Only Cargo's own fingerprint may classify a hashed output as a test executable."""
    units = [path for path in (profile / ".fingerprint").glob(f"*-{digest}") if path.is_dir()]
    if len(units) != 1:
        return False
    kinds = [name.removesuffix(".json") for name in os.listdir(units[0])
             if not name.startswith("dep-") and name != "invoked.timestamp"]
    for kind in kinds:
        match = re.fullmatch(r"test-(?:lib|bin|integration-test)-(.+)", kind)
        if not match or match[1].replace("-", "_") != stem:
            return False
    return bool(kinds)


def path_size(path: Path) -> int:
    if path.is_dir() and not path.is_symlink():
        return sum(item.lstat().st_size for item in path.rglob("*") if not item.is_dir())
    return path.lstat().st_size


def prune_stale_executables(output_args: list[str], listings: list[str],
                            held_lock: int | None, label: str, keep_previous: bool = False) -> int:
    """Delete superseded builds of this run's listed test executables; return bytes freed.

    Only `<deps>/<stem>-<hash>` siblings of a listed executable are candidates,
    inside the gate's own output roots, classified as test units by Cargo's
    fingerprint, singly linked, and not open. Every gate of this checkout and
    Cargo's build lock must be idle. Failures leave files in place.

    Package-scoped selections resolve features differently from a whole-workspace
    build, so the same target alternates between two hashes; keep_previous keeps
    the newest other hash per target so switching modes stays warm.
    """
    roots = [root.resolve() for root in gate_output_roots(output_args)]
    if not roots or fcntl is None:
        return 0
    current: dict[Path, dict[str, set[str]]] = {}
    for listing in listings:
        for suite in json.loads(listing).get("rust-suites", {}).values():
            path = suite.get("binary-path")
            if not isinstance(path, str) or not Path(path).is_absolute():
                continue
            path = Path(path).resolve()
            match = HASHED_OUTPUT_RE.fullmatch(path.name)
            if (match and path.parent.name == "deps"
                    and any(path.is_relative_to(root) for root in roots)):
                current.setdefault(path.parent, {}).setdefault(match["stem"], set()).add(path.name)
    if not current:
        return 0
    lock = held_lock if held_lock is not None else os.open(roots[0], os.O_RDONLY | os.O_DIRECTORY)
    removed = freed = 0
    try:
        # Restamp first: a sweep that wins the lock below re-checks the stamp.
        gate_storage.stamp(lock)
        fcntl.flock(lock, fcntl.LOCK_UN)
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print(f"[{label}] stale executables kept: another gate of this checkout is running", flush=True)
            return 0
        for deps, stems in sorted(current.items()):
            profile = deps.parent
            with contextlib.ExitStack() as stack:
                try:
                    cargo_lock = stack.enter_context((profile / ".cargo-lock").open("rb"))
                    fcntl.flock(cargo_lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    print(f"[{label}] stale executables kept: Cargo build lock is held for {profile}", flush=True)
                    continue
                except OSError:
                    continue
                candidates = []
                for entry in deps.iterdir():
                    match = HASHED_OUTPUT_RE.fullmatch(entry.name)
                    if (not match or entry.name in stems.get(match["stem"], {entry.name})
                            or entry.is_symlink() or not entry.is_file()):
                        continue
                    if entry.stat().st_nlink == 1 and is_test_unit(profile, match["stem"], match["digest"]):
                        candidates.append(entry)
                if keep_previous:
                    newest: dict[str, Path] = {}
                    for entry in candidates:
                        stem = HASHED_OUTPUT_RE.fullmatch(entry.name)["stem"]
                        if stem not in newest or entry.stat().st_mtime > newest[stem].stat().st_mtime:
                            newest[stem] = entry
                    candidates = [entry for entry in candidates if entry not in newest.values()]
                if not candidates:
                    continue
                busy = open_paths(candidates)
                if busy is None:
                    print(f"[{label}] stale executables kept: cannot check which files are open", flush=True)
                    return freed
                for entry in sorted(candidates):
                    if str(entry) in busy:
                        continue
                    for path in [entry, *(entry.with_name(entry.name + suffix) for suffix in STALE_COMPANIONS)]:
                        if not path.exists() and not path.is_symlink():
                            continue
                        size = path_size(path)
                        if path.is_dir() and not path.is_symlink():
                            shutil.rmtree(path)
                        else:
                            path.unlink()
                        freed += size
                    removed += 1
    finally:
        if held_lock is None:
            os.close(lock)
    if removed:
        print(f"[{label}] removed {removed} superseded test executable(s), "
              f"{freed / (1 << 20):.1f} MiB freed", flush=True)
    return freed


def apply_callback_fixture_env(
    env: dict[str, str], fixture_identity: dict[str, str], label: str
) -> None:
    """Populate the child test environment for a verified callback fixture."""
    env[CALLBACK_FIXTURE_ENV] = fixture_identity["root"]
    # Keep the guarantee the refused-NODE_OPTIONS preflight gave: fixture
    # runs never carry a host Node preload, so resume evidence stays comparable.
    if env.pop("NODE_OPTIONS", None):
        print(f"[{label}] callback fixture: NODE_OPTIONS cleared for this test run",
              file=sys.stderr, flush=True)
    node = Path(fixture_identity.get("node", ""))
    active = shutil.which("node", path=env.get("PATH", os.defpath))
    if node.name and (active is None or Path(active).resolve() != node.resolve()):
        # The tests run the verified Node, not the shell's default one.
        env["PATH"] = f"{node.parent}{os.pathsep}{env.get('PATH', os.defpath)}"


def prepare_test_env(repo_root: Path, intentd_dir: Path, plans: list[list[str]], label: str):
    """Fixture preparation and child env shared by every runner mode (test, stress).

    Returns (env, callback fixture identity, transfer fixture identity, compact
    Cargo config args); the callback identity is None when the plans cannot need
    it or when a filterset defers the check until `cargo nextest list` inspects
    the matched runnable tests.
    """
    fixture_identity = (
        callback_fixture_identity(intentd_dir)
        if callback_fixture_mode(plans) == "always"
        else None
    )
    transfer_identity = transfer_fixture_identity(repo_root) if needs_transfer_fixture(plans) else None
    cargo_config = compact_config(intentd_dir)
    announce_compact()
    env = nextest_env()
    if fixture_identity is not None:
        apply_callback_fixture_env(env, fixture_identity, label)
    if transfer_identity is not None:
        env[TRANSFER_FIXTURE_ENV] = transfer_identity["root"]
    if cargo_config:
        env["CARGO_INCREMENTAL"] = "0"
    return env, fixture_identity, transfer_identity, cargo_config


def list_selection(
    selection: list[str],
    build_jobs: str,
    cargo_config: list[str],
    output_args: list[str],
    intentd_dir: Path,
    env: dict[str, str],
) -> tuple[str, str | None]:
    """List one selection (plus its --run-ignored all re-listing when needed)."""
    list_output = run(
        [
            "cargo", "nextest", "list", *selection,
            "--build-jobs", build_jobs,
            "--message-format", "json",
            *cargo_config, *output_args,
        ],
        intentd_dir,
        env,
    )
    relisted: str | None = None
    if ignored_filter_pending(list_output):
        relisted = run(
            [
                "cargo", "nextest", "list", *run_ignored_selection(selection),
                "--build-jobs", build_jobs,
                "--message-format", "json",
                *cargo_config, *output_args,
            ],
            intentd_dir,
            env,
        )
    return list_output, relisted


def run_nextest(args: argparse.Namespace) -> int:
    label = args.label
    no_fail_fast = args.no_fail_fast == "1"
    repo_root = Path(args.repo_root).resolve()
    intentd_dir = (repo_root / args.intentd_dir).resolve()
    cache_dir = Path(args.cache_dir).expanduser().resolve()
    plans = split_plans(args.plan)
    filterset = getattr(args, "filterset", None)
    if filterset:
        auto_features, auto_targets = auto_required_features(
            intentd_dir, filterset, getattr(args, "features", None)
        )
        if auto_features:
            print(f"[{label}] enabling FEATURES={','.join(auto_features)} "
                  f"(required by {', '.join(auto_targets)})", flush=True)
            plans = [add_features_to_selection(plan, auto_features) for plan in plans]
    callback_mode = callback_fixture_mode(plans)
    env, fixture_identity, transfer_identity, cargo_config = prepare_test_env(
        repo_root, intentd_dir, plans, label)
    prune(cache_dir)
    # Resolve before accepting resume evidence: unchanged config text can expand
    # to different paths (Cargo home templates or retargeted output symlinks).
    try:
        with terminate_on_signal():
            output_args = isolated_output_args(intentd_dir, cargo_config, env)
    except (OSError, RuntimeError, ValueError, subprocess.CalledProcessError,
            KeyboardInterrupt, Terminated) as error:
        print(f"[{label}] ERROR: resolving Cargo outputs: {error}", file=sys.stderr, flush=True)
        return failure_exit_code(error)
    print(f"[{label}] {timeout_description(env)}", flush=True)
    apply_storage_policy(output_args, label)
    gate_lock: int | None = None
    prelisted: list[tuple[str, str | None]] | None = None
    if callback_mode == "listing":
        # Inspect matched runnable tests before requiring the Linux x64 callback
        # fixture so targeted runs on arm64/macOS work for non-callback tests.
        prelisted = []
        try:
            with terminate_on_signal():
                gate_lock = acquire_gate_lock(output_args)
                for selection in plans:
                    list_output, relisted = list_selection(
                        selection, args.build_jobs, cargo_config, output_args, intentd_dir, env
                    )
                    if fixture_identity is None and listing_needs_callback_fixture(list_output):
                        fixture_identity = callback_fixture_identity(intentd_dir)
                        apply_callback_fixture_env(env, fixture_identity, label)
                    prelisted.append((list_output, relisted))
        except subprocess.CalledProcessError as error:
            release_gate_lock(gate_lock)
            print(f"[{label}] ERROR: {error}", file=sys.stderr, flush=True)
            return failure_exit_code(error)
        except (KeyboardInterrupt, Terminated) as error:
            release_gate_lock(gate_lock)
            print(f"[{label}] ERROR: interrupted: {error}", file=sys.stderr, flush=True)
            return failure_exit_code(error)
        except BaseException:
            release_gate_lock(gate_lock)
            raise
    try:
        features = selection_features(plans)
        key = tree_key(repo_root, intentd_dir, output_args, fixture_identity,
                       transfer_identity=transfer_identity, child_env=env, features=features)
        run_dir = cache_dir / key
        run_dir.mkdir(parents=True, exist_ok=True)
        os.utime(run_dir)
        if plans:
            plan_identity = plan_key(plans)
            scope_dir = run_dir / "changed" / plan_identity
            selections = plans
            scope = "every planned test"
        else:
            plan_identity = None
            scope_dir = run_dir
            selections = [["--workspace"]]
            scope = "the complete suite"
        # Receipt schema is independent of the resume fingerprint. Never migrate or
        # alias old per-plan files: they remain evidence of exactly what was saved.
        # Schema 3 stores exclusion identities in a tool group, keeping argv bounded.
        # Schemas 1/2 keep their original command/config validation.
        # Only this invocation writes its attempt; pruning still expires whole trees.
        profile = uuid.uuid4().hex
        store_dir = scope_dir / "attempts"
        record_dir = store_dir / profile
        record_dir.mkdir(parents=True)
        complete = scope_dir / "complete"
        results: list[dict[str, object]] = []
        resumed: set[tuple[str, str]] = set()
        run_record = {
            "cargo_features": features,
            "receipt_schema": 3, "attempt_id": profile, "kind": "execution",
            "label": label, "intentd": intentd_identity(intentd_dir),
            "base": args.base, "plans": [" ".join(plan) for plan in plans],
            "tree_key": key, "plan_key": plan_identity,
            "started_at": utc_now(), "finished_at": None, "exit_code": None,
            "cargo_output_args": output_args, "cargo_config_args": cargo_config,
            "resume_requested": args.resume == "1", "force": args.force == "1",
            "no_fail_fast": no_fail_fast, "build_jobs": args.build_jobs,
            "test_threads": args.test_threads, "test_stack": test_stack_identity(env),
            "test_timeout_multiplier": env.get(TIMEOUT_MULTIPLIER_ENV),
            "callback_fixture": fixture_identity, "transfer_fixture": transfer_identity,
            "resume_source_attempt": None, "resume_candidates": [], "resumed_tests": None,
            "selection_membership": [None for _ in selections],
            "selections": selections, "results": results,
            "skipped_resumed": 0, "passed": 0, "failed": 0, "ignored": 0,
        }
        if getattr(args, "optional_selections", None):
            run_record["optional_selections"] = sorted(args.optional_selections)

        def save_receipt() -> None:
            write_atomic(record_dir / "run.json", json.dumps(run_record, indent=2) + "\n")

        save_receipt()
    except BaseException:
        release_gate_lock(gate_lock)
        raise

    credits = {}

    def finalize(status: int | None) -> int | None:
        totals = {"passed": 0, "failed": 0, "ignored": 0}
        for result in results:
            for name in totals:
                totals[name] += int(result[name])
        run_record.update(totals, finished_at=utc_now(), exit_code=status,
                          skipped_resumed=len(resumed))
        if status != 0:
            partial = coverage_report(record_dir, run_record, credits)
            cancellation_rows = []
            for selection in partial["selections"]:
                for outcome in selection["outcomes"]:
                    if outcome["source"] == "junit" and outcome["outcome"] == "failed":
                        binary, test = outcome["identity"]
                        cancellation_rows.append({"binary_id": binary, "test": test, "outcome": "failed",
                            "failure_evidence": {"attempt": str(record_dir.relative_to(run_dir)),
                                "selection_index": selection["selection_index"], "source": "junit"}})
            if cancellation_rows:
                # These are failure-only invalidations, not raw pass references.
                # Append to the shared journal; historical attempts stay untouched.
                invalidate_completion_markers(run_dir)
                with (run_dir / "passed.jsonl").open("a", encoding="utf-8") as journal:
                    for row in cancellation_rows:
                        journal.write(json.dumps(row) + "\n")
        # Re-read at the decision point: a failure or damaged source observed
        # during execution must not leave a marker based on initial credit.
        try:
            final_credits, _ = eligible_credits(run_dir / "passed.jsonl", Evidence(run_dir, run_record))
        except OSError:
            final_credits = {}
        proof = coverage_report(record_dir, run_record, final_credits)
        if proof["complete"] and not set(map(tuple, proof["categories"]["executed-passed"])) <= final_credits.keys():
            proof["complete"] = False
            proof["errors"].append("executed passes no longer have current journal evidence")
        write_atomic(record_dir / "coverage.json", json.dumps(proof, indent=2) + "\n")
        run_record["postgres"] = postgres_report(proof["categories"], env)
        if status == 0 and not proof["complete"]:
            status = HANDLED_ERROR_EXIT
            run_record["exit_code"] = status
            print(f"[{label}] ERROR: coverage evidence is incomplete or inconsistent", file=sys.stderr, flush=True)
        save_receipt()
        if status == 0 and proof["complete"]:
            write_atomic(complete, profile + "\n")
            if resumed:
                print(f"resumed: skipped {len(resumed)} tests already passed for this tree", flush=True)
        summary = summary_line(label, totals, len(resumed), env)
        write_atomic(record_dir / "summary.txt", summary + "\n")
        print(postgres_line(label, run_record["postgres"]), flush=True)
        print(summary, flush=True)
        print(f"[{label}] record: {record_dir}", flush=True)
        return status

    # From the first `cargo nextest list` onwards every exit — failure,
    # KeyboardInterrupt or SIGTERM — leaves the summary/record lines and files.
    listings: list[str] = []
    listed_and_ran = False
    try:
        with terminate_on_signal():
            if gate_lock is None:
                gate_lock = acquire_gate_lock(output_args)
            write_atomic(record_dir / "test-stack.json", json.dumps(test_stack_identity(env), indent=2) + "\n")
            project_config = intentd_dir / ".config/nextest.toml"
            if project_config.is_file():
                (record_dir / "project-nextest.toml").write_bytes(project_config.read_bytes())
            record = run_dir / "passed.jsonl"
            outcomes_by_test = load_outcomes(record)
            recorded = {test for test, outcome in outcomes_by_test.items() if outcome == "ok"}
            failed_on_tree = len(outcomes_by_test) - len(recorded)
            resuming = args.resume == "1" and args.force != "1"
            resumed = recorded if resuming else set()
            run_record["resume_candidates"] = sorted(resumed)
            save_receipt()
            evidence = Evidence(run_dir, run_record)
            credits, rejected = eligible_credits(record, evidence) if resuming else ({}, [])
            resumed = set(credits)
            run_record["resume_candidates"] = sorted(resumed)
            run_record["rejected_resume_evidence"] = rejected
            if complete.is_file() and not failed_on_tree and resuming:
                try:
                    source_id = completed_attempt(scope_dir)
                    if source_id is None:
                        raise ValueError("legacy marker has no verifiable receipt")
                    source_dir = scope_dir / "attempts" / source_id
                    source, _, _ = evidence.read(str(source_dir.relative_to(run_dir)))
                    if source["selections"] != selections:
                        raise ValueError("completion selection arguments differ")
                    proof = coverage_report(source_dir, source, credits)
                    passed = set(map(tuple, proof["categories"]["executed-passed"])) | set(map(tuple, proof["categories"]["resumed-passed"]))
                    if not proof["complete"] or not passed <= credits.keys():
                        raise ValueError("completion evidence no longer validates")
                    for index in range(1, len(selections) + 1):
                        for name in (f"listing-{index}.json", ignored_listing_name(index)):
                            if (source_dir / name).exists():
                                (record_dir / name).write_bytes((source_dir / name).read_bytes())
                    proof.update(attempt_id=profile, kind="completed-resume", source_attempt=str(source_dir.relative_to(run_dir)))
                    proof["categories"]["executed-passed"] = []
                    proof["categories"]["resumed-passed"] = sorted(passed)
                    proof["resume_sources"] = [credits[i] for i in sorted(passed)]
                    write_atomic(record_dir / "coverage.json", json.dumps(proof, indent=2) + "\n")
                    run_record.update(kind="completed-resume", resume_source_attempt=source_id,
                                      resumed_tests=sorted(passed), selection_membership=source["selection_membership"],
                                      skipped_resumed=len(passed), finished_at=utc_now(), exit_code=0)
                    save_receipt()
                    print(f"resumed: skipped {len(passed)} tests already passed for this tree", flush=True)
                    print(f"[{label}] record: {record_dir}", flush=True)
                    return 0
                except (OSError, ValueError, KeyError, TypeError, IndexError, AttributeError, ET.ParseError):
                    pass
            # Failed/interrupted listing cannot leave a stale completion marker.
            complete.unlink(missing_ok=True)
            print(f"[{label}] isolated Cargo outputs: {shlex.join(output_args)}", flush=True)
            write_atomic(record_dir / "cargo-outputs.json", json.dumps({
                "source_root": str(intentd_dir), "args": output_args,
            }, indent=2) + "\n")
            binary_ids: dict[tuple[str, str], str] = {}
            inventories: list[dict] = []
            for index, selection in enumerate(selections, start=1):
                if prelisted is not None:
                    list_output, relisted = prelisted[index - 1]
                else:
                    list_output, relisted = list_selection(
                        selection, args.build_jobs, cargo_config, output_args, intentd_dir, env
                    )
                write_atomic(record_dir / f"listing-{index}.json", list_output + "\n")
                listings.append(list_output)
                matched: set[tuple[str, str]] = set()
                if relisted is not None:
                    write_atomic(record_dir / ignored_listing_name(index), relisted + "\n")
                    matched = filter_matched(relisted)
                members, selected_ids = inventory(list_output, matched)
                inventories.append(members)
                run_record["selection_membership"][index - 1] = sorted(
                    {(binary_id, test) for (_, test), binary_id in selected_ids.items()})
                save_receipt()
                for identity, binary in selected_ids.items():
                    if identity in binary_ids and binary_ids[identity] != binary:
                        raise RuntimeError("ambiguous nextest identity across selections")
                    binary_ids[identity] = binary
            known_tests = set().union(*(runnable(members) for members in inventories))
            # Shared credit applies only to this invocation's active selection.
            resumed &= known_tests
            run_record["resumed_tests"] = sorted(resumed)
            save_receipt()
            configs = []
            for index, _ in enumerate(selections, start=1):
                if plans:
                    config = record_dir / f"nextest-{index}.toml"
                    write_tool_config(
                        config, store_dir, profile, f"junit-{index}.xml", passed=resumed
                    )
                else:
                    config = record_dir / "nextest.toml"
                    write_tool_config(config, store_dir, profile, passed=resumed)
                configs.append(config)

            if not resumed and not plans:
                # Truncating the shared journal discards the passes every marker on
                # this tree rests on; drop them first so an interrupted full run
                # cannot leave a marker with no evidence behind it.
                invalidate_completion_markers(run_dir)
                record.write_text("", encoding="utf-8")

            if args.resume == "1" and args.force == "1":
                print(f"[{label}] GATE_FORCE=1: running {scope}", flush=True)
            elif args.resume == "1" and not resumed:
                print(
                    f"[{label}] no passed-test record for this tree; running {scope}",
                    flush=True,
                )

            status: int | None = None
            first_failure: int | None = None
            descriptor = os.open(record, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
            try:
                for index, (selection, config) in enumerate(zip(selections, configs), start=1):
                    command = [
                        "cargo", "nextest", "run",
                        *resume_selection(selection, resumed, expression=RESUME_GROUP_FILTER),
                        "--build-jobs", args.build_jobs,
                        "--test-threads", args.test_threads,
                        "--tool-config-file", f"intent-gate:{config}",
                        "--profile", profile,
                        "--message-format", "libtest-json-plus",
                        "--message-format-version", "0.1",
                        *cargo_config, *output_args,
                    ]
                    if no_fail_fast:
                        command.append("--no-fail-fast")
                    policy = no_tests_args(resumed, inventories[index - 1])
                    if index in getattr(args, "optional_selections", ()):
                        policy = OPTIONAL_NO_TESTS
                    elif getattr(args, "require_runnable", False) and policy == ["--no-tests", "warn"]:
                        # test-select/test-stress name what to run: a filter that
                        # selects only #[ignore] tests ran nothing and fails.
                        policy = []
                    command.extend(policy)
                    outcomes: dict[str, str] = {}
                    suite_ignored: dict[str, int] = {}
                    result: dict[str, object] = {
                        "plan": " ".join(selection), "selection_index": index,
                        "command": command, "config": config.name,
                        "junit": f"junit-{index}.xml" if plans else "junit.xml",
                        "events": f"events-{index}.jsonl", "started_at": utc_now(),
                        "finished_at": None, "exit_code": None, "native_exit_code": None,
                        "passed": 0, "failed": 0, "ignored": 0,
                    }
                    results.append(result)
                    status = None
                    save_receipt()
                    try:
                        with (record_dir / result["events"]).open("x", encoding="utf-8") as events:
                            status = stream_nextest(
                                command, intentd_dir, env, binary_ids, descriptor, outcomes,
                                suite_ignored, run_dir, events, result
                            )
                    finally:
                        result.update(tally(outcomes, suite_ignored), exit_code=status)
                        save_receipt()
                    if status == 0 and policy == ["--no-tests", "warn"]:
                        count = sum(1 for meta in inventories[index - 1].values() if meta["active"])
                        print(f"[{label}] WARNING: selection {index} matched only skipped/ignored tests "
                              f"({count}); passed with no tests run", file=sys.stderr, flush=True)
                    executed = any(outcome in ("ok", "failed") for outcome in outcomes.values())
                    if status == 0 and not policy and not executed and not runnable(inventories[index - 1]):
                        # nextest fails an empty run by default, but NEXTEST_NO_TESTS or a
                        # profile can relax that; an empty selection is never a pass here.
                        status = 4
                        result["exit_code"] = status
                        save_receipt()
                    if status != 0 and not any(meta["active"] for meta in inventories[index - 1].values()):
                        hint = no_match_hint(intentd_dir, selection, env)
                        print(f"[{label}] ERROR: selection {index} matched no tests: {shlex.join(selection)}; "
                              f"{hint}", file=sys.stderr, flush=True)
                    elif status != 0 and not policy and not runnable(inventories[index - 1]):
                        count = sum(1 for meta in inventories[index - 1].values() if meta["active"])
                        hint = no_match_hint(intentd_dir, selection, env)
                        print(f"[{label}] ERROR: selection {index} matched only skipped/ignored tests ({count}), "
                              f"so nothing ran: {shlex.join(selection)}; {hint}",
                              file=sys.stderr, flush=True)
                    if status != 0:
                        if not no_fail_fast:
                            break
                        if first_failure is None:
                            first_failure = status
            finally:
                os.close(descriptor)
            if first_failure is not None:
                status = first_failure
            listed_and_ran = True
    except subprocess.CalledProcessError as error:
        print(f"[{label}] ERROR: {error}", file=sys.stderr, flush=True)
        exit_code = failure_exit_code(error)
        finalize(exit_code)
        return exit_code
    except (KeyboardInterrupt, Terminated) as error:
        print(f"[{label}] ERROR: interrupted: {error}", file=sys.stderr, flush=True)
        exit_code = failure_exit_code(error)
        finalize(exit_code)
        return exit_code
    except BaseException as error:
        finalize(failure_exit_code(error))
        raise
    finally:
        if gate_lock is not None and not listed_and_ran:
            release_gate_lock(gate_lock)
    assert status is not None
    try:
        status = finalize(status)
    except BaseException:
        if gate_lock is not None:
            release_gate_lock(gate_lock)
        raise
    # Every listed build is complete, so older hashes of those targets are dead
    # weight. Best effort and after finalize: pruning never changes the run's
    # outcome or records, even when it fails or is interrupted.
    try:
        if gate_lock is not None:
            with terminate_on_signal():
                prune_stale_executables(output_args, listings, gate_lock, label,
                                        keep_previous=not whole_workspace(selections))
    except (Exception, KeyboardInterrupt, Terminated) as error:
        print(f"[{label}] warning: stale executables kept: {error!r}", file=sys.stderr, flush=True)
    finally:
        if gate_lock is not None:
            release_gate_lock(gate_lock)
    return status


def positive_int(value: str) -> int:
    if not re.fullmatch(r"[1-9][0-9]*", value):
        raise argparse.ArgumentTypeError(f"expected a positive integer, got {value!r}")
    return int(value)


def count_or_all(value: str) -> int | str:
    """MAX_FAILS: 'all' or a positive integer."""
    return value if value == "all" else positive_int(value)


def bounded_int(low: int, high: int | None = None):
    def parse(value: str) -> int:
        if not re.fullmatch(r"[0-9]+", value) or (high is not None and int(value) > high):
            raise argparse.ArgumentTypeError(
                f"expected an integer from {low}{f' to {high}' if high is not None else ' up'}, got {value!r}")
        return int(value)
    return parse


def cores_or_all(value: str) -> str:
    """LOAD_CORES: 'all' or a positive integer, kept as text for nextest_stress."""
    if value == "all":
        return value
    return str(positive_int(value))


def callback_fixture_shell_env(intentd_dir: Path) -> int:
    """Print the fixture root and the verified Node's directory, one per line.

    For targets that run their own cargo (coverage-all, coverage-changed).
    Unsupported hosts print nothing and succeed, keeping today's behavior.
    """
    if not (intentd_dir / "scripts/prepare-acp-callback-fixture.py").is_file() \
            and not os.environ.get(CALLBACK_FIXTURE_ENV):
        print(f"[gate] callback fixture: {intentd_dir}/scripts/prepare-acp-callback-fixture.py is "
              "missing; callback fixture tests will fail", file=sys.stderr)
        return 0
    if callback_validator_if_supported(intentd_dir) is None:
        print("[gate] callback fixture: not available on this host (Linux x64 only); "
              "callback fixture tests will fail", file=sys.stderr)
        return 0
    try:
        identity = callback_fixture_identity(intentd_dir)
    except RuntimeError as error:
        print(f"[gate] ERROR: {error}", file=sys.stderr)
        return HANDLED_ERROR_EXIT
    node = Path(identity["node"])
    active = shutil.which("node", path=os.environ.get("PATH", os.defpath))
    print(identity["root"])
    # Empty when the active Node is already the verified one, so a shared bin
    # directory such as /usr/bin is never moved ahead of rustup's cargo.
    print("" if active is not None and Path(active).resolve() == node.resolve() else node.parent)
    return 0


def main() -> int:
    if sys.argv[1:2] == ["--callback-fixture-env"]:
        if len(sys.argv) != 3:
            print("usage: --callback-fixture-env INTENTD_DIR", file=sys.stderr)
            return 2
        return callback_fixture_shell_env(Path(sys.argv[2]).resolve())
    if sys.argv[1:2] == ["--check-callback-fixture"]:
        parser = argparse.ArgumentParser()
        parser.add_argument("--check-callback-fixture", type=Path, required=True)
        args = parser.parse_args()
        try:
            callback_fixture_identity(args.check_callback_fixture.resolve())
            return 0
        except RuntimeError as error:
            print(f"[gate] ERROR: {error}", file=sys.stderr)
            return HANDLED_ERROR_EXIT
    if sys.argv[1:2] == ["--check-transfer-fixture"]:
        try:
            if len(sys.argv) != 3:
                raise RuntimeError("usage: --check-transfer-fixture REPO_ROOT")
            transfer_fixture_identity(Path(sys.argv[2]).resolve())
            return 0
        except (OSError, RuntimeError, ValueError) as error:
            print(f"[gate] ERROR: {error}", file=sys.stderr)
            return HANDLED_ERROR_EXIT
    if sys.argv[1:2] == ["--compact-cargo"]:
        try:
            command = sys.argv[2:]
            index = command.index("--") if "--" in command else len(command)
            command[index:index] = compact_config(Path.cwd())
            announce_compact()
            os.execvpe("cargo", command, compact_env())
        except (OSError, RuntimeError, ValueError) as error:
            print(f"[compact] ERROR: {error}", file=sys.stderr)
            return HANDLED_ERROR_EXIT
    parser = argparse.ArgumentParser()
    parser.add_argument("--repo-root", required=True)
    parser.add_argument("--intentd-dir", required=True)
    parser.add_argument("--cache-dir", required=True)
    parser.add_argument("--resume", choices=("0", "1"), default="0")
    parser.add_argument("--force", choices=("0", "1"), default="0")
    parser.add_argument(
        "--no-fail-fast",
        choices=("0", "1"),
        default="0",
        help="1 forwards --no-fail-fast to cargo nextest run and keeps running the "
        "remaining --plan selections after one fails (default: %(default)s)",
    )
    parser.add_argument("--build-jobs", required=True)
    parser.add_argument("--test-threads", required=True)
    parser.add_argument(
        "--label", default=DEFAULT_LABEL, help="log prefix (default: %(default)s)"
    )
    parser.add_argument(
        "--plan",
        action="append",
        metavar="ARGS",
        help="nextest target selection, e.g. '-p alpha --test one'; repeatable, "
        "run in order instead of --workspace",
    )
    parser.add_argument(
        "--filterset",
        metavar="EXPR",
        help="run one nextest filterset across the workspace (make test-select E=EXPR); "
        "the same as --plan '--workspace -E EXPR', so it cannot be combined with --plan",
    )
    parser.add_argument(
        "--extra-filterset",
        metavar="EXPR",
        help="a second workspace selection run after --filterset, minus its tests and with its "
        "--features (make test-select's source lints); it may match nothing; needs --filterset, "
        "not with --stress-count",
    )
    parser.add_argument(
        "--features",
        type=cargo_features,
        metavar="LIST",
        help="Cargo features for the --filterset build (make test-select/test-stress FEATURES=...), "
        "e.g. 'intent-store/postgres'; needs --filterset",
    )
    parser.add_argument("--base", metavar="REF", help="base ref recorded in run.json")
    parser.add_argument(
        "--stress-count",
        type=positive_int,
        metavar="N",
        help="stress mode (make test-stress): run --filterset N times with retries off and "
        "print pass/fail counts and panic locations; never reads or writes resume records",
    )
    parser.add_argument("--load", choices=("0", "1"), default="0",
                        help="stress mode: 1 runs a built-in CPU + fsync load during the tests")
    parser.add_argument("--load-cpus", type=positive_int, metavar="N",
                        help="stress mode: CPU spinners for --load 1 (default: 2 x the --load-cores CPUs)")
    parser.add_argument("--load-cores", type=cores_or_all, metavar="N|all",
                        help="stress mode: pin --load 1 and the tests to N CPUs (Linux; default: a "
                        "quarter of the usable CPUs, at least 2), or 'all' for the whole host")
    parser.add_argument("--stall", choices=("0", "1"), default="0",
                        help="stress mode: 1 freezes the test processes (SIGSTOP/SIGCONT) at random "
                        "intervals, like a briefly frozen CI runner (Linux)")
    parser.add_argument("--stall-ms", type=positive_int, metavar="MS",
                        help="stress mode: length of each --stall 1 pause (default: 1000)")
    parser.add_argument("--stall-every-ms", type=positive_int, metavar="MS",
                        help="stress mode: mean gap between --stall 1 pauses, drawn uniformly "
                        "from half to 1.5x (default: 2000)")
    parser.add_argument("--max-fails", type=count_or_all, metavar="N|all",
                        help="stress mode: stop once N test runs failed (default: 10), or 'all' to run every "
                        "iteration")
    parser.add_argument("--max-minutes", type=bounded_int(0), metavar="N",
                        help="stress mode: stop the run after N minutes (default: 60; 0: no limit)")
    parser.add_argument("--nice", type=bounded_int(0, 19), metavar="N",
                        help="stress mode: run the tests and the load at niceness N (default: 10), below "
                        "intentd's agents (5); 0 keeps the caller's")
    parser.add_argument("--load-io-mbps", type=bounded_int(0), metavar="N",
                        help="stress mode: hold the --load 1 fsync writer to N MB/s (default: 32; 0: unbounded)")
    args = parser.parse_args()
    stall_options = args.stall != "0" or args.stall_ms is not None or args.stall_every_ms is not None
    load_options = (args.load != "0" or args.load_cpus is not None or args.load_cores is not None
                    or args.load_io_mbps is not None)
    stop_options = args.max_fails is not None or args.max_minutes is not None or args.nice is not None
    if args.features is not None and args.filterset is None:
        parser.error("--features needs --filterset")
    if args.extra_filterset is not None:
        if args.filterset is None:
            parser.error("--extra-filterset needs --filterset")
        if args.stress_count is not None:
            parser.error("--extra-filterset cannot be combined with --stress-count")
        if not args.extra_filterset.strip():
            parser.error("--extra-filterset needs a nextest filterset expression")
    if args.stress_count is None and (load_options or stall_options or stop_options):
        parser.error("--load, --load-cpus, --load-cores, --load-io-mbps, --max-fails, --max-minutes, --nice "
                     "and the --stall options need --stress-count")
    if args.stress_count is not None:
        if args.filterset is None or args.plan:
            parser.error("--stress-count needs --filterset and cannot be combined with --plan")
        if not args.filterset.strip():
            parser.error("--filterset needs a nextest filterset expression, e.g. 'test(/name/)'")
        if __package__:
            from . import nextest_stress
        else:
            import nextest_stress
        if args.stall == "1" and not nextest_stress.stall_supported():
            parser.error("--stall 1 finds test processes through /proc, so it needs Linux")
        try:
            gate = sys.modules.get(__name__)
            if gate is None or getattr(gate, "run_nextest", None) is not run_nextest:
                gate = SimpleNamespace(**globals())
            return nextest_stress.run_stress(args, gate)
        except (OSError, RuntimeError, ValueError) as error:
            print(f"[{args.label}] ERROR: {error}", file=sys.stderr)
            return HANDLED_ERROR_EXIT
    if args.filterset is not None:
        if args.plan:
            parser.error("--filterset cannot be combined with --plan")
        if not args.filterset.strip():
            parser.error("--filterset needs a nextest filterset expression, e.g. 'test(/name/)'")
        # Quote into the one plan string so split_plans() restores it exactly.
        args.plan = [shlex.join(filterset_selection(args.filterset, args.features))]
        # Its own selection, so a filterset that matches nothing still fails;
        # without E's tests, so none runs twice, and allowed to come out empty.
        if args.extra_filterset is not None:
            extra = f"({args.extra_filterset}) - ({args.filterset})"
            args.plan.append(shlex.join(filterset_selection(extra, args.features)))
            args.optional_selections = {len(args.plan)}
    # Only a named selection (test-select) must run something; test-changed
    # plans may legitimately map to a crate whose tests are all #[ignore].
    args.require_runnable = args.filterset is not None
    try:
        return run_nextest(args)
    except (OSError, RuntimeError, ValueError, subprocess.CalledProcessError) as error:
        print(f"[{args.label}] ERROR: {error}", file=sys.stderr)
        return HANDLED_ERROR_EXIT


if __name__ == "__main__":
    raise SystemExit(main())
