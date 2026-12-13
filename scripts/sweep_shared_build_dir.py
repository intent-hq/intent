#!/usr/bin/env python3
"""Safely prune stale artifacts and orphaned worktree wrappers from the shared Cargo build cache.

The shared Cargo build dir (${XDG_CACHE_HOME:-$HOME/.cache}/intent/cargo-build-dir)
reuses compiled external crates across worktrees while isolating each worktree's
workspace crates (via .worktree-wrappers/<key>) and vendor/ trees (via v-<hash>).
Because Cargo does not currently garbage-collect arbitrary build-dir trees,
archived/deleted worktrees and old dependency versions accumulate indefinitely.

Safety guarantees:
  * Refuses unsafe paths (/, $HOME, symlinks, git checkouts, or directories
    without Cargo build-cache markers) with exit code 2.
  * Acquires non-blocking exclusive flock on every .cargo*lock inside each
    profile dir (creating .cargo-build-lock only on non-dry runs when absent).
    Locked profiles — and the .worktree-wrappers of their build root — are
    skipped untouched so concurrent Cargo builds are never disturbed.
  * On Linux (/proc/self/fd), skips any unit or wrapper currently executed,
    opened, or used as cwd by a live process.
  * Deletes Cargo units atomically by 16-hex unit hash across .fingerprint/,
    deps/, build/, and examples/ (plus incremental/ sessions) so Cargo never
    sees a half-deleted unit.
  * Propagates freshness transitively along readable .fingerprint/*.json dep
    edges so fresh builds retain their compiled external dependencies even on
    noatime filesystems.
  * Never follows symlinks when walking or deleting (wrapper symlinks are
    unlinked without touching their targets).
"""
from __future__ import annotations

import argparse
from collections import deque
import contextlib
from dataclasses import dataclass, field
import json
import os
from pathlib import Path
import re
import shutil
import sys
import time
from typing import Callable
import uuid

try:
    import fcntl
except ImportError:  # Windows: no flock, so never delete.
    fcntl = None

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))
import shared_build_dir  # noqa: E402

GIB = 1 << 30
MIB = 1 << 20
DEFAULT_DAYS = 3.0
DEFAULT_MIN_IDLE_MINUTES = 60.0

UNIT_HASH_RE = re.compile(r"-([0-9a-f]{16})(?:$|\.)")
HEX16_RE = re.compile(r"^[0-9a-f]{16}$")
WRAPPER_KEY_RE = re.compile(r"^[0-9a-f]{24}$")
VENDOR_ROOT_RE = re.compile(r"^v-(?:dirty-)?[0-9a-f]{16}$")
PARALLEL_ROOT_RE = re.compile(r"^parallel-t[1-9][0-9]*$")
TRASH_RE = re.compile(r"^\.trash-(?P<pid>[0-9]+)-[0-9a-f]{8}$")

PROFILE_MARKERS = frozenset({
    ".cargo-build-lock",
    ".cargo-lock",
    ".fingerprint",
})
CACHE_ROOT_MARKERS = frozenset({
    "CACHEDIR.TAG",
    ".rustc_info.json",
    shared_build_dir.WORKTREE_WRAPPERS_DIR,
})
ROOT_SKELETON_FILES = frozenset({"CACHEDIR.TAG", ".rustc_info.json"})
ROOT_SKELETON_DIRS = frozenset({shared_build_dir.WORKTREE_WRAPPERS_DIR, "tmp"})
PROFILE_SKELETON_FILES = frozenset({".cargo-build-lock", ".cargo-lock"})
PROFILE_SKELETON_DIRS = frozenset({".fingerprint", "deps", "build", "examples", "incremental"})
UNIT_SUBDIRS = (".fingerprint", "deps", "build", "examples")
MAX_FINGERPRINT_JSON_BYTES = 2 * MIB

Log = Callable[[str], None]


class RefusalError(ValueError):
    """Raised when the target directory fails safety checks."""


@dataclass
class UnitInfo:
    profile: Path
    unit_key: str
    paths: list[Path] = field(default_factory=list)
    last_used: float = 0.0
    effective_last_used: float = 0.0
    size: int = 0
    in_use: bool = False
    removed: bool = False


@dataclass
class SweepResult:
    units_removed: int = 0
    wrappers_removed: int = 0
    roots_removed: int = 0
    bytes_freed: int = 0
    profiles_skipped_locked: int = 0
    failures: int = 0


def _is_real_dir(path: Path) -> bool:
    try:
        return not path.is_symlink() and path.is_dir()
    except OSError:
        return False


def _is_profile_dir(path: Path) -> bool:
    if not _is_real_dir(path):
        return False
    try:
        with os.scandir(path) as it:
            for entry in it:
                if entry.name in PROFILE_MARKERS:
                    return True
    except OSError:
        return False
    return False


