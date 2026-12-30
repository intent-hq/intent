#!/usr/bin/env python3
"""Isolate workspace and vendored path crates inside one shared Cargo build dir.

When multiple worktrees share CARGO_BUILD_BUILD_DIR (Makefile SHARED_BUILD_DIR=1),
Cargo hashes workspace members (crates/*) and in-workspace path crates (vendor/*)
by their workspace-relative paths and checks freshness via relative dep-info
paths + mtimes (rust-lang/cargo#12516, #17312). Two worktrees at the same
Cargo.lock and crate version therefore compute identical unit hashes and feed
one worktree's compiled artifacts into another worktree's build.

This helper keeps external registry/git crates shared across worktrees while
keying workspace members per canonical worktree path and keying non-member
vendored path crates by their vendor/ content hash:

1. Workspace members (crates/*): Cargo hashes RUSTC_WORKSPACE_WRAPPER into
   workspace member units (libs, bins, tests, benches, build scripts,
   proc-macros) without changing external dependency hashes. A per-worktree
   bin/cargo shim prepended to PATH sets RUSTC_WORKSPACE_WRAPPER to a
   worktree-keyed passthrough wrapper, and intercepts `cargo clippy` so
   cargo-clippy's re-exec of $CARGO gets a worktree-keyed exec wrapper script
   preserving the `clippy-driver` basename (keeping cargo clippy, sccache, and
   PARALLEL=1 working without symlink-canonicalization collisions in sccache).
2. Non-member path crates (vendor/*): keyed into a `v-<hash>` subdirectory of
   the shared build dir so identical vendor/ trees share builds (e.g. whisper.cpp)
   while modified vendor/ trees isolate automatically.
3. On Windows (os.name == "nt"), falls back to Cargo's native
   `{workspace-path-hash}` build-dir template.

On Linux the command runs as a child while the wrapper watches /proc/locks.
When the child blocks on another worktree's `<build-dir>/<profile>/.cargo-build-lock`,
it prints the holder (PID, make target, worktree, age) and the wait time after
LOCK_WAIT_GRACE seconds (5) and then every LOCK_WAIT_REPORT seconds (60),
fallbacks after LOCK_WAIT_HINT minutes (10), and
stops the command with exit 75 once LOCK_WAIT_MAX minutes (unset: never) pass.
LOCK_WAIT_WATCH=0 restores the plain exec.

Modes:
  shared_build_dir.py --intentd-dir DIR [--build-dir DIR] [--target NAME] -- CMD [ARGS...]
  shared_build_dir.py --cargo-shim --wrapper-dir DIR -- [CARGO_ARGS...]
"""
from __future__ import annotations

import argparse
import hashlib
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import time
import uuid

SCRIPT_PATH = Path(__file__).resolve()
DEFAULT_SUBPATH = Path("intent") / "cargo-build-dir"
WORKTREE_WRAPPERS_DIR = ".worktree-wrappers"
WORKTREE_PATH_FILE = "worktree-path"
WINDOWS_TEMPLATE_SEGMENT = "{workspace-path-hash}"
SHIM_MARKER = "# intent-shared-build-dir-cargo-shim"
PASSTHROUGH_WRAPPER_NAME = "rustc-workspace-wrapper"


def _python_shebang() -> str:
    exe = sys.executable
    if (
        exe
        and os.path.isabs(exe)
        and not any(ch.isspace() for ch in exe)
        and len(os.fsencode(f"#!{exe} -SB\n")) <= 120
    ):
        return f"#!{exe} -SB\n"
    return "#!/usr/bin/env python3\n"


def _passthrough_wrapper_body() -> str:
    return (
        f"{_python_shebang()}"
        "import os, sys\n"
        "if len(sys.argv) < 2:\n"
        "    raise SystemExit(0)\n"
        "os.execvp(sys.argv[1], sys.argv[1:])\n"
    )


