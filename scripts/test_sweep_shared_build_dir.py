"""Regression and end-to-end tests for safe shared Cargo build cache sweeping."""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import shared_build_dir  # noqa: E402
import sweep_shared_build_dir as sweeper  # noqa: E402
from make_fixture_env import fixture_env  # noqa: E402

HAS_PROC = Path("/proc/self/fd").is_dir()
OLD = time.time() - 10 * 24 * 3600
MID = time.time() - 2 * 24 * 3600
FRESH = time.time() - 60


def _has_real_cargo() -> bool:
    return shutil.which("cargo") is not None


def _set_tree_times(path: Path, ts: float) -> None:
    def _touch(p: Path) -> None:
        if p.is_symlink():
            try:
                os.utime(p, (ts, ts), follow_symlinks=False)
            except (NotImplementedError, OSError):
                pass
        elif p.exists():
            os.utime(p, (ts, ts))

    if path.is_symlink():
        _touch(path)
        return
    if path.is_dir():
        for root, dirs, files in os.walk(path, topdown=False, followlinks=False):
            for name in files:
                _touch(Path(root) / name)
            for name in dirs:
                _touch(Path(root) / name)
        _touch(path)
    else:
        _touch(path)


def _make_unit(
    profile: Path,
    crate: str,
    unit_hash: str,
    *,
    ts: float,
    size: int = 4096,
    with_build: bool = False,
    fp_token: str | None = None,
    dep_tokens: list[tuple[str, str]] | None = None,
) -> list[Path]:
    """Create a synthetic Cargo compilation unit across .fingerprint, deps, and optionally build."""
    created: list[Path] = []
    fp_dir = profile / ".fingerprint" / f"{crate}-{unit_hash}"
    fp_dir.mkdir(parents=True, exist_ok=True)
    token = fp_token or unit_hash
    (fp_dir / f"lib-{crate.replace('-', '_')}").write_text(token, encoding="utf-8")
    deps_json = []
    for dep_name, dep_tok in (dep_tokens or []):
        # Cargo stores the 64-bit fingerprint in little-endian byte order relative to the token file.
        le_int = int.from_bytes(bytes.fromhex(dep_tok), "little")
        deps_json.append([0, dep_name, False, le_int])
    (fp_dir / f"lib-{crate.replace('-', '_')}.json").write_text(
        json.dumps({"deps": deps_json}),
        encoding="utf-8",
    )
    (fp_dir / "invoked.timestamp").write_bytes(b"ts")
    created.append(fp_dir)

    deps_dir = profile / "deps"
    deps_dir.mkdir(parents=True, exist_ok=True)
    mod_name = crate.replace("-", "_")
    rlib = profile / f"deps/lib{mod_name}-{unit_hash}.rlib"
    rmeta = profile / f"deps/lib{mod_name}-{unit_hash}.rmeta"
    dep_file = profile / f"deps/lib{mod_name}-{unit_hash}.d"
    rlib.write_bytes(b"x" * size)
    rmeta.write_bytes(b"m" * 256)
    dep_file.write_text("", encoding="utf-8")
    created.extend([rlib, rmeta, dep_file])

    if with_build:
        bdir = profile / "build" / f"{crate}-{unit_hash}"
        (bdir / "out").mkdir(parents=True, exist_ok=True)
        (bdir / "out" / "libnative.a").write_bytes(b"a" * size)
        created.append(bdir)

    for item in created:
        _set_tree_times(item, ts)
    return created


def _make_wrapper(
    build_root: Path,
    key: str,
    *,
    ts: float,
    worktree_path: Path | None = None,
    symlink_target: Path | None = None,
) -> Path:
    wdir = build_root / shared_build_dir.WORKTREE_WRAPPERS_DIR / key
    (wdir / "bin").mkdir(parents=True, exist_ok=True)
    (wdir / "bin" / "cargo").write_text("#!/bin/sh\n", encoding="utf-8")
    (wdir / "rustc-workspace-wrapper").write_text("#!/bin/sh\nexec \"$@\"\n", encoding="utf-8")
    if worktree_path is not None:
        (wdir / shared_build_dir.WORKTREE_PATH_FILE).write_text(f"{worktree_path}\n", encoding="utf-8")
    if symlink_target is not None:
        wrap_sub = wdir / "wrap-123456789abc"
        wrap_sub.mkdir(parents=True, exist_ok=True)
        (wrap_sub / "clippy-driver").symlink_to(symlink_target)
    _set_tree_times(wdir, ts)
    return wdir