def _has_cargo_cache_markers(root: Path, *, allow_nested_vendor: bool = False) -> bool:
    try:
        with os.scandir(root) as it:
            entries = list(it)
    except OSError:
        return False
    for entry in entries:
        name = entry.name
        if name in CACHE_ROOT_MARKERS:
            return True
        p = Path(entry.path)
        if not _is_real_dir(p):
            continue
        if _is_profile_dir(p):
            return True
        if allow_nested_vendor and VENDOR_ROOT_RE.fullmatch(name):
            if _has_cargo_cache_markers(p):
                return True
            continue
        # Target-triple subdir containing a profile dir (e.g. x86_64-unknown-linux-gnu/debug).
        try:
            with os.scandir(p) as sub_it:
                for sub in sub_it:
                    if _is_profile_dir(Path(sub.path)):
                        return True
        except OSError:
            continue
    return False


def _looks_like_cache_root(root: Path) -> bool:
    try:
        with os.scandir(root) as it:
            entries = list(it)
    except OSError:
        return False
    if not entries:
        return True
    for entry in entries:
        name = entry.name
        if name in CACHE_ROOT_MARKERS:
            return True
        p = Path(entry.path)
        if not _is_real_dir(p):
            continue
        if VENDOR_ROOT_RE.fullmatch(name):
            if _has_cargo_cache_markers(p):
                return True
            continue
        if PARALLEL_ROOT_RE.fullmatch(name):
            if _has_cargo_cache_markers(p, allow_nested_vendor=True):
                return True
            continue
        if _is_profile_dir(p):
            return True
        try:
            with os.scandir(p) as sub_it:
                for sub in sub_it:
                    if _is_profile_dir(Path(sub.path)):
                        return True
        except OSError:
            continue
    return False


def validate_build_dir(base_dir: Path, *, env: dict[str, str] | None = None) -> Path | None:
    """Validate base_dir for safe sweeping; return resolved Path or None if missing."""
    if not base_dir.exists() and not base_dir.is_symlink():
        return None
    if base_dir.is_symlink():
        raise RefusalError(f"build dir {base_dir} is a symlink")
    if not base_dir.is_dir():
        raise RefusalError(f"build dir {base_dir} is not a directory")

    root = base_dir.resolve()
    if root == root.parent:
        raise RefusalError("build dir resolves to filesystem root")

    active_env = os.environ if env is None else env
    home_raw = active_env.get("HOME", "").strip()
    if home_raw:
        with contextlib.suppress(OSError):
            if root == Path(home_raw).resolve():
                raise RefusalError("build dir resolves to $HOME")

    for ancestor in (root, *root.parents):
        git_marker = ancestor / ".git"
        if git_marker.exists() or git_marker.is_symlink():
            raise RefusalError(f"build dir {root} is inside a git checkout ({ancestor})")

    if not _looks_like_cache_root(root):
        raise RefusalError(f"{root} does not look like a Cargo shared build cache directory")

    return root


def _read_text_noatime(path: Path, *, max_bytes: int) -> str | None:
    """Read a small text file without bumping atime when O_NOATIME is supported."""
    flags = os.O_RDONLY | getattr(os, "O_NOATIME", 0)
    try:
        fd = os.open(path, flags)
    except OSError:
        try:
            fd = os.open(path, os.O_RDONLY)
        except OSError:
            return None
    try:
        st = os.fstat(fd)
        if st.st_size > max_bytes:
            return None
        with os.fdopen(fd, "rb") as handle:
            fd = -1
            return handle.read(max_bytes + 1).decode("utf-8")
    except (OSError, UnicodeDecodeError):
        if fd >= 0:
            with contextlib.suppress(OSError):
                os.close(fd)
        return None


def _is_sweeper_read_metadata(path: Path) -> bool:
    """Files this sweeper itself opens to read metadata.

    Using mtime only on these files prevents --dry-run and repeated sweeps from
    self-poisoning atime on macOS (no O_NOATIME) or on EPERM fallback.
    """
    name = path.name
    if name == shared_build_dir.WORKTREE_PATH_FILE:
        return True
    if path.parent.parent.name == ".fingerprint":
        return name.endswith(".json") or (not name.startswith("dep-") and name != "invoked.timestamp")
    return False