PASSTHROUGH_WRAPPER_BODY = _passthrough_wrapper_body()
VENDOR_SKIP_DIRS = frozenset({".git", "target"})
BUILD_LOCK_NAME = ".cargo-build-lock"
LOCK_TAG = "[build-dir-lock]"
LOCK_GAVE_UP_EXIT = 75
TARGET_ENV = "INTENT_BUILD_LOCK_TARGET"
WORKTREE_ENV = "INTENT_BUILD_LOCK_WORKTREE"
WATCHER_ENV = "INTENT_BUILD_LOCK_WATCHER"


def _is_windows() -> bool:
    return os.name == "nt"


def _is_worktree_wrapper_path(path: Path) -> bool:
    if WORKTREE_WRAPPERS_DIR in path.parts:
        return True
    try:
        return WORKTREE_WRAPPERS_DIR in Path(os.path.realpath(str(path))).parts
    except OSError:
        return False


def _is_shim_cargo(path: Path) -> bool:
    try:
        if not path.is_file():
            return False
        with path.open("rb") as handle:
            return SHIM_MARKER.encode("ascii") in handle.read(256)
    except OSError:
        return False


def _is_script_file(path: Path) -> bool:
    try:
        with path.open("rb") as handle:
            return handle.read(2) == b"#!"
    except OSError:
        return False


def default_cache_base(env: dict[str, str]) -> Path | None:
    xdg = env.get("XDG_CACHE_HOME", "").strip()
    if xdg:
        return Path(xdg)
    home = env.get("HOME", "").strip()
    if home:
        return Path(home) / ".cache"
    return None


def worktree_key(intentd_dir: Path) -> str:
    canonical = os.path.realpath(str(intentd_dir))
    return hashlib.sha256(os.fsencode(canonical)).hexdigest()[:24]


def _hash_vendor_tree_fs(vendor_dir: Path) -> str:
    digest = hashlib.sha256()
    for root, dirs, files in os.walk(vendor_dir, followlinks=False):
        dirs[:] = sorted(d for d in dirs if d not in VENDOR_SKIP_DIRS)
        files.sort()
        root_path = Path(root)
        for name in dirs:
            entry = root_path / name
            rel = entry.relative_to(vendor_dir).as_posix()
            if entry.is_symlink():
                digest.update(b"L\0" + rel.encode("utf-8", "surrogateescape") + b"\0")
                digest.update(os.fsencode(os.readlink(entry)) + b"\0")
        for name in files:
            entry = root_path / name
            rel = entry.relative_to(vendor_dir).as_posix()
            if entry.is_symlink():
                digest.update(b"L\0" + rel.encode("utf-8", "surrogateescape") + b"\0")
                digest.update(os.fsencode(os.readlink(entry)) + b"\0")
            else:
                digest.update(b"F\0" + rel.encode("utf-8", "surrogateescape") + b"\0")
                with entry.open("rb") as handle:
                    while chunk := handle.read(65536):
                        digest.update(chunk)
                digest.update(b"\0")
    return f"dirty-{digest.hexdigest()[:16]}"


def compute_vendor_key(intentd_dir: Path) -> str | None:
    vendor_dir = intentd_dir / "vendor"
    if not vendor_dir.is_dir():
        return None
    try:
        status = subprocess.run(
            ["git", "-C", str(intentd_dir), "status", "--porcelain", "--untracked-files=normal", "--", "vendor"],
            capture_output=True, text=True, stdin=subprocess.DEVNULL, check=False,
        )
        if status.returncode == 0 and status.stdout == "":
            tree = subprocess.run(
                ["git", "-C", str(intentd_dir), "rev-parse", "--verify", "HEAD:vendor"],
                capture_output=True, text=True, stdin=subprocess.DEVNULL, check=False,
            )
            oid = tree.stdout.strip()
            if tree.returncode == 0 and len(oid) >= 16 and all(c in "0123456789abcdef" for c in oid.lower()):
                return oid.lower()[:16]
    except OSError:
        pass
    return _hash_vendor_tree_fs(vendor_dir)