@unittest.skipIf(sweeper.fcntl is None, "shared-cache sweeping requires flock")
class SweepSharedBuildDirTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory(prefix="sweep shared cache ")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(os.path.realpath(self.temp.name))
        self.cache = self.root / "cache" / "intent" / "cargo-build-dir"
        self.cache.mkdir(parents=True)
        (self.cache / "CACHEDIR.TAG").write_text("Signature: 8a477f597d28d172789f06886806bc55\n")
        self.logs: list[str] = []

    def log(self, msg: str) -> None:
        self.logs.append(msg)

    def test_missing_build_dir_is_clean_noop(self) -> None:
        missing = self.root / "does-not-exist"
        rc = sweeper.main(["--build-dir", str(missing)])
        self.assertEqual(rc, 0)

    def test_refuses_unsafe_paths_and_unrelated_directories(self) -> None:
        # Non-cache directory with user files.
        user_dir = self.root / "documents"
        user_dir.mkdir()
        (user_dir / "notes.txt").write_text("precious")
        self.assertEqual(sweeper.main(["--build-dir", str(user_dir)]), 2)
        self.assertTrue((user_dir / "notes.txt").is_file())

        # Unrelated directory containing generic "tmp/", "*/build/", or non-hash "v-notes/" must be refused.
        generic_dir = self.root / "projects"
        (generic_dir / "tmp").mkdir(parents=True)
        (generic_dir / "app" / "build").mkdir(parents=True)
        (generic_dir / "v-notes").mkdir(parents=True)
        (generic_dir / "v-notes" / "draft.md").write_text("keep me")
        _set_tree_times(generic_dir, OLD)
        self.assertEqual(sweeper.main(["--build-dir", str(generic_dir)]), 2)
        self.assertTrue((generic_dir / "v-notes" / "draft.md").is_file())

        # A valid-looking hash name without Cargo cache markers must also be refused.
        fake_v = self.root / "fake-v-parent"
        (fake_v / "v-0123456789abcdef").mkdir(parents=True)
        (fake_v / "v-0123456789abcdef" / "user.txt").write_text("keep me")
        self.assertEqual(sweeper.main(["--build-dir", str(fake_v)]), 2)
        self.assertTrue((fake_v / "v-0123456789abcdef" / "user.txt").is_file())

        # Directory inside a git checkout.
        repo = self.root / "repo"
        (repo / ".git").mkdir(parents=True)
        sub = repo / "cache"
        sub.mkdir()
        (sub / "CACHEDIR.TAG").write_text("Signature: 8a477f597d28d172789f06886806bc55\n")
        self.assertEqual(sweeper.main(["--build-dir", str(sub)]), 2)

        # $HOME itself.
        home_dir = self.root / "fake-home"
        home_dir.mkdir()
        (home_dir / "CACHEDIR.TAG").write_text("Signature: 8a477f597d28d172789f06886806bc55\n")
        env = {"HOME": str(home_dir)}
        with self.assertRaises(sweeper.RefusalError):
            sweeper.validate_build_dir(home_dir, env=env)

        # Symlink as top-level build dir.
        link = self.root / "cache-link"
        link.symlink_to(self.cache)
        self.assertEqual(sweeper.main(["--build-dir", str(link)]), 2)

    def test_prunes_stale_units_atomically_and_keeps_fresh_units_and_their_deps(self) -> None:
        vroot = self.cache / "v-aabbccdd11223344"
        profile = vroot / "debug"
        profile.mkdir(parents=True)
        (profile / ".cargo-build-lock").touch()

        # Stale workspace crate (10d old, no fresh dependents) -> removed completely.
        stale_paths = _make_unit(profile, "intent-core", "1111111111111111", ts=OLD, size=65536, with_build=True)
        # Old external dep (10d old, simulating noatime) referenced by a fresh workspace unit -> KEPT!
        ext_tok = "22602434604c5a44"
        dep_paths = _make_unit(profile, "serde", "2222222222222222", ts=OLD, size=32768, fp_token=ext_tok)
        # Fresh workspace unit (1m old) depending on serde -> KEPT!
        fresh_paths = _make_unit(
            profile,
            "intent-services",
            "3333333333333333",
            ts=FRESH,
            size=16384,
            dep_tokens=[("serde", ext_tok)],
        )
        # Stale unreferenced external dep (10d old) -> removed completely.
        old_ext_paths = _make_unit(profile, "old-dep", "4444444444444444", ts=OLD, size=32768)

        # Dry run deletes nothing.
        dry = sweeper.sweep_shared_cache(
            self.cache, max_age_seconds=3 * 24 * 3600, dry_run=True, log=self.log
        )
        self.assertEqual(dry.units_removed, 2)
        self.assertGreater(dry.bytes_freed, 0)
        for p in stale_paths + dep_paths + fresh_paths + old_ext_paths:
            self.assertTrue(p.exists(), f"dry-run removed {p}")

        # Real sweep deletes stale units atomically and keeps fresh unit + its dependency.
        res = sweeper.sweep_shared_cache(
            self.cache, max_age_seconds=3 * 24 * 3600, dry_run=False, log=self.log
        )
        self.assertEqual(res.failures, 0)
        self.assertEqual(res.units_removed, 2)
        for p in stale_paths + old_ext_paths:
            self.assertFalse(p.exists(), f"stale artifact {p} was not removed")
        for p in dep_paths + fresh_paths:
            self.assertTrue(p.exists(), f"fresh/referenced artifact {p} was removed")

    def test_active_cargo_lock_skips_profile_and_its_wrappers_while_other_roots_sweep(self) -> None:
        active_root = self.cache / "v-1111111111111111"
        active_profile = active_root / "debug"
        active_profile.mkdir(parents=True)
        active_lock = active_profile / ".cargo-build-lock"
        active_lock.touch()
        active_stale = _make_unit(active_profile, "intent-core", "aaaaaaaaaaaaaaaa", ts=OLD)
        active_orphan_wrapper = _make_wrapper(
            active_root,
            "aaaaaaaaaaaaaaaaaaaaaaaa",
            ts=OLD,
            worktree_path=self.root / "deleted-wt-active",
        )

        idle_root = self.cache / "v-2222222222222222"
        idle_profile = idle_root / "debug"
        idle_profile.mkdir(parents=True)
        (idle_profile / ".cargo-build-lock").touch()
        idle_stale = _make_unit(idle_profile, "intent-core", "bbbbbbbbbbbbbbbb", ts=OLD)
        idle_orphan_wrapper = _make_wrapper(
            idle_root,
            "bbbbbbbbbbbbbbbbbbbbbbbb",
            ts=OLD,
            worktree_path=self.root / "deleted-wt-idle",
        )

        with active_lock.open("rb") as handle:
            sweeper.fcntl.flock(handle, sweeper.fcntl.LOCK_EX)
            res = sweeper.sweep_shared_cache(
                self.cache,
                max_age_seconds=3 * 24 * 3600,
                min_idle_seconds=60,
                dry_run=False,
                log=self.log,
            )

        self.assertEqual(res.profiles_skipped_locked, 1)
        for p in active_stale:
            self.assertTrue(p.exists(), "locked profile artifact was deleted")
        self.assertTrue(active_orphan_wrapper.exists(), "wrapper in locked build root was deleted")

        for p in idle_stale:
            self.assertFalse(p.exists(), "idle profile stale artifact was not deleted")
        self.assertFalse(idle_orphan_wrapper.exists(), "idle root orphaned wrapper was not deleted")

    def test_wrapper_pruning_respects_live_worktree_grace_legacy_and_symlinks(self) -> None:
        live_wt = self.root / "live-worktree" / "packages" / "intentd"
        live_wt.mkdir(parents=True)
        target_bin = self.root / "real-clippy-driver"
        target_bin.write_text("#!/bin/sh\n")

        # 1. Live worktree wrapper (even if old) -> KEPT.
        w_live = _make_wrapper(self.cache, "111111111111111111111111", ts=OLD, worktree_path=live_wt)
        # 2. Orphaned worktree wrapper past grace period (with symlink inside) -> REMOVED, symlink target KEPT!
        w_orphan_old = _make_wrapper(
            self.cache,
            "222222222222222222222222",
            ts=MID,
            worktree_path=self.root / "deleted-old",
            symlink_target=target_bin,
        )
        # 3. Orphaned worktree wrapper within grace period -> KEPT.
        w_orphan_fresh = _make_wrapper(
            self.cache,
            "333333333333333333333333",
            ts=FRESH,
            worktree_path=self.root / "deleted-just-now",
        )
        # 4. Legacy wrapper (no worktree-path) older than max_age -> REMOVED.
        w_legacy_old = _make_wrapper(self.cache, "444444444444444444444444", ts=OLD)
        # 5. Legacy wrapper (no worktree-path) younger than max_age -> KEPT.
        w_legacy_recent = _make_wrapper(self.cache, "555555555555555555555555", ts=MID)

        res = sweeper.sweep_shared_cache(
            self.cache,
            max_age_seconds=3 * 24 * 3600,
            min_idle_seconds=3600,
            dry_run=False,
            log=self.log,
        )
        self.assertEqual(res.failures, 0)
        self.assertEqual(res.wrappers_removed, 2)
        self.assertTrue(w_live.exists())
        self.assertFalse(w_orphan_old.exists())
        self.assertTrue(target_bin.is_file(), "symlink target inside wrapper was deleted")
        self.assertTrue(w_orphan_fresh.exists())
        self.assertFalse(w_legacy_old.exists())
        self.assertTrue(w_legacy_recent.exists())

    @unittest.skipUnless(HAS_PROC, "needs /proc")
    def test_open_file_in_unit_keeps_unit_even_when_stale(self) -> None:
        profile = self.cache / "debug"
        profile.mkdir(parents=True)
        (profile / ".cargo-build-lock").touch()
        busy_paths = _make_unit(profile, "busy-crate", "cccccccccccccccc", ts=OLD, size=8192)
        open_target = profile / "deps" / "libbusy_crate-cccccccccccccccc.rlib"

        child = subprocess.Popen(
            [
                sys.executable,
                "-c",
                f"import time; f = open({str(open_target)!r}, 'rb'); print(1, flush=True); time.sleep(60)",
            ],
            stdout=subprocess.PIPE,
            text=True,
        )
        try:
            child.stdout.readline()
            res = sweeper.sweep_shared_cache(
                self.cache, max_age_seconds=3 * 24 * 3600, dry_run=False, log=self.log
            )
            self.assertEqual(res.units_removed, 0)
            for p in busy_paths:
                self.assertTrue(p.exists(), f"in-use artifact {p} was deleted")
        finally:
            child.kill()
            child.wait()
            child.stdout.close()

    def test_dry_run_creates_no_lock_file(self) -> None:
        profile = self.cache / "debug"
        profile.mkdir(parents=True)
        _make_unit(profile, "stale-crate", "dddddddddddddddd", ts=OLD)
        lock_file = profile / ".cargo-build-lock"
        self.assertFalse(lock_file.exists())

        sweeper.sweep_shared_cache(self.cache, max_age_seconds=3 * 24 * 3600, dry_run=True, log=self.log)
        self.assertFalse(lock_file.exists(), "--dry-run must not create lock files")

    def test_max_gb_evicts_oldest_idle_units_while_keeping_recent_ones(self) -> None:
        profile = self.cache / "debug"
        profile.mkdir(parents=True)
        (profile / ".cargo-build-lock").touch()

        # All three are younger than 3 days, so age pass keeps them; max_bytes forces eviction of oldest idle one.
        old_idle = _make_unit(profile, "crate-a", "1010101010101010", ts=MID, size=128 * 1024)
        newer_idle = _make_unit(profile, "crate-b", "2020202020202020", ts=MID + 3600, size=128 * 1024)
        very_fresh = _make_unit(profile, "crate-c", "3030303030303030", ts=FRESH, size=128 * 1024)

        res = sweeper.sweep_shared_cache(
            self.cache,
            max_age_seconds=3 * 24 * 3600,
            max_bytes=200 * 1024,
            min_idle_seconds=3600,
            dry_run=False,
            log=self.log,
        )
        self.assertEqual(res.failures, 0)
        self.assertFalse(old_idle[0].exists(), "oldest idle unit should be evicted first")
        self.assertTrue(very_fresh[0].exists(), "fresh unit within min-idle-seconds must survive")
        self.assertTrue(newer_idle[0].exists() or res.units_removed == 2)

    def test_empty_stale_vendor_subdir_is_removed_and_root_preserved(self) -> None:
        stale_vendor = self.cache / "v-dirty-0000000000000000"
        profile = stale_vendor / "debug"
        profile.mkdir(parents=True)
        (profile / ".cargo-build-lock").touch()
        _make_unit(profile, "old-vend", "eeeeeeeeeeeeeeee", ts=OLD)
        _make_wrapper(stale_vendor, "eeeeeeeeeeeeeeeeeeeeeeee", ts=OLD, worktree_path=self.root / "gone")
        _set_tree_times(stale_vendor, OLD)

        res = sweeper.sweep_shared_cache(
            self.cache, max_age_seconds=3 * 24 * 3600, min_idle_seconds=60, dry_run=False, log=self.log
        )
        self.assertEqual(res.failures, 0)
        self.assertFalse(stale_vendor.exists(), "empty stale v-* subdir should be removed")
        self.assertTrue(self.cache.is_dir(), "cache root itself must remain")

    def test_pass3_retains_root_with_unclassified_files_or_nested_subtrees(self) -> None:
        # Unclassified user file inside an otherwise-empty stale v-* root must NOT be deleted.
        v_with_extra = self.cache / "v-aaaaaaaaaaaaaaaa"
        v_profile = v_with_extra / "debug"
        v_profile.mkdir(parents=True)
        (v_profile / ".cargo-build-lock").touch()
        _make_unit(v_profile, "old-vend", "1234567890abcdef", ts=OLD)
        (v_profile / "deps" / "unhashed_custom_file.txt").write_text("keep")
        _set_tree_times(v_with_extra, OLD)

        # Nested parallel-t8/intent-gates/<owner> subtree must NOT be deleted by Pass 3.
        p_with_gates = self.cache / "parallel-t8"
        gate_file = p_with_gates / "intent-gates" / ("a" * 64) / "debug" / "keep.bin"
        gate_file.parent.mkdir(parents=True)
        gate_file.write_bytes(b"gate")
        p_profile = p_with_gates / "debug"
        p_profile.mkdir(parents=True)
        (p_profile / ".cargo-build-lock").touch()
        _make_unit(p_profile, "old-par", "fedcba0987654321", ts=OLD)
        _set_tree_times(p_with_gates, OLD)

        # Non-canonical v-notes inside cache root is ignored completely.
        non_canonical = self.cache / "v-notes"
        non_canonical.mkdir()
        (non_canonical / "memo.txt").write_text("keep")
        _set_tree_times(non_canonical, OLD)

        res = sweeper.sweep_shared_cache(
            self.cache, max_age_seconds=3 * 24 * 3600, min_idle_seconds=60, dry_run=False, log=self.log
        )
        self.assertEqual(res.failures, 0)
        self.assertEqual(res.units_removed, 2)
        self.assertTrue((v_profile / "deps" / "unhashed_custom_file.txt").is_file())
        self.assertTrue(gate_file.is_file(), "parallel-t*/intent-gates subtree was deleted")
        self.assertTrue((non_canonical / "memo.txt").is_file(), "non-canonical v-* dir was deleted")

    def test_dry_run_without_noatime_does_not_self_poison_subsequent_sweep(self) -> None:
        # Simulate macOS / O_NOATIME fallback where reading metadata files bumps their atime to now.
        vroot = self.cache / "v-bbbbbbbbbbbbbbbb"
        profile = vroot / "debug"
        profile.mkdir(parents=True)
        (profile / ".cargo-build-lock").touch()
        stale_paths = _make_unit(profile, "stale-crate", "abababababababab", ts=OLD, size=8192)
        orphan_wrapper = _make_wrapper(
            vroot, "abababababababababababab", ts=OLD, worktree_path=self.root / "deleted-macos"
        )
        _set_tree_times(vroot, OLD)

        def read_bumping_atime(path: Path, *, max_bytes: int) -> str | None:
            text = path.read_text(encoding="utf-8")
            st = os.lstat(path)
            os.utime(path, (time.time(), st.st_mtime))
            return text[:max_bytes]

        with mock.patch.object(sweeper, "_read_text_noatime", side_effect=read_bumping_atime):
            dry = sweeper.sweep_shared_cache(
                self.cache, max_age_seconds=3 * 24 * 3600, min_idle_seconds=60, dry_run=True, log=self.log
            )
            self.assertEqual(dry.units_removed, 1)
            self.assertEqual(dry.wrappers_removed, 1)

            real = sweeper.sweep_shared_cache(
                self.cache, max_age_seconds=3 * 24 * 3600, min_idle_seconds=60, dry_run=False, log=self.log
            )
            self.assertEqual(real.units_removed, 1, "dry-run poisoned unit atime")
            self.assertEqual(real.wrappers_removed, 1, "dry-run poisoned wrapper atime")
            for p in stale_paths:
                self.assertFalse(p.exists())
            self.assertFalse(orphan_wrapper.exists())

    def test_lock_profile_locks_cargo_build_lock_alongside_cargo_lock_and_rejects_symlink(self) -> None:
        profile = self.cache / "debug"
        profile.mkdir(parents=True)
        (profile / ".cargo-lock").touch()
        stale = _make_unit(profile, "old-crate", "cdcdcdcdcdcdcdcd", ts=OLD)

        # Even when .cargo-lock already exists, non-dry _lock_profile must also lock .cargo-build-lock.
        lock_stack = sweeper._lock_profile(profile, dry_run=False)
        self.assertIsNotNone(lock_stack)
        try:
            build_lock = profile / ".cargo-build-lock"
            self.assertTrue(build_lock.is_file())
            with build_lock.open("rb") as probe:
                with self.assertRaises(BlockingIOError):
                    sweeper.fcntl.flock(probe, sweeper.fcntl.LOCK_EX | sweeper.fcntl.LOCK_NB)
        finally:
            lock_stack.close()

        # A symlinked .cargo-build-lock must fail closed (skip profile).
        ext_file = self.root / "outside-lock"
        ext_file.write_text("x")
        (profile / ".cargo-build-lock").unlink()
        (profile / ".cargo-build-lock").symlink_to(ext_file)
        res = sweeper.sweep_shared_cache(
            self.cache, max_age_seconds=3 * 24 * 3600, dry_run=False, log=self.log
        )
        self.assertEqual(res.profiles_skipped_locked, 1)
        self.assertTrue(stale[0].exists(), "profile with symlinked .cargo-build-lock must be skipped")

    def test_makefile_target_dry_run_works(self) -> None:
        env = fixture_env(XDG_CACHE_HOME=str(self.root / "cache"))
        run = subprocess.run(
            ["make", "--no-print-directory", "-C", str(ROOT), "sweep-shared-cache", "DRY_RUN=1"],
            env=env,
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        self.assertIn("[sweep-shared-cache]", run.stdout)


@unittest.skipUnless(_has_real_cargo() and sweeper.fcntl is not None, "requires cargo and flock")
class SweepSharedBuildDirRealCargoTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory(prefix="sweep-real-cargo-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(os.path.realpath(self.temp.name))
        self.cache = self.root / "cache"
        self.ext_dep = self.root / "ext_dep"
        (self.ext_dep / "src").mkdir(parents=True)
        (self.ext_dep / "Cargo.toml").write_text(
            '[package]\nname = "ext_dep"\nversion = "0.1.0"\nedition = "2021"\n'
        )
        (self.ext_dep / "src" / "lib.rs").write_text("pub fn answer() -> i32 { 42 }\n")

    def _write_ws(self, wt: Path, tag: str) -> None:
        (wt / "crates" / "app" / "src").mkdir(parents=True)
        (wt / "Cargo.toml").write_text('[workspace]\nresolver = "2"\nmembers = ["crates/*"]\n')
        (wt / "crates" / "app" / "Cargo.toml").write_text(
            '[package]\nname = "app"\nversion = "0.1.0"\nedition = "2021"\n\n'
            f'[dependencies]\next_dep = {{ path = "{self.ext_dep.as_posix()}", version = "0.1.0" }}\n'
        )
        (wt / "crates" / "app" / "src" / "main.rs").write_text(
            f'fn main() {{ println!("{tag}:{{}}", ext_dep::answer()); }}\n'
        )

    def test_real_cargo_sweep_prunes_deleted_worktree_and_keeps_live_ext_dep_fresh(self) -> None:
        wt_old = self.root / "wt_old"
        wt_live = self.root / "wt_live"
        self._write_ws(wt_old, "old")
        self._write_ws(wt_live, "live")

        shared = self.root / "shared-build"
        env = fixture_env("CARGO_HOME", "RUSTUP_HOME", XDG_CACHE_HOME=str(self.cache))
        env["RUSTUP_AUTO_INSTALL"] = "0"
        env["RUSTC_WRAPPER"] = ""
        env["CARGO_BUILD_RUSTC_WRAPPER"] = ""
        env["INTENT_SCCACHE_DISABLED"] = "1"

        def build(wt: Path) -> dict[str, list[bool]]:
            run = subprocess.run(
                [
                    sys.executable, "-S", "-B", str(ROOT / "scripts" / "shared_build_dir.py"),
                    "--intentd-dir", str(wt),
                    "--build-dir", str(shared),
                    "--force",
                    "--",
                    "cargo", "build", "-p", "app", "--message-format=json",
                ],
                cwd=wt, env=env, capture_output=True, text=True, timeout=120,
            )
            self.assertEqual(run.returncode, 0, run.stderr)
            freshness: dict[str, list[bool]] = {}
            for line in run.stdout.splitlines():
                if not line.startswith("{"):
                    continue
                msg = json.loads(line)
                if msg.get("reason") == "compiler-artifact":
                    name = msg.get("target", {}).get("name")
                    if isinstance(name, str) and isinstance(msg.get("fresh"), bool):
                        freshness.setdefault(name, []).append(msg["fresh"])
            return freshness

        # Keep external dep sources older than OLD so Cargo treats compiled ext_dep as fresh.
        _set_tree_times(self.ext_dep, OLD - 3600)

        # Build wt_old first, backdate everything in the cache to 10 days ago, then delete wt_old.
        build(wt_old)
        _set_tree_times(shared, OLD)
        shutil.rmtree(wt_old)

        # Build wt_live: reuses shared ext_dep (even if ext_dep's timestamps stay old) and compiles fresh wt_live app.
        first_live = build(wt_live)
        self.assertEqual(first_live.get("ext_dep"), [True], first_live)
        # Re-backdate ext_dep files to simulate a noatime mount where reading ext_dep didn't update atime.
        for p in (shared / "debug" / ".fingerprint").glob("ext_dep-*"):
            _set_tree_times(p, OLD)
        for p in (shared / "debug" / "deps").glob("*ext_dep-*"):
            _set_tree_times(p, OLD)

        # Sweep stale items (>3 days) and orphaned wrappers (0 min grace for test).
        res = sweeper.sweep_shared_cache(
            shared, max_age_seconds=3 * 24 * 3600, min_idle_seconds=0, dry_run=False
        )
        self.assertEqual(res.failures, 0)
        self.assertGreaterEqual(res.wrappers_removed, 1, "wt_old orphaned wrapper should be removed")
        self.assertGreaterEqual(res.units_removed, 1, "wt_old stale app unit should be removed")

        # wt_live wrapper must still exist; wt_old wrapper must be gone.
        self.assertFalse((shared / ".worktree-wrappers" / shared_build_dir.worktree_key(wt_old)).exists())
        self.assertTrue((shared / ".worktree-wrappers" / shared_build_dir.worktree_key(wt_live)).is_dir())

        # Rebuilding wt_live after sweep must still find ext_dep AND app completely fresh!
        second_live = build(wt_live)
        self.assertEqual(second_live.get("ext_dep"), [True], second_live)
        self.assertEqual(second_live.get("app"), [True], second_live)


if __name__ == "__main__":
    unittest.main()