def _entry_stats(path: Path) -> tuple[float, int]:
    """Return (last_used, allocated_bytes) for a file or directory without following symlinks.

    Uses max(mtime, atime) for Cargo artifact files and mtime only for
    directories, symlinks, and metadata files opened by this sweeper.
    Returns (inf, 0) if anything could not be stat'd so callers fail safe.
    """
    seen: set[tuple[int, int]] = set()
    latest = 0.0
    total = 0
    stack = [path]
    while stack:
        current = stack.pop()
        try:
            st = os.lstat(current)
        except OSError:
            return float("inf"), 0
        is_link = os.path.islink(current)
        is_dir = not is_link and os.path.isdir(current)
        if is_dir or is_link or _is_sweeper_read_metadata(current):
            latest = max(latest, st.st_mtime)
        else:
            latest = max(latest, st.st_mtime, st.st_atime)
        key = (st.st_dev, st.st_ino)
        if key not in seen:
            seen.add(key)
            total += getattr(st, "st_blocks", 0) * 512 or st.st_size
        if is_dir:
            try:
                with os.scandir(current) as it:
                    for entry in it:
                        stack.append(Path(entry.path))
            except OSError:
                return float("inf"), 0
    return latest, total


def _tree_disk_usage(root: Path) -> int:
    _, total = _entry_stats(root)
    return total


def _scan_busy_paths(root: Path) -> set[str]:
    """Return paths under root currently referenced by live processes via /proc (Linux only)."""
    proc = Path("/proc")
    if not (proc / "self" / "fd").is_dir():
        return set()
    base = str(root.resolve())
    prefix = base.rstrip(os.sep) + os.sep
    own_pid = str(os.getpid())
    found: set[str] = set()
    try:
        pids = list(proc.iterdir())
    except OSError:
        return set()
    for pid in pids:
        if not pid.name.isdigit() or pid.name == own_pid:
            continue
        links = [pid / "exe", pid / "cwd"]
        with contextlib.suppress(OSError):
            links.extend((pid / "fd").iterdir())
        for link in links:
            with contextlib.suppress(OSError):
                target = os.readlink(link).removesuffix(" (deleted)")
                if target == base or target.startswith(prefix):
                    found.add(target)
    return found


def _path_is_busy(path: Path, busy_paths: set[str]) -> bool:
    if not busy_paths:
        return False
    s = str(path)
    prefix = s.rstrip(os.sep) + os.sep
    for target in busy_paths:
        if target == s or target.startswith(prefix):
            return True
    return False


def _discover_build_roots(base_dir: Path) -> list[tuple[Path, bool]]:
    """Return list of (build_root, removable_when_empty) under base_dir."""
    roots: list[tuple[Path, bool]] = [(base_dir, False)]
    try:
        entries = sorted(base_dir.iterdir())
    except OSError:
        return roots
    for entry in entries:
        if not _is_real_dir(entry):
            continue
        if VENDOR_ROOT_RE.fullmatch(entry.name):
            roots.append((entry, True))
        elif PARALLEL_ROOT_RE.fullmatch(entry.name):
            try:
                sub_entries = sorted(entry.iterdir())
            except OSError:
                sub_entries = []
            for sub in sub_entries:
                if _is_real_dir(sub) and VENDOR_ROOT_RE.fullmatch(sub.name):
                    roots.append((sub, True))
            roots.append((entry, True))
    return roots


def _discover_profile_dirs(build_root: Path) -> list[Path]:
    found: list[Path] = []
    try:
        entries = sorted(build_root.iterdir())
    except OSError:
        return found
    for entry in entries:
        if not _is_real_dir(entry):
            continue
        name = entry.name
        if (
            name in {shared_build_dir.WORKTREE_WRAPPERS_DIR, "tmp"}
            or VENDOR_ROOT_RE.fullmatch(name)
            or PARALLEL_ROOT_RE.fullmatch(name)
            or TRASH_RE.fullmatch(name)
        ):
            continue
        if _is_profile_dir(entry):
            found.append(entry)
            continue
        try:
            sub_entries = sorted(entry.iterdir())
        except OSError:
            continue
        for sub in sub_entries:
            if _is_profile_dir(sub):
                found.append(sub)
    return found


def _lock_profile(
    pdir: Path,
    *,
    dry_run: bool,
    created_locks: set[Path] | None = None,
) -> contextlib.ExitStack | None:
    """Acquire non-blocking exclusive flock on Cargo lock file(s) in pdir.

    Always locks .cargo-build-lock on non-dry runs (even if .cargo-lock already
    exists), and fails closed if any .cargo*lock entry is a symlink.
    """
    if fcntl is None:
        return None
    nofollow = getattr(os, "O_NOFOLLOW", 0)
    stack = contextlib.ExitStack()
    try:
        locks: list[Path] = []
        with os.scandir(pdir) as it:
            for entry in it:
                if entry.name.startswith(".cargo") and entry.name.endswith("lock"):
                    if entry.is_symlink() or not entry.is_file(follow_symlinks=False):
                        stack.close()
                        return None
                    locks.append(Path(entry.path))
        locks.sort()
        seen_names: set[str] = set()
        for lock in locks:
            fd = os.open(lock, os.O_RDONLY | nofollow)
            handle = stack.enter_context(os.fdopen(fd, "rb"))
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            seen_names.add(lock.name)
        if not dry_run and ".cargo-build-lock" not in seen_names:
            lock_path = pdir / ".cargo-build-lock"
            created = False
            try:
                fd = os.open(lock_path, os.O_CREAT | os.O_EXCL | os.O_RDWR | nofollow, 0o644)
                created = True
            except FileExistsError:
                fd = os.open(lock_path, os.O_RDWR | nofollow)
            handle = stack.enter_context(os.fdopen(fd, "rb+"))
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            if created and created_locks is not None:
                created_locks.add(lock_path)
        return stack
    except (BlockingIOError, OSError):
        stack.close()
        return None