def _ensure_file(path: Path, content: str, *, mode: int) -> None:
    try:
        if path.is_file() and not path.is_symlink():
            if path.read_text(encoding="utf-8") == content and (
                mode != 0o755 or os.access(path, os.X_OK)
            ):
                return
    except OSError:
        pass
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.parent / f".{path.name}.tmp.{os.getpid()}.{uuid.uuid4().hex[:8]}"
    try:
        tmp.write_text(content, encoding="utf-8")
        tmp.chmod(mode)
        os.replace(tmp, path)
    except BaseException:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise


def _ensure_executable_file(path: Path, content: str) -> None:
    _ensure_file(path, content, mode=0o755)


def _touch_dir(path: Path) -> None:
    try:
        os.utime(path, None)
    except OSError:
        pass


def _ensure_wrapper_script(wrapper_path: Path, target: str) -> None:
    """Write a regular executable wrapper script (never a symlink) to target.

    sccache keys its in-memory compiler table by canonicalized path while storing
    the un-canonicalized path as the compiler executable; a symlink to the real
    toolchain clippy-driver therefore caches this worktree's ephemeral path under
    the shared toolchain key and breaks other worktrees once deleted.
    Use Python rather than /bin/sh so dash does not strip hyphenated env vars
    such as CARGO_BIN_EXE_<binary-with-hyphens>.
    """
    body = (
        f"{_python_shebang()}"
        "import os, sys\n"
        f"target = {target!a}\n"
        "os.execvp(target, [target, *sys.argv[1:]])\n"
    )
    _ensure_executable_file(wrapper_path, body)


def _resolve_base_build_dir(
    env: dict[str, str],
    build_dir: Path | str | None,
    *,
    force: bool,
) -> Path | None:
    if not force:
        if env.get("CI") or env.get("GITHUB_ACTIONS"):
            return None
        if env.get("SHARED_BUILD_DIR", "1") == "0":
            return None

    if build_dir is not None and str(build_dir).strip():
        return Path(build_dir)

    if env.get("INTENT_SHARED_BUILD_DIR") == "1":
        raw_base = env.get("INTENT_SHARED_BUILD_BASE", "").strip()
        current = env.get("CARGO_BUILD_BUILD_DIR", "").strip()
        if raw_base and current:
            # Preserve a distinct subdirectory appended by PARALLEL=1, while
            # staying idempotent when current is already `<raw_base>/v-<key>`
            # (with or without a trailing Windows `{workspace-path-hash}`).
            raw_path = Path(raw_base)
            cur_path = Path(current)
            if cur_path.name == WINDOWS_TEMPLATE_SEGMENT:
                cur_path = cur_path.parent
            if cur_path == raw_path or (cur_path.parent == raw_path and cur_path.name.startswith("v-")):
                return raw_path
            return cur_path
        if current:
            return Path(current)
        if raw_base:
            return Path(raw_base)

    if not force and (
        env.get("CARGO_BUILD_BUILD_DIR")
        or env.get("CARGO_TARGET_DIR")
        or env.get("CARGO_BUILD_TARGET_DIR")
        or env.get("INTENTD_TARGET_DIR")
    ):
        return None

    cache_base = default_cache_base(env)
    if cache_base is None:
        return None
    return cache_base / DEFAULT_SUBPATH