def _purge_trash(parent: Path) -> int:
    freed = 0
    try:
        entries = list(parent.iterdir())
    except OSError:
        return 0
    for entry in entries:
        match = TRASH_RE.fullmatch(entry.name)
        if not match or not _is_real_dir(entry):
            continue
        try:
            os.kill(int(match["pid"]), 0)
            continue
        except ProcessLookupError:
            pass
        except (PermissionError, OverflowError):
            continue
        freed += _tree_disk_usage(entry)
        shutil.rmtree(entry, ignore_errors=True)
    return freed


def _collect_profile_units(pdir: Path, busy_paths: set[str]) -> list[UnitInfo]:
    units: dict[str, UnitInfo] = {}
    for subname in UNIT_SUBDIRS:
        sub = pdir / subname
        if not _is_real_dir(sub):
            continue
        try:
            entries = sorted(sub.iterdir())
        except OSError:
            continue
        for entry in entries:
            match = UNIT_HASH_RE.search(entry.name)
            if not match:
                continue
            uid = match.group(1)
            unit = units.get(uid)
            if unit is None:
                unit = UnitInfo(profile=pdir, unit_key=uid)
                units[uid] = unit
            unit.paths.append(entry)

    inc_root = pdir / "incremental"
    if _is_real_dir(inc_root):
        try:
            inc_entries = sorted(inc_root.iterdir())
        except OSError:
            inc_entries = []
        for entry in inc_entries:
            if not _is_real_dir(entry):
                continue
            key = f"inc:{entry.name}"
            unit = UnitInfo(profile=pdir, unit_key=key, paths=[entry])
            # Check incremental session lock files if present.
            if fcntl is not None:
                for lock in entry.glob("*.lock"):
                    if lock.is_symlink() or not lock.is_file():
                        continue
                    try:
                        with lock.open("rb") as handle:
                            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    except (BlockingIOError, OSError):
                        unit.in_use = True
                        break
            units[key] = unit

    for unit in units.values():
        latest = 0.0
        total = 0
        for p in unit.paths:
            if _path_is_busy(p, busy_paths):
                unit.in_use = True
            ts, size = _entry_stats(p)
            latest = max(latest, ts)
            total += size
        unit.last_used = latest
        unit.effective_last_used = latest
        unit.size = total

    _propagate_fingerprint_dependencies(pdir, units)
    return list(units.values())


def _propagate_fingerprint_dependencies(pdir: Path, units: dict[str, UnitInfo]) -> None:
    """Propagate freshness/busy state along readable Cargo .fingerprint/*.json dep edges.

    Best-effort and purely additive: never marks anything stale, only protects
    dependencies of fresh or active units (e.g. on noatime mounts).
    """
    fp_root = pdir / ".fingerprint"
    if not _is_real_dir(fp_root):
        return

    token_to_units: dict[str, set[str]] = {}
    unit_dep_tokens: dict[str, list[str]] = {}

    for uid, unit in units.items():
        if uid.startswith("inc:"):
            continue
        for p in unit.paths:
            if p.parent != fp_root or not _is_real_dir(p):
                continue
            try:
                files = list(p.iterdir())
            except OSError:
                continue
            for f in files:
                if f.is_symlink() or not f.is_file():
                    continue
                if f.name.endswith(".json"):
                    raw_json = _read_text_noatime(f, max_bytes=MAX_FINGERPRINT_JSON_BYTES)
                    if raw_json is None:
                        continue
                    try:
                        data = json.loads(raw_json)
                    except ValueError:
                        continue
                    deps = data.get("deps") if isinstance(data, dict) else None
                    if isinstance(deps, list):
                        dep_list = unit_dep_tokens.setdefault(uid, [])
                        for item in deps:
                            if isinstance(item, list) and len(item) >= 4 and isinstance(item[3], int):
                                if 0 <= item[3] < (1 << 64):
                                    dep_list.append(f"{item[3]:016x}")
                elif not f.name.startswith("dep-") and f.name != "invoked.timestamp":
                    raw_tok = _read_text_noatime(f, max_bytes=32)
                    if raw_tok is None:
                        continue
                    raw = raw_tok.strip().lower()
                    if HEX16_RE.fullmatch(raw):
                        token_to_units.setdefault(raw, set()).add(uid)
                        swapped = bytes.fromhex(raw)[::-1].hex()
                        token_to_units.setdefault(swapped, set()).add(uid)

    edges: dict[str, set[str]] = {}
    for uid, dep_tokens in unit_dep_tokens.items():
        targets: set[str] = set()
        for tok in dep_tokens:
            targets.update(token_to_units.get(tok, ()))
        targets.discard(uid)
        if targets:
            edges[uid] = targets

    if not edges:
        return

    queue: deque[str] = deque(edges.keys())
    in_queue: set[str] = set(edges.keys())
    while queue:
        uid = queue.popleft()
        in_queue.discard(uid)
        src = units[uid]
        for dep_id in edges.get(uid, ()):
            dep = units[dep_id]
            changed = False
            if src.effective_last_used > dep.effective_last_used:
                dep.effective_last_used = src.effective_last_used
                changed = True
            if src.in_use and not dep.in_use:
                dep.in_use = True
                changed = True
            if changed and dep_id in edges and dep_id not in in_queue:
                queue.append(dep_id)
                in_queue.add(dep_id)