def prepare_env(
    env: dict[str, str],
    intentd_dir: Path | str,
    *,
    build_dir: Path | str | None = None,
    force: bool = False,
) -> dict[str, str]:
    """Return an env dict configured for worktree-isolated shared Cargo builds."""
    result = dict(env)
    base_dir = _resolve_base_build_dir(result, build_dir, force=force)
    if base_dir is None:
        return result

    canonical_intentd = Path(os.path.realpath(str(intentd_dir)))
    result[WORKTREE_ENV] = str(canonical_intentd)
    vendor_key = compute_vendor_key(canonical_intentd)
    effective_build_dir = base_dir / f"v-{vendor_key}" if vendor_key else base_dir

    if _is_windows():
        result["CARGO_BUILD_BUILD_DIR"] = str(effective_build_dir / WINDOWS_TEMPLATE_SEGMENT)
        result["INTENT_SHARED_BUILD_DIR"] = "1"
        result["INTENT_SHARED_BUILD_BASE"] = str(base_dir)
        return result

    wt_key = worktree_key(canonical_intentd)
    wrapper_dir = effective_build_dir / WORKTREE_WRAPPERS_DIR / wt_key
    bin_dir = wrapper_dir / "bin"

    _ensure_executable_file(wrapper_dir / PASSTHROUGH_WRAPPER_NAME, _passthrough_wrapper_body())
    _ensure_file(wrapper_dir / WORKTREE_PATH_FILE, f"{canonical_intentd}\n", mode=0o644)

    shim_exe = sys.executable if (sys.executable and os.path.isabs(sys.executable)) else None
    exe_expr = f"{shim_exe!a}" if shim_exe else "sys.executable or 'python3'"
    shim_body = (
        f"{_python_shebang()}"
        f"{SHIM_MARKER}\n"
        "import os, sys\n"
        f"exe = {exe_expr}\n"
        f"os.execvp(exe, [exe, '-S', '-B', {str(SCRIPT_PATH)!a}, "
        f"'--cargo-shim', '--wrapper-dir', {str(wrapper_dir)!a}, '--', *sys.argv[1:]])\n"
    )
    _ensure_executable_file(bin_dir / "cargo", shim_body)
    _touch_dir(wrapper_dir)

    result["CARGO_BUILD_BUILD_DIR"] = str(effective_build_dir)
    result["INTENT_SHARED_BUILD_DIR"] = "1"
    result["INTENT_SHARED_BUILD_BASE"] = str(base_dir)

    # Scrub any inherited wrapper from another worktree (e.g. a dev-daemon child).
    inherited_rww = result.get("RUSTC_WORKSPACE_WRAPPER", "").strip()
    if inherited_rww and _is_worktree_wrapper_path(Path(inherited_rww)):
        result.pop("RUSTC_WORKSPACE_WRAPPER", None)

    bin_str = str(bin_dir)
    real_bin = os.path.realpath(bin_str)
    path_entries = [p for p in result.get("PATH", "").split(os.pathsep) if p]
    cleaned = [
        p for p in path_entries
        if os.path.realpath(p) != real_bin
        and not _is_worktree_wrapper_path(Path(p))
        and not _is_shim_cargo(Path(p) / "cargo")
    ]
    result["PATH"] = os.pathsep.join([bin_str, *cleaned])
    return result


def _find_next_cargo(wrapper_dir: Path, path_env: str) -> tuple[str | None, str]:
    self_bin = os.path.realpath(str(wrapper_dir / "bin"))
    self_cargo = os.path.realpath(str(wrapper_dir / "bin" / "cargo"))
    kept_entries: list[str] = []
    found: str | None = None
    for entry in path_env.split(os.pathsep):
        if not entry:
            continue
        entry_path = Path(entry)
        if (
            os.path.realpath(entry) == self_bin
            or _is_worktree_wrapper_path(entry_path)
            or _is_shim_cargo(entry_path / "cargo")
        ):
            continue
        kept_entries.append(entry)
        if found is None:
            candidate = entry_path / "cargo"
            if candidate.is_file() and os.access(candidate, os.X_OK):
                if os.path.realpath(str(candidate)) != self_cargo and not _is_shim_cargo(candidate):
                    found = str(candidate)
    return found, os.pathsep.join(kept_entries)