def _remove_path(path: Path) -> bool:
    try:
        if path.is_symlink() or not path.is_dir():
            path.unlink()
        else:
            shutil.rmtree(path)
        return True
    except FileNotFoundError:
        return True
    except OSError:
        return False


def _remove_unit(unit: UnitInfo, *, dry_run: bool, verbose: bool, log: Log, result: SweepResult) -> None:
    if unit.removed:
        return
    if dry_run:
        unit.removed = True
        result.units_removed += 1
        result.bytes_freed += unit.size
        if verbose:
            log(f"would remove unit {unit.unit_key} in {unit.profile} ({unit.size / MIB:.2f} MiB)")
        return

    ok = True
    for p in unit.paths:
        if not _remove_path(p):
            ok = False
            log(f"WARNING: could not remove {p}")
    if ok:
        unit.removed = True
        result.units_removed += 1
        result.bytes_freed += unit.size
        if verbose:
            log(f"removed unit {unit.unit_key} in {unit.profile} ({unit.size / MIB:.2f} MiB)")
    else:
        result.failures += 1


def _sweep_wrappers_in(
    build_root: Path,
    *,
    cutoff: float,
    orphan_cutoff: float,
    busy_paths: set[str],
    dry_run: bool,
    verbose: bool,
    log: Log,
    result: SweepResult,
) -> int:
    """Prune orphaned or stale legacy wrappers under build_root/.worktree-wrappers.

    Returns the number of remaining wrapper directories after pruning.
    """
    container = build_root / shared_build_dir.WORKTREE_WRAPPERS_DIR
    if not _is_real_dir(container):
        return 0
    try:
        entries = sorted(container.iterdir())
    except OSError:
        return 1

    remaining = 0
    for entry in entries:
        if not _is_real_dir(entry) or not WRAPPER_KEY_RE.fullmatch(entry.name):
            remaining += 1
            continue
        if _path_is_busy(entry, busy_paths):
            remaining += 1
            if verbose:
                log(f"kept wrapper {entry}: in use by a live process")
            continue

        last_used, size = _entry_stats(entry)
        marker = entry / shared_build_dir.WORKTREE_PATH_FILE
        reason: str | None = None
        if marker.is_file() and not marker.is_symlink():
            wt_raw = (_read_text_noatime(marker, max_bytes=16384) or "").strip()
            if wt_raw:
                if Path(wt_raw).is_dir():
                    remaining += 1
                    continue
                if last_used < orphan_cutoff:
                    reason = f"orphaned (worktree gone: {wt_raw})"
                else:
                    remaining += 1
                    continue
            elif last_used < cutoff:
                reason = "stale wrapper (empty worktree-path)"
            else:
                remaining += 1
                continue
        elif last_used < cutoff:
            reason = "stale legacy wrapper"
        else:
            remaining += 1
            continue

        if dry_run:
            result.wrappers_removed += 1
            result.bytes_freed += size
            if verbose:
                log(f"would remove wrapper {entry}: {reason}")
        else:
            if _remove_path(entry):
                result.wrappers_removed += 1
                result.bytes_freed += size
                if verbose:
                    log(f"removed wrapper {entry}: {reason}")
            else:
                result.failures += 1
                remaining += 1
                log(f"WARNING: could not remove wrapper {entry}")
    return remaining