def run_cargo_shim(wrapper_dir: Path, cargo_args: list[str]) -> int:
    _touch_dir(wrapper_dir)
    real_cargo, clean_path = _find_next_cargo(wrapper_dir, os.environ.get("PATH", ""))
    if real_cargo is None:
        print("shared_build_dir: could not locate real cargo on PATH", file=sys.stderr, flush=True)
        return 127

    shim_cargo = str(wrapper_dir / "bin" / "cargo")

    if cargo_args[:1] == ["clippy"]:
        real_cargo_path = Path(real_cargo)
        sibling_clippy = real_cargo_path.with_name("cargo-clippy")
        clippy_bin: str | None = None
        if sibling_clippy.is_file() and os.access(sibling_clippy, os.X_OK):
            clippy_bin = str(sibling_clippy)
        elif not _is_script_file(real_cargo_path):
            # Split-bin installs (e.g. Nix/distro) may place cargo-clippy elsewhere on PATH;
            # skip PATH fallback for `#!` stub scripts used in fixture tests.
            clippy_bin = shutil.which("cargo-clippy", path=clean_path)
        if clippy_bin:
            env = os.environ.copy()
            env["CARGO"] = shim_cargo
            env.pop("RUSTC_WORKSPACE_WRAPPER", None)
            os.execve(clippy_bin, [clippy_bin, *cargo_args], env)

    env = os.environ.copy()
    existing = env.get("RUSTC_WORKSPACE_WRAPPER", "").strip()
    if existing:
        existing_path = Path(existing)
        if not existing_path.is_absolute():
            resolved = shutil.which(existing, path=clean_path)
            if resolved:
                existing_path = Path(resolved)
        # Keep the wrapper basename (for cargo clippy / PARALLEL=1) as a regular
        # exec script with an absolute target so wrappers never resolve relative
        # to wrap-<hash>/ and never alias the toolchain binary via symlinks in sccache.
        existing_abs = Path(os.path.abspath(str(existing_path)))
        real_wrapper_dir = os.path.realpath(str(wrapper_dir))
        try:
            in_wrapper_dir = os.path.commonpath(
                [real_wrapper_dir, os.path.realpath(str(existing_abs.parent))]
            ) == real_wrapper_dir
        except ValueError:
            in_wrapper_dir = False
        if in_wrapper_dir:
            try:
                link_target = os.readlink(existing_abs)
            except OSError:
                link_target = None
            if link_target is not None:
                # Resolve only this wrapper symlink (not multicall proxy targets like
                # ~/.cargo/bin/clippy-driver -> rustup) so argv[0] dispatch stays intact.
                resolved_target = os.path.abspath(
                    os.path.join(str(existing_abs.parent), link_target)
                )
                _ensure_wrapper_script(existing_abs, resolved_target)
        else:
            target_str = str(existing_abs)
            target_key = hashlib.sha256(os.fsencode(target_str)).hexdigest()[:12]
            wrapper_path = wrapper_dir / f"wrap-{target_key}" / existing_abs.name
            _ensure_wrapper_script(wrapper_path, target_str)
            env["RUSTC_WORKSPACE_WRAPPER"] = str(wrapper_path)
    else:
        passthrough = wrapper_dir / PASSTHROUGH_WRAPPER_NAME
        _ensure_executable_file(passthrough, _passthrough_wrapper_body())
        env["RUSTC_WORKSPACE_WRAPPER"] = str(passthrough)

    os.execve(real_cargo, [real_cargo, *cargo_args], env)
    return 127


def _env_minutes(env: dict[str, str], name: str) -> float | None:
    try:
        value = float(env.get(name, "").strip())
    except ValueError:
        return None
    return value * 60 if value > 0 else None


def _env_seconds(env: dict[str, str], name: str, default: float, *, allow_zero: bool = False) -> float:
    try:
        value = float(env.get(name, "").strip())
    except ValueError:
        return default
    return value if value > 0 or (allow_zero and value == 0) else default


def _exit_status(code: int, *, reraise: bool) -> int:
    """Shell-style status; with reraise, die of the child's signal as the old exec did."""
    if code >= 0:
        return code
    if reraise:
        signal.signal(-code, signal.SIG_DFL)
        os.kill(os.getpid(), -code)
    return 128 - code