def _dir_is_empty(path: Path) -> bool:
    try:
        with os.scandir(path) as it:
            return next(it, None) is None
    except OSError:
        return False


def _verify_empty_profile(
    pdir: Path,
    *,
    locked_profiles: set[Path],
    created_locks: set[Path],
    cutoff: float,
    files: list[Path],
    dirs: list[Path],
) -> bool:
    if pdir not in locked_profiles or not _is_real_dir(pdir):
        return False
    try:
        with os.scandir(pdir) as it:
            entries = sorted((Path(e.path) for e in it), key=lambda p: p.name)
    except OSError:
        return False
    for child in entries:
        if child.is_symlink():
            return False
        if child.is_file():
            if child.name not in PROFILE_SKELETON_FILES:
                return False
            if child not in created_locks:
                try:
                    if os.lstat(child).st_mtime >= cutoff:
                        return False
                except OSError:
                    return False
            files.append(child)
        elif child.is_dir():
            if child.name not in PROFILE_SKELETON_DIRS or not _dir_is_empty(child):
                return False
            dirs.append(child)
        else:
            return False
    dirs.append(pdir)
    return True


def _verify_empty_cache_root(
    broot: Path,
    *,
    locked_profiles: set[Path],
    created_locks: set[Path],
    cutoff: float,
) -> tuple[list[Path], list[Path]] | None:
    """Verify broot holds ONLY recognized empty cache skeleton files/dirs on disk.

    Returns (files_to_unlink, dirs_to_rmdir_bottom_up) relative to broot, or
    None if any unclassified file, symlink, non-empty subdir, newly created
    profile, or fresh metadata file is present.
    """
    if not _is_real_dir(broot):
        return None
    files: list[Path] = []
    dirs: list[Path] = []
    try:
        with os.scandir(broot) as it:
            entries = sorted((Path(e.path) for e in it), key=lambda p: p.name)
    except OSError:
        return None

    for child in entries:
        if child.is_symlink():
            return None
        if child.is_file():
            if child.name not in ROOT_SKELETON_FILES:
                return None
            try:
                if os.lstat(child).st_mtime >= cutoff:
                    return None
            except OSError:
                return None
            files.append(child)
        elif child.is_dir():
            if child.name in ROOT_SKELETON_DIRS:
                if not _dir_is_empty(child):
                    return None
                dirs.append(child)
            elif child in locked_profiles:
                if not _verify_empty_profile(
                    child,
                    locked_profiles=locked_profiles,
                    created_locks=created_locks,
                    cutoff=cutoff,
                    files=files,
                    dirs=dirs,
                ):
                    return None
            else:
                # Could be a target-triple dir containing only locked empty profile dirs.
                try:
                    with os.scandir(child) as sub_it:
                        subs = sorted((Path(e.path) for e in sub_it), key=lambda p: p.name)
                except OSError:
                    return None
                if not subs:
                    return None
                for sub in subs:
                    if not _verify_empty_profile(
                        sub,
                        locked_profiles=locked_profiles,
                        created_locks=created_locks,
                        cutoff=cutoff,
                        files=files,
                        dirs=dirs,
                    ):
                        return None
                dirs.append(child)
        else:
            return None

    rel_files = [p.relative_to(broot) for p in files]
    rel_dirs = [p.relative_to(broot) for p in dirs]
    return rel_files, rel_dirs


def _unlink_skeleton_in_trash(trash: Path, rel_files: list[Path], rel_dirs: list[Path]) -> bool:
    """Remove only verified skeleton files and empty directories via unlink + rmdir."""
    ok = True
    for rel in rel_files:
        p = trash / rel
        try:
            if not p.is_symlink():
                p.unlink()
            else:
                ok = False
        except FileNotFoundError:
            pass
        except OSError:
            ok = False
    for rel in rel_dirs:
        try:
            (trash / rel).rmdir()
        except FileNotFoundError:
            pass
        except OSError:
            ok = False
    try:
        trash.rmdir()
    except FileNotFoundError:
        pass
    except OSError:
        ok = False
    return ok