def _die_with_parent(parent: int):
    """preexec_fn: SIGTERM the child if the wrapper dies, as killing the exec'd PID used to."""
    try:
        import ctypes
        prctl = ctypes.CDLL(None, use_errno=True).prctl
    except (ImportError, OSError, AttributeError):
        return None

    def arm() -> None:
        prctl(1, signal.SIGTERM)  # PR_SET_PDEATHSIG
        if os.getppid() != parent:
            os.kill(os.getpid(), signal.SIGTERM)

    return arm


def _fmt_duration(seconds: float) -> str:
    hours, rest = divmod(max(0, int(seconds)), 3600)
    minutes, secs = divmod(rest, 60)
    if hours:
        return f"{hours}h{minutes:02d}m"
    if minutes:
        return f"{minutes}m{secs:02d}s"
    return f"{secs}s"


def _proc_read(pid: int, name: str) -> bytes | None:
    try:
        with open(f"/proc/{pid}/{name}", "rb") as handle:
            return handle.read()
    except OSError:
        return None


def _proc_stat_fields(pid: int) -> list[bytes] | None:
    raw = _proc_read(pid, "stat")
    if raw is None or b")" not in raw:
        return None
    # Fields after the parenthesised comm: state, ppid, ..., starttime (index 19).
    return raw.rsplit(b")", 1)[1].split()


def _is_descendant(pid: int, ancestor: int) -> bool:
    for _ in range(64):
        if pid == ancestor:
            return True
        fields = _proc_stat_fields(pid)
        if not fields or len(fields) < 2:
            return False
        pid = int(fields[1])
        if pid <= 1:
            return False
    return False


def _read_flocks() -> list[tuple[str, bool, int, int]]:
    """(lock id, is a blocked waiter, pid, inode) for every FLOCK row in /proc/locks."""
    try:
        with open("/proc/locks", encoding="ascii", errors="replace") as handle:
            text = handle.read()
    except OSError:
        return []
    rows = []
    for line in text.splitlines():
        parts = line.split()
        if len(parts) < 2:
            continue
        lock_id, rest = parts[0], parts[1:]
        waiting = rest[0] == "->"
        if waiting:
            rest = rest[1:]
        if len(rest) < 5 or rest[0] != "FLOCK":
            continue
        try:
            rows.append((lock_id, waiting, int(rest[3]), int(rest[4].rsplit(":", 1)[1])))
        except (ValueError, IndexError):
            continue
    return rows


def _subdirs(path: Path) -> list[Path]:
    try:
        return [entry for entry in path.iterdir() if not entry.name.startswith(".") and entry.is_dir()]
    except OSError:
        return []


def _build_locks(lock_root: Path) -> dict[int, Path]:
    """Inode -> lock path for `<root>/<profile>/` and, with --target, `<root>/<triple>/<profile>/`."""
    locks: dict[int, Path] = {}
    for entry in _subdirs(lock_root):
        lock = entry / BUILD_LOCK_NAME
        try:
            locks[os.stat(lock).st_ino] = lock
            continue
        except OSError:
            pass
        for profile in _subdirs(entry):
            lock = profile / BUILD_LOCK_NAME
            try:
                locks[os.stat(lock).st_ino] = lock
            except OSError:
                continue
    return locks


def find_blocked(lock_root: Path, root_pid: int) -> list[tuple[int, int, Path]]:
    """(waiter pid, holder pid or 0, lock path) for root_pid's descendants blocked on a build-dir lock."""
    locks = _build_locks(lock_root)
    if not locks:
        return []
    rows = _read_flocks()
    holders = {lock_id: pid for lock_id, waiting, pid, _ in rows if not waiting}
    return [
        (pid, holders.get(lock_id, 0), locks[inode])
        for lock_id, waiting, pid, inode in rows
        if waiting and inode in locks and _is_descendant(pid, root_pid)
    ]


def _process_age(pid: int) -> float | None:
    fields = _proc_stat_fields(pid)
    try:
        with open("/proc/uptime", encoding="ascii") as handle:
            uptime = float(handle.read().split()[0])
        start_ticks = int(fields[19]) if fields and len(fields) > 19 else None
    except (OSError, ValueError, IndexError):
        return None
    if start_ticks is None:
        return None
    return uptime - start_ticks / os.sysconf("SC_CLK_TCK")


def describe_holder(pid: int) -> str:
    if pid <= 0:
        return "held by a process /proc/locks does not name"
    raw_cmd = _proc_read(pid, "cmdline")
    if not raw_cmd:
        return f"held by PID {pid} (exited)"
    environ = {}
    for item in (_proc_read(pid, "environ") or b"").split(b"\0"):
        key, sep, value = item.partition(b"=")
        if sep:
            environ[os.fsdecode(key)] = os.fsdecode(value)
    worktree = environ.get(WORKTREE_ENV)
    if not worktree:
        try:
            worktree = os.readlink(f"/proc/{pid}/cwd")
        except OSError:
            worktree = "unknown"
    argv = [os.fsdecode(arg) for arg in raw_cmd.split(b"\0") if arg]
    shown = [os.path.basename(argv[0])]
    for arg in argv[1:]:
        if arg.startswith("--config") or arg == "--" or len(shown) >= 5:
            break
        arg = " ".join(arg.split())
        shown.append(arg if len(arg) <= 40 else arg[:39] + "…")
    details = [f"worktree {worktree}", " ".join(shown)]
    if environ.get(TARGET_ENV):
        details.insert(0, f"target {environ[TARGET_ENV]}")
    age = _process_age(pid)
    running = f", running {_fmt_duration(age)}" if age is not None else ""
    return f"held by PID {pid}{running} ({', '.join(details)})"


def _lock_say(message: str) -> None:
    print(f"{LOCK_TAG} {message}", file=sys.stderr, flush=True)


def _lock_hint(target: str, env: dict[str, str]) -> str:
    rerun = f"SHARED_BUILD_DIR=0 make {target}" if target != "cargo" else "SHARED_BUILD_DIR=0"
    give_up = "" if env.get("LOCK_WAIT_MAX", "").strip() else " Set LOCK_WAIT_MAX=<minutes> to give up on its own."
    return (
        "Another worktree still holds the lock. Fallbacks: run scoped tests with "
        "make test-select E='<filterset>' (own gate dir, no shared lock); "
        f"rerun with {rerun} (this worktree's own build dir, cold build); "
        f"or let CI run this gate.{give_up}"
    )


def _watch_enabled(env: dict[str, str]) -> Path | None:
    if os.name != "posix" or env.get("LOCK_WAIT_WATCH", "1") == "0":
        return None
    if env.get("INTENT_SHARED_BUILD_DIR") != "1" or not os.path.isfile("/proc/locks"):
        return None
    build_dir = env.get("CARGO_BUILD_BUILD_DIR", "").strip()
    if not build_dir or WINDOWS_TEMPLATE_SEGMENT in build_dir:
        return None
    try:
        watcher = int(env.get(WATCHER_ENV, "0"))
    except ValueError:
        watcher = 0
    if watcher > 0 and _is_descendant(os.getpid(), watcher):
        return None
    return Path(build_dir)