def sweep_shared_cache(
    base_dir: Path,
    *,
    max_age_seconds: float = DEFAULT_DAYS * 24 * 3600,
    max_bytes: int | None = None,
    min_idle_seconds: float = DEFAULT_MIN_IDLE_MINUTES * 60,
    dry_run: bool = False,
    verbose: bool = False,
    log: Log = print,
    now: float | None = None,
    env: dict[str, str] | None = None,
) -> SweepResult:
    """Safely prune stale artifacts and orphaned wrappers inside base_dir."""
    result = SweepResult()
    root = validate_build_dir(base_dir, env=env)
    if root is None:
        return result
    if fcntl is None:
        log("kept: no flock on this platform")
        return result

    current_time = time.time() if now is None else now
    cutoff = current_time - max_age_seconds
    orphan_cutoff = current_time - min_idle_seconds
    has_proc = Path("/proc/self/fd").is_dir()

    if not dry_run:
        result.bytes_freed += _purge_trash(root)

    build_roots = _discover_build_roots(root)

    # Acquire locks per profile dir FIRST, then inspect /proc so no process can
    # open artifacts between the /proc scan and lock acquisition.
    profile_locks: dict[Path, contextlib.ExitStack] = {}
    created_locks: set[Path] = set()
    locked_roots: set[Path] = set()
    initial_root_ts: dict[Path, float] = {}
    profiles_by_root: dict[Path, list[Path]] = {}
    all_units: list[UnitInfo] = []
    units_by_root: dict[Path, list[UnitInfo]] = {}
    remaining_wrappers_by_root: dict[Path, int] = {}

    try:
        for broot, can_remove in build_roots:
            if can_remove:
                try:
                    initial_root_ts[broot] = os.lstat(broot).st_mtime
                except OSError:
                    initial_root_ts[broot] = float("inf")
            if not dry_run and broot != root and PARALLEL_ROOT_RE.fullmatch(broot.name):
                result.bytes_freed += _purge_trash(broot)
            locked_here: list[Path] = []
            profiles_by_root[broot] = locked_here
            for pdir in _discover_profile_dirs(broot):
                lock_stack = _lock_profile(pdir, dry_run=dry_run, created_locks=created_locks)
                if lock_stack is None:
                    result.profiles_skipped_locked += 1
                    locked_roots.add(broot)
                    if verbose:
                        log(f"kept {pdir}: Cargo is building in it")
                    continue
                profile_locks[pdir] = lock_stack
                locked_here.append(pdir)

        busy_paths = _scan_busy_paths(root)

        for broot, _ in build_roots:
            root_units: list[UnitInfo] = []
            units_by_root[broot] = root_units
            for pdir in profiles_by_root.get(broot, ()):
                p_units = _collect_profile_units(pdir, busy_paths)
                root_units.extend(p_units)
                all_units.extend(p_units)

        # Pass 1: prune stale units past cutoff and orphaned/stale wrappers in unlocked roots.
        for unit in all_units:
            if not unit.in_use and unit.effective_last_used < cutoff:
                _remove_unit(unit, dry_run=dry_run, verbose=verbose, log=log, result=result)

        for broot, _ in build_roots:
            if broot in locked_roots:
                remaining_wrappers_by_root[broot] = 1
                if verbose:
                    log(f"kept wrappers in {broot}: active Cargo build in progress")
                continue
            remaining_wrappers_by_root[broot] = _sweep_wrappers_in(
                broot,
                cutoff=cutoff,
                orphan_cutoff=orphan_cutoff,
                busy_paths=busy_paths,
                dry_run=dry_run,
                verbose=verbose,
                log=log,
                result=result,
            )

        # Pass 2: optional total size cap (evict oldest idle unlocked units until <= max_bytes).
        if max_bytes is not None:
            current_bytes = _tree_disk_usage(root)
            if dry_run:
                current_bytes = max(0, current_bytes - result.bytes_freed)
            if current_bytes > max_bytes:
                candidates = [
                    u for u in all_units
                    if not u.removed and not u.in_use and u.effective_last_used < orphan_cutoff
                ]
                candidates.sort(key=lambda u: (u.effective_last_used, str(u.profile), u.unit_key))
                for unit in candidates:
                    if current_bytes <= max_bytes:
                        break
                    before_freed = result.bytes_freed
                    _remove_unit(unit, dry_run=dry_run, verbose=verbose, log=log, result=result)
                    current_bytes = max(0, current_bytes - (result.bytes_freed - before_freed))

        # Pass 3: remove verified empty, stale v-* / parallel-t* build roots using
        # explicit skeleton unlink + bottom-up rmdir (never blind rmtree).
        removed_roots: set[Path] = set()
        removable = [broot for broot, can_remove in build_roots if can_remove]
        removable.sort(key=lambda p: len(p.parts), reverse=True)
        locked_profile_set = set(profile_locks.keys())
        for broot in removable:
            if broot in locked_roots or any(
                lr != broot and broot in lr.parents for lr in locked_roots
            ):
                continue
            if any(not u.removed for u in units_by_root.get(broot, ())):
                continue
            if remaining_wrappers_by_root.get(broot, 0) > 0:
                continue
            if any(
                other != broot and other.parent == broot and other not in removed_roots
                for other, _ in build_roots
            ):
                continue
            if initial_root_ts.get(broot, float("inf")) >= cutoff:
                continue
            held_here = [p for p in profile_locks if p == broot or broot in p.parents]
            if held_here and not has_proc:
                # Without /proc we cannot detect a Cargo build blocked on our flock.
                continue
            if _scan_busy_paths(broot):
                continue
            skeleton = _verify_empty_cache_root(
                broot,
                locked_profiles=locked_profile_set,
                created_locks=created_locks,
                cutoff=cutoff,
            )
            if skeleton is None:
                continue
            rel_files, rel_dirs = skeleton
            root_size = _tree_disk_usage(broot)
            if dry_run:
                removed_roots.add(broot)
                result.roots_removed += 1
                if verbose:
                    log(f"would remove empty stale build root {broot}")
            else:
                trash = broot.with_name(f".trash-{os.getpid()}-{uuid.uuid4().hex[:8]}")
                try:
                    os.rename(broot, trash)
                except OSError:
                    result.failures += 1
                    log(f"WARNING: could not remove stale build root {broot}")
                    continue
                for pdir in held_here:
                    profile_locks.pop(pdir).close()
                    locked_profile_set.discard(pdir)
                if _unlink_skeleton_in_trash(trash, rel_files, rel_dirs):
                    removed_roots.add(broot)
                    result.roots_removed += 1
                    result.bytes_freed += root_size
                    if verbose:
                        log(f"removed empty stale build root {broot}")
                else:
                    result.failures += 1
                    log(f"WARNING: could not fully remove empty stale build root {broot}")
    finally:
        for stack in profile_locks.values():
            stack.close()

    return result


def _format_size(num_bytes: int) -> str:
    if num_bytes >= GIB:
        return f"{num_bytes / GIB:.2f} GiB"
    return f"{num_bytes / MIB:.1f} MiB"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Safely prune stale artifacts and orphaned worktree wrappers from the shared Cargo build cache.",
    )
    parser.add_argument(
        "--build-dir",
        type=Path,
        help="shared Cargo build cache dir (default: ${XDG_CACHE_HOME:-$HOME/.cache}/intent/cargo-build-dir)",
    )
    parser.add_argument(
        "--days",
        type=float,
        default=DEFAULT_DAYS,
        help=f"prune artifacts unused for at least DAYS days (default: {DEFAULT_DAYS:g})",
    )
    parser.add_argument(
        "--max-gb",
        type=float,
        default=None,
        help="optional total cache cap in GiB; evicts oldest idle units after age pruning",
    )
    parser.add_argument(
        "--min-idle-minutes",
        type=float,
        default=DEFAULT_MIN_IDLE_MINUTES,
        help=f"minimum idle grace period in minutes for orphaned wrappers and --max-gb eviction (default: {DEFAULT_MIN_IDLE_MINUTES:g})",
    )
    parser.add_argument("--dry-run", action="store_true", help="report what would be pruned without deleting")
    parser.add_argument("--verbose", action="store_true", help="log each pruned or skipped item")
    args = parser.parse_args(argv)

    if args.days < 0 or args.min_idle_minutes < 0 or (args.max_gb is not None and args.max_gb < 0):
        parser.error("--days, --min-idle-minutes, and --max-gb must not be negative")

    base_dir = args.build_dir
    if base_dir is None:
        cache_base = shared_build_dir.default_cache_base(dict(os.environ))
        if cache_base is None:
            print("[sweep-shared-cache] REFUSED: neither XDG_CACHE_HOME nor HOME is set", file=sys.stderr)
            return 2
        base_dir = cache_base / shared_build_dir.DEFAULT_SUBPATH

    log = lambda msg: print(f"[sweep-shared-cache] {msg}", flush=True)
    try:
        validated = validate_build_dir(base_dir)
    except RefusalError as error:
        print(f"[sweep-shared-cache] REFUSED: {error}", file=sys.stderr)
        return 2

    if validated is None:
        log(f"nothing to sweep — {base_dir} does not exist")
        return 0

    max_bytes = int(args.max_gb * GIB) if args.max_gb is not None else None
    result = sweep_shared_cache(
        validated,
        max_age_seconds=args.days * 24 * 3600,
        max_bytes=max_bytes,
        min_idle_seconds=args.min_idle_minutes * 60,
        dry_run=args.dry_run,
        verbose=args.verbose,
        log=log,
    )

    verb = "would free" if args.dry_run else "freed"
    summary = (
        f"{verb} {_format_size(result.bytes_freed)} "
        f"({result.units_removed} unit(s), {result.wrappers_removed} wrapper(s)"
    )
    if result.roots_removed:
        summary += f", {result.roots_removed} empty stale root(s)"
    summary += f") in {validated}"
    if result.profiles_skipped_locked:
        summary += f"; skipped {result.profiles_skipped_locked} locked active profile(s)"
    log(summary)

    if result.failures:
        print(f"[sweep-shared-cache] {result.failures} removal(s) failed", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