def run_command(
    cmd: list[str],
    env: dict[str, str],
    *,
    target: str | None = None,
    cwd: str | None = None,
    exec_unwatched: bool = False,
) -> int:
    """Run cmd with an env from prepare_env, reporting waits on the shared build-dir lock."""
    env = dict(env)
    if target:
        env[TARGET_ENV] = target
    label = env.get(TARGET_ENV) or "cargo"
    lock_root = _watch_enabled(env)
    if lock_root is None:
        if exec_unwatched:
            if cwd:
                os.chdir(cwd)
            os.execvpe(cmd[0], cmd, env)
        return _exit_status(subprocess.run(cmd, env=env, cwd=cwd, check=False).returncode, reraise=False)

    env[WATCHER_ENV] = str(os.getpid())
    poll = _env_seconds(env, "LOCK_WAIT_POLL", 2.0)
    grace = _env_seconds(env, "LOCK_WAIT_GRACE", 5.0, allow_zero=True)
    report_every = _env_seconds(env, "LOCK_WAIT_REPORT", 60.0)
    hint_after = _env_minutes(env, "LOCK_WAIT_HINT") or 600.0
    give_up_after = _env_minutes(env, "LOCK_WAIT_MAX")

    child: subprocess.Popen | None = None
    pending: list[int] = []

    def forward(signum: int, _frame: object) -> None:
        if child is None:
            pending.append(signum)
            return
        try:
            child.send_signal(signum)
        except OSError:
            pass

    previous = {sig: signal.signal(sig, forward) for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)}
    try:
        child = subprocess.Popen(cmd, env=env, cwd=cwd, preexec_fn=_die_with_parent(os.getpid()))
        for signum in pending:
            forward(signum, None)
        wait_started: float | None = None
        next_report = 0.0
        reported = hinted = False
        while True:
            try:
                code = child.wait(timeout=poll)
            except subprocess.TimeoutExpired:
                code = None
            blocked = [] if code is not None else find_blocked(lock_root, child.pid)
            now = time.monotonic()
            if not blocked:
                if reported and wait_started is not None:
                    _lock_say(f"{label}: got the shared Cargo build-dir lock after {_fmt_duration(now - wait_started)}.")
                wait_started = None
                if code is not None:
                    break
                continue
            if wait_started is None:
                wait_started, next_report, reported, hinted = now, now + grace, False, False
            waited = now - wait_started
            if now >= next_report:
                _, holder, lock = blocked[0]
                _lock_say(
                    f"{label}: waiting {_fmt_duration(waited)} for the shared Cargo build-dir lock "
                    f"{lock}; {describe_holder(holder)}"
                )
                next_report, reported = now + report_every, True
            if not hinted and (waited >= hint_after or (give_up_after is not None and waited >= give_up_after)):
                _lock_say(_lock_hint(label, env))
                hinted = True
            if give_up_after is not None and waited >= give_up_after:
                _lock_say(
                    f"{label}: gave up after {_fmt_duration(waited)} "
                    f"(LOCK_WAIT_MAX={env['LOCK_WAIT_MAX'].strip()}); stopping the blocked command."
                )
                for waiter, _, _ in blocked:
                    try:
                        os.kill(waiter, signal.SIGTERM)
                    except OSError:
                        pass
                forward(signal.SIGTERM, None)
                try:
                    child.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    child.kill()
                    child.wait()
                return LOCK_GAVE_UP_EXIT
    finally:
        for sig, handler in previous.items():
            signal.signal(sig, handler)
    return _exit_status(code, reraise=exec_unwatched)


def main(argv: list[str] | None = None) -> int:
    raw = list(sys.argv[1:] if argv is None else argv)
    if "--" in raw:
        split = raw.index("--")
        opts, rest = raw[:split], raw[split + 1:]
    else:
        opts, rest = raw, []

    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--cargo-shim", action="store_true")
    parser.add_argument("--wrapper-dir")
    parser.add_argument("--intentd-dir")
    parser.add_argument("--build-dir")
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--target")
    args = parser.parse_args(opts)

    if args.cargo_shim:
        if not args.wrapper_dir:
            parser.error("--cargo-shim requires --wrapper-dir")
        return run_cargo_shim(Path(args.wrapper_dir), rest)

    if not args.intentd_dir:
        parser.error("--intentd-dir is required")
    if not rest:
        parser.error("missing command after --")

    env = prepare_env(
        os.environ,
        Path(args.intentd_dir),
        build_dir=args.build_dir,
        force=args.force,
    )
    return run_command(rest, env, target=args.target, exec_unwatched=True)


if __name__ == "__main__":
    raise SystemExit(main())
