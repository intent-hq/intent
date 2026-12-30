"""End-to-end and contract tests for shared Cargo build-dir worktree isolation."""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import shared_build_dir  # noqa: E402
from make_fixture_env import fixture_env  # noqa: E402

GIT_ENV = {
    "GIT_AUTHOR_NAME": "test",
    "GIT_AUTHOR_EMAIL": "test@example.invalid",
    "GIT_COMMITTER_NAME": "test",
    "GIT_COMMITTER_EMAIL": "test@example.invalid",
    "GIT_CONFIG_GLOBAL": os.devnull,
    "GIT_CONFIG_NOSYSTEM": "1",
}


def _has_real_cargo() -> bool:
    return shutil.which("cargo") is not None


def _parse_cargo_artifact_freshness(stdout: str) -> dict[str, list[bool]]:
    """Map crate target name -> list of `fresh` flags from `cargo --message-format=json`."""
    freshness: dict[str, list[bool]] = {}
    for line in stdout.splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            continue
        if msg.get("reason") != "compiler-artifact":
            continue
        target_name = msg.get("target", {}).get("name")
        if isinstance(target_name, str) and isinstance(msg.get("fresh"), bool):
            freshness.setdefault(target_name, []).append(msg["fresh"])
    return freshness


def _has_real_clippy() -> bool:
    if not _has_real_cargo():
        return False
    run = subprocess.run(
        ["cargo", "clippy", "--version"],
        capture_output=True, text=True, check=False,
    )
    return run.returncode == 0


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _resolve_toolchain_clippy_driver() -> str | None:
    clippy_bin = shutil.which("clippy-driver")
    if not clippy_bin:
        return None
    rustup = Path(os.path.abspath(clippy_bin)).with_name("rustup")
    if rustup.is_file() and os.access(rustup, os.X_OK):
        run = subprocess.run(
            [str(rustup), "which", "clippy-driver"],
            env={**os.environ, "RUSTUP_AUTO_INSTALL": "0"},
            capture_output=True, text=True, check=False,
        )
        resolved = run.stdout.strip()
        if run.returncode == 0 and resolved and Path(resolved).is_file():
            return os.path.realpath(resolved)
        return None
    return os.path.realpath(clippy_bin)


def _cargo_base_env(*, xdg_cache: Path) -> dict[str, str]:
    """Isolated test env that still finds the host's Cargo/rustup toolchain."""
    env = fixture_env("CARGO_HOME", "RUSTUP_HOME", **GIT_ENV, XDG_CACHE_HOME=str(xdg_cache))
    env["RUSTUP_AUTO_INSTALL"] = "0"
    # Override any host [build] rustc-wrapper (e.g. sccache in $CARGO_HOME/config.toml)
    # so temporary test runs never register ephemeral wrapper paths in a shared daemon.
    env["RUSTC_WRAPPER"] = ""
    env["CARGO_BUILD_RUSTC_WRAPPER"] = ""
    env["INTENT_SCCACHE_DISABLED"] = "1"
    return env


def _init_git(repo: Path, env: dict[str, str]) -> None:
    for args in (
        ["init", "-q", "-b", "main"],
        ["add", "-A"],
        ["commit", "-q", "-m", "base"],
        ["update-ref", "refs/remotes/origin/main", "HEAD"],
    ):
        subprocess.run(
            ["git", "-C", str(repo), *args],
            env=env, capture_output=True, text=True, check=True,
        )


def _write_rust_workspace(
    wt: Path,
    ext_dep: Path,
    *,
    core_lib_rs: str,
    services_main_rs: str,
    vendor_lib_rs: str | None = None,
) -> None:
    (wt / "crates" / "intent-core" / "src").mkdir(parents=True, exist_ok=True)
    (wt / "crates" / "intent-services" / "src").mkdir(parents=True, exist_ok=True)

    exclude_line = 'exclude = ["vendor/vend-dep"]\n' if vendor_lib_rs is not None else ""
    (wt / "Cargo.toml").write_text(
        f'[workspace]\nresolver = "2"\nmembers = ["crates/*"]\n{exclude_line}'
    )

    core_deps = f'ext_dep = {{ path = "{ext_dep.as_posix()}", version = "0.1.0" }}\n'
    if vendor_lib_rs is not None:
        (wt / "vendor" / "vend-dep" / "src").mkdir(parents=True, exist_ok=True)
        (wt / "vendor" / "vend-dep" / "Cargo.toml").write_text(
            '[package]\nname = "vend_dep"\nversion = "0.1.0"\nedition = "2021"\n'
        )
        (wt / "vendor" / "vend-dep" / "src" / "lib.rs").write_text(vendor_lib_rs)
        core_deps += 'vend_dep = { path = "../../vendor/vend-dep", version = "0.1.0" }\n'

    (wt / "crates" / "intent-core" / "Cargo.toml").write_text(
        '[package]\nname = "intent-core"\nversion = "0.1.0"\nedition = "2021"\n\n'
        f"[dependencies]\n{core_deps}"
    )
    (wt / "crates" / "intent-core" / "src" / "lib.rs").write_text(core_lib_rs)

    (wt / "crates" / "intent-services" / "Cargo.toml").write_text(
        '[package]\nname = "intent-services"\nversion = "0.1.0"\nedition = "2021"\n\n'
        "[features]\nnats = []\n\n"
        '[dependencies]\nintent-core = { path = "../intent-core", version = "0.1.0" }\n'
    )
    (wt / "crates" / "intent-services" / "src" / "lib.rs").write_text(
        "pub fn service_marker() -> i32 {\n    0\n}\n"
    )
    (wt / "crates" / "intent-services" / "src" / "main.rs").write_text(services_main_rs)


class SharedBuildDirContractTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory(prefix="shared build's ")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(os.path.realpath(self.temp.name))
        self.cache = self.root / "cache"
        self.wt_a = self.root / "wt's a" / "packages" / "intentd"
        self.wt_b = self.root / "wt's b" / "packages" / "intentd"
        self.wt_a.mkdir(parents=True)
        self.wt_b.mkdir(parents=True)

    def test_opt_outs_leave_env_unchanged(self) -> None:
        base = {"HOME": str(self.root), "XDG_CACHE_HOME": str(self.cache), "PATH": "/usr/bin"}
        for extra in (
            {"SHARED_BUILD_DIR": "0"},
            {"CI": "true"},
            {"GITHUB_ACTIONS": "true"},
            {"CARGO_TARGET_DIR": "/tmp/custom-target"},
            {"CARGO_BUILD_TARGET_DIR": "/tmp/custom-build-target"},
            {"CARGO_BUILD_BUILD_DIR": "/tmp/custom-build-dir"},
            {"INTENTD_TARGET_DIR": "/tmp/custom-intentd-target"},
        ):
            with self.subTest(extra=extra):
                before = {**base, **extra}
                after = shared_build_dir.prepare_env(before, self.wt_a)
                self.assertEqual(after, before)

    def test_prepare_env_is_idempotent_and_preserves_parallel_subdir(self) -> None:
        (self.wt_a / "vendor" / "pprof").mkdir(parents=True)
        (self.wt_a / "vendor" / "pprof" / "lib.rs").write_text("pub fn p() {}\n")

        first = shared_build_dir.prepare_env(
            {"XDG_CACHE_HOME": str(self.cache), "PATH": "/usr/bin"},
            self.wt_a,
        )
        second = shared_build_dir.prepare_env(first, self.wt_a)
        self.assertEqual(first, second)
        self.assertIn("/v-", first["CARGO_BUILD_BUILD_DIR"].replace("\\", "/"))
        self.assertEqual(first["CARGO_BUILD_BUILD_DIR"].count("/v-"), 1)

        # Simulate PARALLEL=1 appending /parallel-t8 onto the Makefile base.
        parallel_base = Path(first["INTENT_SHARED_BUILD_BASE"]) / "parallel-t8"
        parallel_env = {
            **first,
            "CARGO_BUILD_BUILD_DIR": str(parallel_base),
        }
        prepared_parallel = shared_build_dir.prepare_env(parallel_env, self.wt_a)
        self.assertTrue(
            prepared_parallel["CARGO_BUILD_BUILD_DIR"].startswith(str(parallel_base) + os.sep),
            prepared_parallel["CARGO_BUILD_BUILD_DIR"],
        )

    def test_different_worktrees_get_distinct_keys_and_symlink_alias_shares_key(self) -> None:
        alias = self.root / "alias-intentd"
        alias.symlink_to(self.wt_a, target_is_directory=True)
        self.assertEqual(
            shared_build_dir.worktree_key(self.wt_a),
            shared_build_dir.worktree_key(alias),
        )
        self.assertNotEqual(
            shared_build_dir.worktree_key(self.wt_a),
            shared_build_dir.worktree_key(self.wt_b),
        )

    def test_prepare_env_records_worktree_path_and_refreshes_wrapper_mtime(self) -> None:
        if os.name == "nt":
            self.skipTest("POSIX wrapper dir metadata test")
        prepared = shared_build_dir.prepare_env(
            {"XDG_CACHE_HOME": str(self.cache), "PATH": "/usr/bin"},
            self.wt_a,
        )
        wrapper_dir = (
            Path(prepared["CARGO_BUILD_BUILD_DIR"])
            / shared_build_dir.WORKTREE_WRAPPERS_DIR
            / shared_build_dir.worktree_key(self.wt_a)
        )
        marker = wrapper_dir / shared_build_dir.WORKTREE_PATH_FILE
        self.assertTrue(marker.is_file(), f"missing {marker}")
        self.assertEqual(marker.read_text(encoding="utf-8").strip(), os.path.realpath(str(self.wt_a)))

        old_ts = time.time() - 7 * 24 * 3600
        os.utime(wrapper_dir, (old_ts, old_ts))
        shared_build_dir.prepare_env(prepared, self.wt_a)
        self.assertGreater(wrapper_dir.stat().st_mtime, time.time() - 60)

    def test_cargo_base_env_disables_host_rustc_wrapper_and_sccache(self) -> None:
        with mock.patch.dict(
            os.environ,
            {
                "RUSTC_WRAPPER": "sccache",
                "CARGO_BUILD_RUSTC_WRAPPER": "sccache",
                "SCCACHE_WEBDAV_ENDPOINT": "https://cache.example.invalid",
            },
        ):
            env = _cargo_base_env(xdg_cache=self.cache)
        self.assertEqual(env.get("RUSTC_WRAPPER"), "")
        self.assertEqual(env.get("CARGO_BUILD_RUSTC_WRAPPER"), "")
        self.assertEqual(env.get("INTENT_SCCACHE_DISABLED"), "1")

    def test_relative_rustc_workspace_wrapper_writes_exec_script_to_absolute_target(self) -> None:
        if os.name == "nt":
            self.skipTest("POSIX wrapper shim test")
        bin_dir = self.root / "fake-bin"
        bin_dir.mkdir()
        real_cargo = bin_dir / "cargo"
        real_cargo.write_text(
            "#!/bin/sh\n"
            'printf "RWW=%s\\n" "$RUSTC_WORKSPACE_WRAPPER"\n'
            'exec "$RUSTC_WORKSPACE_WRAPPER" --probe-ok\n'
        )
        real_cargo.chmod(0o755)

        caller_cwd = self.root / "caller-cwd"
        rel_dir = caller_cwd / "rel-tools"
        rel_dir.mkdir(parents=True)
        rel_wrapper = rel_dir / "clippy-driver"
        rel_wrapper.write_text('#!/bin/sh\nprintf "INVOKED=%s\\n" "$*"\n')
        rel_wrapper.chmod(0o755)

        prepared = shared_build_dir.prepare_env(
            {"XDG_CACHE_HOME": str(self.cache), "PATH": f"{bin_dir}:/usr/bin:/bin"},
            self.wt_a,
        )

        # Case 1: relative path with directory component (./rel-tools/clippy-driver)
        run_rel = subprocess.run(
            ["cargo", "check"],
            cwd=caller_cwd,
            env={**prepared, "RUSTC_WORKSPACE_WRAPPER": "./rel-tools/clippy-driver"},
            capture_output=True, text=True, check=False,
        )
        self.assertEqual(run_rel.returncode, 0, run_rel.stderr)
        self.assertIn("INVOKED=--probe-ok", run_rel.stdout)
        rww_line = next(line for line in run_rel.stdout.splitlines() if line.startswith("RWW="))
        wrapper_path = Path(rww_line.split("=", 1)[1])
        self.assertEqual(wrapper_path.name, "clippy-driver")
        self.assertFalse(wrapper_path.is_symlink(), f"wrapper must not be a symlink: {wrapper_path}")
        self.assertTrue(wrapper_path.is_file() and os.access(wrapper_path, os.X_OK))
        body = wrapper_path.read_text(encoding="utf-8")
        self.assertIn(ascii(str(rel_wrapper)), body)
        self.assertEqual(Path(os.path.realpath(str(wrapper_path))), wrapper_path)

        # Case 2: bare command name found through a relative PATH entry
        run_rel_path = subprocess.run(
            ["cargo", "check"],
            cwd=caller_cwd,
            env={
                **prepared,
                "PATH": f"{prepared['PATH']}{os.pathsep}rel-tools",
                "RUSTC_WORKSPACE_WRAPPER": "clippy-driver",
            },
            capture_output=True, text=True, check=False,
        )
        self.assertEqual(run_rel_path.returncode, 0, run_rel_path.stderr)
        self.assertIn("INVOKED=--probe-ok", run_rel_path.stdout)
        rww_line2 = next(line for line in run_rel_path.stdout.splitlines() if line.startswith("RWW="))
        wrapper_path2 = Path(rww_line2.split("=", 1)[1])
        self.assertEqual(wrapper_path2.name, "clippy-driver")
        self.assertFalse(wrapper_path2.is_symlink())
        self.assertIn(ascii(str(rel_wrapper)), wrapper_path2.read_text(encoding="utf-8"))

        # Case 3: a legacy symlink already on disk is atomically replaced with a regular exec script
        wrapper_path.unlink()
        wrapper_path.symlink_to(rel_wrapper)
        self.assertTrue(wrapper_path.is_symlink())
        run_upgrade = subprocess.run(
            ["cargo", "check"],
            cwd=caller_cwd,
            env={**prepared, "RUSTC_WORKSPACE_WRAPPER": str(rel_wrapper)},
            capture_output=True, text=True, check=False,
        )
        self.assertEqual(run_upgrade.returncode, 0, run_upgrade.stderr)
        self.assertIn("INVOKED=--probe-ok", run_upgrade.stdout)
        self.assertFalse(wrapper_path.is_symlink(), "legacy symlink was not replaced")
        self.assertTrue(wrapper_path.is_file() and os.access(wrapper_path, os.X_OK))
        self.assertTrue(rel_wrapper.is_file())

        # Case 4: in_wrapper_dir legacy symlink pointing to a multicall proxy symlink
        # (like ~/.cargo/bin/clippy-driver -> rustup) preserves the proxy path & argv[0].
        proxy_dir = self.root / "proxy-bin"
        proxy_dir.mkdir()
        multicall = proxy_dir / "multicall-proxy"
        multicall.write_text('#!/bin/sh\nprintf "ARGV0=%s INVOKED=%s\\n" "$(basename "$0")" "$*"\n')
        multicall.chmod(0o755)
        proxy_clippy = proxy_dir / "clippy-driver"
        proxy_clippy.symlink_to(multicall)

        wrapper_path.unlink()
        wrapper_path.symlink_to(proxy_clippy)
        run_in_place = subprocess.run(
            ["cargo", "check"],
            cwd=caller_cwd,
            env={**prepared, "RUSTC_WORKSPACE_WRAPPER": str(wrapper_path)},
            capture_output=True, text=True, check=False,
        )
        self.assertEqual(run_in_place.returncode, 0, run_in_place.stderr)
        self.assertIn("ARGV0=clippy-driver INVOKED=--probe-ok", run_in_place.stdout)
        self.assertFalse(wrapper_path.is_symlink(), "in-place legacy symlink was not replaced")
        self.assertIn(ascii(str(proxy_clippy)), wrapper_path.read_text(encoding="utf-8"))

    def test_wrappers_preserve_hyphenated_cargo_bin_exe_env_vars(self) -> None:
        if os.name == "nt":
            self.skipTest("POSIX wrapper shim test")
        expected_env = {
            "CARGO_BIN_EXE_intentd-sitter": "/opt/bin/intentd-sitter",
            "CARGO_BIN_EXE_intent-repo-pre-receive": "/opt/bin/intent-repo-pre-receive",
        }
        py_shebang = f"#!{sys.executable} -SB\n" if (
            sys.executable
            and os.path.isabs(sys.executable)
            and not any(ch.isspace() for ch in sys.executable)
            and len(os.fsencode(f"#!{sys.executable} -SB\n")) <= 120
        ) else "#!/usr/bin/env python3\n"

        bin_dir = self.root / "env-probe-bin"
        bin_dir.mkdir()
        probe = bin_dir / "probe-compiler"
        probe.write_text(
            f"{py_shebang}"
            "import json, os, sys\n"
            "keys = ('CARGO_BIN_EXE_intentd-sitter', 'CARGO_BIN_EXE_intent-repo-pre-receive')\n"
            "print('PROBE=' + json.dumps({'args': sys.argv[1:], 'env': {k: os.environ.get(k) for k in keys}}))\n",
            encoding="utf-8",
        )
        probe.chmod(0o755)

        fake_clippy = bin_dir / "clippy-driver"
        fake_clippy.write_text(
            f"{py_shebang}"
            "import json, os, sys\n"
            "keys = ('CARGO_BIN_EXE_intentd-sitter', 'CARGO_BIN_EXE_intent-repo-pre-receive')\n"
            "print('CLIPPY=' + json.dumps({'args': sys.argv[1:], 'env': {k: os.environ.get(k) for k in keys}}))\n",
            encoding="utf-8",
        )
        fake_clippy.chmod(0o755)

        real_cargo = bin_dir / "cargo"
        real_cargo.write_text(
            f"{py_shebang}"
            "import json, os, subprocess, sys\n"
            "keys = ('CARGO_BIN_EXE_intentd-sitter', 'CARGO_BIN_EXE_intent-repo-pre-receive')\n"
            "print('CARGO=' + json.dumps({k: os.environ.get(k) for k in keys}), flush=True)\n"
            "rww = os.environ['RUSTC_WORKSPACE_WRAPPER']\n"
            "print('RWW=' + rww, flush=True)\n"
            "if os.path.basename(rww) == 'rustc-workspace-wrapper':\n"
            f"    cmd = [rww, {str(probe)!a}, '--crate-name', 'sitter_test']\n"
            "else:\n"
            "    cmd = [rww, '--crate-name', 'sitter_clippy']\n"
            "raise SystemExit(subprocess.run(cmd, check=False).returncode)\n",
            encoding="utf-8",
        )
        real_cargo.chmod(0o755)

        py_dir = os.path.dirname(sys.executable)
        prepared = shared_build_dir.prepare_env(
            {"XDG_CACHE_HOME": str(self.cache), "PATH": f"{bin_dir}:{py_dir}:/usr/bin:/bin"},
            self.wt_a,
        )

        # 1. Passthrough wrapper (rustc-workspace-wrapper) and bin/cargo shim
        run_passthrough = subprocess.run(
            ["cargo", "check"],
            cwd=self.wt_a,
            env={**prepared, **expected_env},
            capture_output=True, text=True, check=False,
        )
        self.assertEqual(run_passthrough.returncode, 0, run_passthrough.stderr)
        cargo_seen = json.loads(
            next(line for line in run_passthrough.stdout.splitlines() if line.startswith("CARGO=")).split("=", 1)[1]
        )
        probe_seen = json.loads(
            next(line for line in run_passthrough.stdout.splitlines() if line.startswith("PROBE=")).split("=", 1)[1]
        )
        rww_passthrough = Path(
            next(line for line in run_passthrough.stdout.splitlines() if line.startswith("RWW=")).split("=", 1)[1]
        )
        self.assertEqual(cargo_seen, expected_env)
        self.assertEqual(probe_seen["env"], expected_env)
        self.assertEqual(probe_seen["args"], ["--crate-name", "sitter_test"])
        self.assertFalse(rww_passthrough.is_symlink())
        self.assertFalse(rww_passthrough.read_text(encoding="utf-8").startswith("#!/bin/sh"))

        # Passthrough wrapper with no arguments exits 0 cleanly.
        empty_run = subprocess.run(
            [str(rww_passthrough)],
            env=prepared, capture_output=True, text=True, check=False,
        )
        self.assertEqual(empty_run.returncode, 0, empty_run.stderr)

        # 2. Wrapped clippy-driver (wrap-<hash>/clippy-driver)
        run_clippy = subprocess.run(
            ["cargo", "check"],
            cwd=self.wt_a,
            env={**prepared, **expected_env, "RUSTC_WORKSPACE_WRAPPER": str(fake_clippy)},
            capture_output=True, text=True, check=False,
        )
        self.assertEqual(run_clippy.returncode, 0, run_clippy.stderr)
        clippy_seen = json.loads(
            next(line for line in run_clippy.stdout.splitlines() if line.startswith("CLIPPY=")).split("=", 1)[1]
        )
        rww_clippy = Path(
            next(line for line in run_clippy.stdout.splitlines() if line.startswith("RWW=")).split("=", 1)[1]
        )
        self.assertEqual(clippy_seen["env"], expected_env)
        self.assertEqual(clippy_seen["args"], ["--crate-name", "sitter_clippy"])
        self.assertEqual(rww_clippy.name, "clippy-driver")
        self.assertFalse(rww_clippy.is_symlink())
        self.assertFalse(rww_clippy.read_text(encoding="utf-8").startswith("#!/bin/sh"))

        # 3. Shebang falls back to /usr/bin/env python3 when sys.executable has spaces or is too long,
        # and bin/cargo shim falls back to runtime sys.executable when empty or relative.
        for bad_exe in ("/path with spaces/python3", "/" + ("a" * 120) + "/python3", "relative/python3", ""):
            with mock.patch.object(sys, "executable", bad_exe):
                self.assertEqual(shared_build_dir._python_shebang(), "#!/usr/bin/env python3\n")
        for non_abs_exe in ("", "relative/python3"):
            with mock.patch.object(sys, "executable", non_abs_exe):
                env_fallback = shared_build_dir.prepare_env(
                    {"XDG_CACHE_HOME": str(self.cache), "PATH": f"{bin_dir}:{py_dir}:/usr/bin:/bin"},
                    self.wt_b,
                )
                shim_path = Path(env_fallback["PATH"].split(os.pathsep)[0]) / "cargo"
                shim_text = shim_path.read_text(encoding="utf-8")
                self.assertTrue(shim_text.startswith("#!/usr/bin/env python3\n"))
                self.assertIn("exe = sys.executable or 'python3'", shim_text)
                self.assertNotIn(f"exe = {non_abs_exe!a}", shim_text)

    def test_windows_prepare_env_is_idempotent_and_preserves_parallel_subdir(self) -> None:
        (self.wt_a / "vendor" / "pprof").mkdir(parents=True)
        (self.wt_a / "vendor" / "pprof" / "lib.rs").write_text("pub fn p() {}\n")

        with mock.patch.object(shared_build_dir, "_is_windows", return_value=True):
            first = shared_build_dir.prepare_env(
                {"XDG_CACHE_HOME": str(self.cache), "PATH": "/usr/bin"},
                self.wt_a,
            )
            second = shared_build_dir.prepare_env(first, self.wt_a)
            self.assertEqual(first, second)
            build_dir = first["CARGO_BUILD_BUILD_DIR"].replace("\\", "/")
            self.assertEqual(build_dir.count("/v-"), 1, build_dir)
            self.assertEqual(build_dir.count("{workspace-path-hash}"), 1, build_dir)
            self.assertTrue(build_dir.endswith("/{workspace-path-hash}"), build_dir)

            parallel_base = Path(first["INTENT_SHARED_BUILD_BASE"]) / "parallel-t8"
            parallel_env = {**first, "CARGO_BUILD_BUILD_DIR": str(parallel_base)}
            prepared_parallel = shared_build_dir.prepare_env(parallel_env, self.wt_a)
            p_dir = prepared_parallel["CARGO_BUILD_BUILD_DIR"].replace("\\", "/")
            self.assertTrue(p_dir.startswith(parallel_base.as_posix() + "/v-"), p_dir)
            self.assertTrue(p_dir.endswith("/{workspace-path-hash}"), p_dir)

    def test_nested_worktree_env_scrubs_parent_worktree_shim_and_wrapper(self) -> None:
        if os.name == "nt":
            self.skipTest("POSIX wrapper shim test")
        bin_dir = self.root / "real-bin"
        bin_dir.mkdir()
        real_cargo = bin_dir / "cargo"
        real_cargo.write_text(
            "#!/bin/sh\n"
            'printf "REAL_CARGO RWW=%s ARGS=%s\\n" "$RUSTC_WORKSPACE_WRAPPER" "$*"\n'
        )
        real_cargo.chmod(0o755)

        env_a = shared_build_dir.prepare_env(
            {"XDG_CACHE_HOME": str(self.cache), "PATH": f"{bin_dir}:/usr/bin:/bin"},
            self.wt_a,
        )
        # Simulate inheriting wt_a's PATH and RUSTC_WORKSPACE_WRAPPER (e.g. from a child process).
        key_a = shared_build_dir.worktree_key(self.wt_a)
        key_b = shared_build_dir.worktree_key(self.wt_b)
        leaked_from_a = {
            **env_a,
            "RUSTC_WORKSPACE_WRAPPER": str(
                Path(env_a["CARGO_BUILD_BUILD_DIR"]) / ".worktree-wrappers" / key_a / "rustc-workspace-wrapper"
            ),
        }
        env_b = shared_build_dir.prepare_env(leaked_from_a, self.wt_b)
        self.assertNotIn(key_a, env_b["PATH"])
        self.assertIn(key_b, env_b["PATH"])
        self.assertNotIn("RUSTC_WORKSPACE_WRAPPER", env_b)

        run = subprocess.run(
            ["cargo", "clippy", "--no-deps"],
            cwd=self.wt_b, env=env_b, capture_output=True, text=True, check=False,
        )
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertIn(f"/{key_b}/rustc-workspace-wrapper", run.stdout)
        self.assertNotIn(key_a, run.stdout)

    def test_vendor_key_detects_untracked_files_even_when_git_hides_untracked(self) -> None:
        wt = self.root / "vendor-untracked"
        (wt / "vendor" / "pprof").mkdir(parents=True)
        (wt / "vendor" / "pprof" / "lib.rs").write_text("pub fn p() {}\n")
        git_env = fixture_env(**GIT_ENV)
        _init_git(wt, git_env)
        subprocess.run(
            ["git", "-C", str(wt), "config", "status.showUntrackedFiles", "no"],
            env=git_env, check=True, capture_output=True,
        )
        clean_key = shared_build_dir.compute_vendor_key(wt)
        self.assertIsNotNone(clean_key)
        self.assertFalse(clean_key.startswith("dirty-"))

        (wt / "vendor" / "pprof" / "extra.rs").write_text("pub fn extra() {}\n")
        dirty_key = shared_build_dir.compute_vendor_key(wt)
        self.assertIsNotNone(dirty_key)
        self.assertTrue(dirty_key.startswith("dirty-"), dirty_key)
        self.assertNotEqual(clean_key, dirty_key)

    def test_split_bin_cargo_clippy_fallback_uses_path_only_for_real_binary(self) -> None:
        if os.name == "nt":
            self.skipTest("POSIX wrapper shim test")
        cargo_dir = self.root / "split-cargo-bin"
        clippy_dir = self.root / "split-clippy-bin"
        cargo_dir.mkdir()
        clippy_dir.mkdir()
        # Non-shebang binary (copy of /bin/true or python executable) simulates compiled cargo.
        fake_binary_cargo = cargo_dir / "cargo"
        shutil.copy2(sys.executable, fake_binary_cargo)
        clippy_stub = clippy_dir / "cargo-clippy"
        clippy_stub.write_text('#!/bin/sh\nprintf "SPLIT_CLIPPY CARGO=%s ARGS=%s\\n" "$CARGO" "$*"\n')
        clippy_stub.chmod(0o755)

        prepared = shared_build_dir.prepare_env(
            {"XDG_CACHE_HOME": str(self.cache), "PATH": f"{cargo_dir}:{clippy_dir}:/usr/bin:/bin"},
            self.wt_a,
        )
        run = subprocess.run(
            ["cargo", "clippy", "--no-deps"],
            cwd=self.wt_a, env=prepared, capture_output=True, text=True, check=False,
        )
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertIn("SPLIT_CLIPPY ", run.stdout)
        self.assertIn(shared_build_dir.worktree_key(self.wt_a), run.stdout)

    def _make_db(self, goal: str, env: dict[str, str]) -> subprocess.CompletedProcess[str]:
        # make -n still runs recipe lines that call $(MAKE), such as check-changed's
        # check_changed.py: DRY_RUN=1 keeps them to a plan, and the tripwire cargo
        # fails fast instead of starting a real build. rustup "is absent" and
        # CARGO_BIN_DIR is the stub dir, so the recipe PATH that the Makefile
        # exports cannot route recipes around the tripwire.
        stub_bin = self.root / "no-cargo-bin"
        cargo_log = self.root / "no-cargo.log"
        if not stub_bin.is_dir():
            stub_bin.mkdir()
            stubs = {
                "cargo": 'echo "cargo $*" >> "$NO_CARGO_LOG"\nexit 97',
                "rustup": "exit 1",
            }
            for tool, body in stubs.items():
                stub = stub_bin / tool
                stub.write_text(f"#!/bin/sh\n{body}\n")
                stub.chmod(0o755)
        cargo_log.unlink(missing_ok=True)
        env = {**env, "PATH": f"{stub_bin}{os.pathsep}{env.get('PATH', '')}", "NO_CARGO_LOG": str(cargo_log)}
        run = subprocess.run(
            ["make", "-C", str(ROOT), "-pn", goal, "DRY_RUN=1", f"CARGO_BIN_DIR={stub_bin}"],
            env=env, capture_output=True, text=True, check=False, timeout=120,
        )
        calls = cargo_log.read_text() if cargo_log.exists() else ""
        self.assertEqual(calls, "", f"make -pn {goal} started cargo:\n{calls}")
        return run

    def test_makefile_db_activates_only_shared_goals_and_ignores_junk_marker(self) -> None:
        for goal, expect_active in (
            ("build", True),
            ("check", True),
            ("check-changed", True),
            ("clippy", True),
            ("lint-sources", True),
            ("dev-daemon", True),
            ("test", False),
            ("gate", False),
            ("test-changed", False),
        ):
            with self.subTest(goal=goal):
                env = fixture_env(
                    XDG_CACHE_HOME=str(self.cache),
                    INTENT_SHARED_BUILD_DIR="/nonexistent/make-fixture-junk",
                )
                run = self._make_db(goal, env)
                active_line = "SHARED_BUILD_DIR_ACTIVE := 1"
                if expect_active:
                    self.assertIn(active_line, run.stdout)
                else:
                    self.assertNotIn(active_line, run.stdout)

        # Recursive make (CARGO_BUILD_BUILD_DIR already set + INTENT_SHARED_BUILD_DIR=1) stays active.
        env = fixture_env(
            XDG_CACHE_HOME=str(self.cache),
            CARGO_BUILD_BUILD_DIR=str(self.cache / "intent" / "cargo-build-dir"),
            INTENT_SHARED_BUILD_DIR="1",
        )
        run = self._make_db("check", env)
        self.assertIn("SHARED_BUILD_DIR_ACTIVE := 1", run.stdout)

        # Explicit caller CARGO_BUILD_BUILD_DIR without INTENT_SHARED_BUILD_DIR=1 opts out.
        env_explicit = fixture_env(
            XDG_CACHE_HOME=str(self.cache),
            CARGO_BUILD_BUILD_DIR=str(self.root / "caller-build"),
            INTENT_SHARED_BUILD_DIR="/nonexistent/make-fixture-junk",
        )
        run_explicit = self._make_db("check", env_explicit)
        self.assertNotIn("SHARED_BUILD_DIR_ACTIVE := 1", run_explicit.stdout)


@unittest.skipUnless(_has_real_cargo(), "cargo is required for real shared build-dir tests")
class SharedBuildDirRealCargoTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory(prefix="shared-cargo-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(os.path.realpath(self.temp.name))
        self.cache = self.root / "cache"
        self.ext_dep = self.root / "ext_dep"
        (self.ext_dep / "src").mkdir(parents=True)
        (self.ext_dep / "Cargo.toml").write_text(
            '[package]\nname = "ext_dep"\nversion = "0.1.0"\nedition = "2021"\n'
        )
        (self.ext_dep / "src" / "lib.rs").write_text("pub fn base_value() -> i32 { 40 }\n")

    def test_two_worktrees_divergent_intent_core_each_compile_own_source_and_share_ext_dep(self) -> None:
        wt_a = self.root / "wt_a"
        wt_b = self.root / "wt_b"
        _write_rust_workspace(
            wt_a,
            self.ext_dep,
            core_lib_rs=(
                "pub fn setting_value(key: &str) -> String {\n"
                '    format!("wt-a:{key}:{}", ext_dep::base_value())\n'
                "}\n"
            ),
            services_main_rs=(
                'fn main() {\n    println!("{}", intent_core::setting_value("k"));\n}\n'
            ),
        )
        _write_rust_workspace(
            wt_b,
            self.ext_dep,
            core_lib_rs=(
                "pub fn setting_value(key: &str, scope: &str) -> String {\n"
                '    format!("wt-b:{key}:{scope}:{}", ext_dep::base_value())\n'
                "}\n"
            ),
            services_main_rs=(
                'fn main() {\n    println!("{}", intent_core::setting_value("k", "s"));\n}\n'
            ),
        )

        # Make wt_b's intent-core strictly newer than wt_a's (the exact condition
        # where an unkeyed shared build-dir marks wt_a's intent-core Fresh and
        # feeds wt_b's compiled artifact into wt_a's compile).
        time.sleep(0.05)
        (wt_b / "crates" / "intent-core" / "src" / "lib.rs").touch()

        shared = self.root / "shared-build"
        base_env = _cargo_base_env(xdg_cache=self.cache)

        fresh_by_wt: dict[str, dict[str, list[bool]]] = {}
        for wt in (wt_b, wt_a):
            run = subprocess.run(
                [
                    sys.executable, "-S", "-B", str(ROOT / "scripts" / "shared_build_dir.py"),
                    "--intentd-dir", str(wt),
                    "--build-dir", str(shared),
                    "--force",
                    "--",
                    "cargo", "build", "-p", "intent-services", "--message-format=json",
                ],
                cwd=wt, env=base_env, capture_output=True, text=True, timeout=120,
            )
            self.assertEqual(run.returncode, 0, f"{wt.name} build failed:\n{run.stderr}")
            fresh_by_wt[wt.name] = _parse_cargo_artifact_freshness(run.stdout)

        out_a = subprocess.check_output([str(wt_a / "target" / "debug" / "intent-services")], text=True).strip()
        out_b = subprocess.check_output([str(wt_b / "target" / "debug" / "intent-services")], text=True).strip()
        self.assertEqual(out_a, "wt-a:k:40")
        self.assertEqual(out_b, "wt-b:k:s:40")

        # Using Cargo's public JSON artifact stream (independent of build-dir internal layout):
        # wt_b compiles ext_dep and intent-core; wt_a reuses ext_dep (fresh=True) on POSIX
        # and compiles its own intent-core (fresh=False) instead of reusing wt_b's.
        self.assertEqual(fresh_by_wt["wt_b"].get("ext_dep"), [False], fresh_by_wt["wt_b"])
        self.assertEqual(fresh_by_wt["wt_b"].get("intent_core"), [False], fresh_by_wt["wt_b"])
        self.assertEqual(fresh_by_wt["wt_a"].get("intent_core"), [False], fresh_by_wt["wt_a"])
        if os.name != "nt":
            self.assertEqual(fresh_by_wt["wt_a"].get("ext_dep"), [True], fresh_by_wt["wt_a"])

        # Now edit ONLY intent-services in wt_a (leaving wt_a's intent-core OLDER
        # than wt_b's build timestamp) and re-check wt_a.
        time.sleep(0.05)
        (wt_a / "crates" / "intent-services" / "src" / "main.rs").write_text(
            'fn main() {\n    println!("edited:{}", intent_core::setting_value("k"));\n}\n'
        )
        recheck_a = subprocess.run(
            [
                sys.executable, "-S", "-B", str(ROOT / "scripts" / "shared_build_dir.py"),
                "--intentd-dir", str(wt_a),
                "--build-dir", str(shared),
                "--force",
                "--",
                "cargo", "check", "-p", "intent-services",
            ],
            cwd=wt_a, env=base_env, capture_output=True, text=True, timeout=120,
        )
        self.assertEqual(recheck_a.returncode, 0, f"wt_a recheck failed:\n{recheck_a.stderr}")

    @unittest.skipUnless(_has_real_clippy(), "cargo-clippy is required for clippy isolation test")
    def test_two_worktrees_make_check_changed_clippy_isolation(self) -> None:
        base_env = _cargo_base_env(xdg_cache=self.cache)
        if subprocess.run(
            ["bash", str(ROOT / "scripts" / "bootstrap-dev-host.sh"), "--check-cargo-shear"],
            env=base_env, capture_output=True, text=True, check=False,
        ).returncode != 0:
            # CI python-tests runners (or hosts with an older cargo-shear) may fail
            # the cargo-shear preflight; override CARGO_HOME so Makefile's CARGO_BIN_DIR
            # and bootstrap-dev-host.sh's PATH prepend resolve the stub ahead of any
            # host binary while keeping the original cargo bin dir on PATH.
            orig_cargo_home = base_env.get("CARGO_HOME") or (
                str(Path(base_env["HOME"]) / ".cargo") if "HOME" in base_env else ""
            )
            shear_cargo_home = self.root / "shear-stub-cargo-home"
            shear_bin = shear_cargo_home / "bin"
            shear_bin.mkdir(parents=True, exist_ok=True)
            shear_stub = shear_bin / "cargo-shear"
            shear_stub.write_text(
                '#!/bin/sh\nfor arg in "$@"; do\n'
                '  if [ "$arg" = "--version" ]; then echo "Version: 1.14.0"; exit 0; fi\n'
                'done\nexit 0\n'
            )
            shear_stub.chmod(0o755)
            path_parts = [str(shear_bin)]
            if orig_cargo_home:
                path_parts.append(str(Path(orig_cargo_home) / "bin"))
            if base_env.get("PATH"):
                path_parts.append(base_env["PATH"])
            base_env["CARGO_HOME"] = str(shear_cargo_home)
            base_env["PATH"] = os.pathsep.join(path_parts)
        mono_a = self.root / "mono_a"
        mono_b = self.root / "mono_b"

        for mono in (mono_a, mono_b):
            intentd = mono / "packages" / "intentd"
            (mono / "scripts").mkdir(parents=True)
            (intentd / "scripts").mkdir(parents=True)
            shutil.copy(ROOT / "Makefile", mono / "Makefile")
            for name in ("bootstrap-dev-host.sh", "check_changed.py", "gate_storage.py",
                         "intentd_tree_preflight.py", "resumable_nextest.py", "shared_build_dir.py"):
                shutil.copy(ROOT / "scripts" / name, mono / "scripts" / name)
            shutil.copytree(
                ROOT / "scripts" / "_vendor",
                mono / "scripts" / "_vendor",
                ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
            )
            edges = intentd / "scripts" / "changed-tests.sh"
            edges.write_text("#!/usr/bin/env bash\nprintf 'intent-services\\tintent-core\\n'\n")
            edges.chmod(0o755)
            _write_rust_workspace(
                intentd,
                self.ext_dep,
                core_lib_rs=(
                    "pub fn resolve_setting(key: &str) -> i32 {\n"
                    "    let _ = key;\n"
                    "    ext_dep::base_value()\n"
                    "}\n"
                ),
                services_main_rs=(
                    'fn main() {\n    let _ = intent_core::resolve_setting("a");\n}\n'
                ),
            )
            subprocess.run(
                ["cargo", "generate-lockfile", "--offline"],
                cwd=intentd, env=base_env, capture_output=True, text=True, check=True,
            )
            _init_git(intentd, base_env)

        # Worktree B changes intent-core's signature (1 arg -> 2 args) and updates intent-services.
        time.sleep(0.05)
        (mono_b / "packages" / "intentd" / "crates" / "intent-core" / "src" / "lib.rs").write_text(
            "pub fn resolve_setting(key: &str, scope: &str) -> i32 {\n"
            "    let _ = (key, scope);\n"
            "    ext_dep::base_value() + 1\n"
            "}\n"
        )
        (mono_b / "packages" / "intentd" / "crates" / "intent-services" / "src" / "main.rs").write_text(
            'fn main() {\n    let _ = intent_core::resolve_setting("a", "b");\n}\n'
        )

        # Worktree A edits ONLY intent-services (leaving intent-core at base with OLDER mtime).
        (mono_a / "packages" / "intentd" / "crates" / "intent-services" / "src" / "main.rs").write_text(
            'fn main() {\n    let _ = intent_core::resolve_setting("only-in-a");\n}\n'
        )

        # Run real `make check-changed` in B, then A, sharing XDG_CACHE_HOME.
        clippy_stderr: dict[str, str] = {}
        for label, mono in (("wt_b", mono_b), ("wt_a", mono_a)):
            run = subprocess.run(
                ["make", "--no-print-directory", "-C", str(mono), "check-changed", "COMPACT=0"],
                env=base_env, capture_output=True, text=True, timeout=120,
            )
            self.assertEqual(run.returncode, 0, f"{label} make check-changed failed:\n{run.stdout}\n{run.stderr}")
            clippy_stderr[label] = run.stderr

        # Independent of Cargo's internal build-dir layout:
        # wt_b checks ext_dep and intent-core; wt_a compiles its own intent-core
        # without re-checking shared ext_dep.
        self.assertIn("Checking ext_dep ", clippy_stderr["wt_b"])
        self.assertIn("Checking intent-core ", clippy_stderr["wt_b"])
        self.assertIn("Checking intent-core ", clippy_stderr["wt_a"])
        if os.name != "nt":
            self.assertNotIn("Checking ext_dep ", clippy_stderr["wt_a"])

        # Verify clippy actually enforces -D warnings through the per-worktree symlink.
        (mono_a / "packages" / "intentd" / "crates" / "intent-services" / "src" / "main.rs").write_text(
            'fn val() -> i32 {\n    return intent_core::resolve_setting("lint");\n}\n'
            'fn main() {\n    let _ = val();\n}\n'
        )
        lint_fail = subprocess.run(
            ["make", "--no-print-directory", "-C", str(mono_a), "check-changed", "COMPACT=0"],
            env=base_env, capture_output=True, text=True, timeout=120,
        )
        self.assertNotEqual(lint_fail.returncode, 0, "clippy -D warnings did not catch needless_return")
        self.assertIn("needless_return", lint_fail.stderr + lint_fail.stdout)

    def test_vendor_path_crates_share_when_identical_and_isolate_when_divergent(self) -> None:
        wt_a = self.root / "vend_a"
        wt_b = self.root / "vend_b"
        base_vendor = 'pub fn tag() -> &\'static str {\n    "v1"\n}\n'
        _write_rust_workspace(
            wt_a,
            self.ext_dep,
            core_lib_rs='pub fn label() -> &\'static str {\n    vend_dep::tag()\n}\n',
            services_main_rs='fn main() {\n    println!("{}", intent_core::label());\n}\n',
            vendor_lib_rs=base_vendor,
        )
        _write_rust_workspace(
            wt_b,
            self.ext_dep,
            core_lib_rs='pub fn label() -> &\'static str {\n    vend_dep::tag()\n}\n',
            services_main_rs='fn main() {\n    println!("{}", intent_core::label());\n}\n',
            vendor_lib_rs=base_vendor,
        )
        base_env = _cargo_base_env(xdg_cache=self.cache)
        _init_git(wt_a, base_env)
        _init_git(wt_b, base_env)

        # Identical vendor/ trees share the exact same v-<hash> build dir.
        env_a = shared_build_dir.prepare_env(base_env, wt_a)
        env_b = shared_build_dir.prepare_env(base_env, wt_b)
        self.assertEqual(env_a["CARGO_BUILD_BUILD_DIR"], env_b["CARGO_BUILD_BUILD_DIR"])

        # Divergent vendor/ crate signature in wt_b isolates into a distinct v-<hash> build dir.
        time.sleep(0.05)
        (wt_b / "vendor" / "vend-dep" / "src" / "lib.rs").write_text(
            'pub fn tag(_extra: i32) -> &\'static str {\n    "v2"\n}\n'
        )
        (wt_b / "crates" / "intent-core" / "src" / "lib.rs").write_text(
            'pub fn label() -> &\'static str {\n    vend_dep::tag(1)\n}\n'
        )
        env_b_dirty = shared_build_dir.prepare_env(base_env, wt_b)
        self.assertNotEqual(env_a["CARGO_BUILD_BUILD_DIR"], env_b_dirty["CARGO_BUILD_BUILD_DIR"])

        for wt in (wt_b, wt_a):
            run = subprocess.run(
                [
                    sys.executable, "-S", "-B", str(ROOT / "scripts" / "shared_build_dir.py"),
                    "--intentd-dir", str(wt),
                    "--",
                    "cargo", "build", "-p", "intent-services",
                ],
                cwd=wt, env=base_env, capture_output=True, text=True, timeout=120,
            )
            self.assertEqual(run.returncode, 0, f"{wt.name} vendor build failed:\n{run.stderr}")

        out_a = subprocess.check_output([str(wt_a / "target" / "debug" / "intent-services")], text=True).strip()
        out_b = subprocess.check_output([str(wt_b / "target" / "debug" / "intent-services")], text=True).strip()
        self.assertEqual(out_a, "v1")
        self.assertEqual(out_b, "v2")

    @unittest.skipUnless(_has_real_clippy(), "cargo-clippy is required for hyphenated binary clippy test")
    def test_clippy_and_check_all_targets_preserve_hyphenated_cargo_bin_exe(self) -> None:
        wt = self.root / "wt_hyphen_bin"
        crate_dir = wt / "crates" / "intentd-sitter"
        (crate_dir / "src").mkdir(parents=True)
        (crate_dir / "tests").mkdir(parents=True)
        (wt / "Cargo.toml").write_text('[workspace]\nresolver = "2"\nmembers = ["crates/*"]\n', encoding="utf-8")
        (crate_dir / "Cargo.toml").write_text(
            '[package]\nname = "intentd-sitter"\nversion = "0.1.0"\nedition = "2021"\n\n'
            '[[bin]]\nname = "intentd-sitter"\npath = "src/main.rs"\n\n'
            '[[bin]]\nname = "intent-repo-pre-receive"\npath = "src/pre_receive.rs"\n',
            encoding="utf-8",
        )
        (crate_dir / "src" / "main.rs").write_text("fn main() {}\n", encoding="utf-8")
        (crate_dir / "src" / "pre_receive.rs").write_text("fn main() {}\n", encoding="utf-8")
        (crate_dir / "tests" / "bin_env.rs").write_text(
            "#[test]\n"
            "fn hyphenated_bin_env_vars_are_defined() {\n"
            '    assert!(!env!("CARGO_BIN_EXE_intentd-sitter").is_empty());\n'
            '    assert!(!env!("CARGO_BIN_EXE_intent-repo-pre-receive").is_empty());\n'
            "}\n",
            encoding="utf-8",
        )

        shared = self.root / "shared-hyphen"
        base_env = _cargo_base_env(xdg_cache=self.cache)
        for label, cargo_cmd in (
            ("test-no-run", ["cargo", "test", "--no-run", "--all-targets"]),
            ("clippy", ["cargo", "clippy", "--all-targets", "--", "-D", "warnings"]),
        ):
            with self.subTest(label=label):
                run = subprocess.run(
                    [
                        sys.executable, "-S", "-B", str(ROOT / "scripts" / "shared_build_dir.py"),
                        "--intentd-dir", str(wt),
                        "--build-dir", str(shared),
                        "--force",
                        "--",
                        *cargo_cmd,
                    ],
                    cwd=wt, env=base_env, capture_output=True, text=True, timeout=120,
                )
                self.assertEqual(run.returncode, 0, f"{label} failed:\n{run.stdout}\n{run.stderr}")

    @unittest.skipUnless(
        os.name != "nt" and shutil.which("sccache") and _has_real_clippy(),
        "POSIX real sccache and cargo-clippy are required for sccache wrapper isolation tests",
    )
    def test_temp_cargo_base_env_does_not_pollute_shared_sccache(self) -> None:
        real_sccache = shutil.which("sccache")
        assert real_sccache is not None
        port = _free_port()
        tmp_parent = "/tmp" if (os.path.isdir("/tmp") and os.access("/tmp", os.W_OK | os.X_OK)) else None
        short_temp = tempfile.TemporaryDirectory(prefix="sc-iso-", dir=tmp_parent)
        short_root = Path(os.path.realpath(short_temp.name))
        sccache_dir = short_root / "c"
        sccache_tmp = short_root / "t"
        sccache_tmp.mkdir()
        fake_cargo_home = short_root / "cargo-home"
        fake_cargo_home.mkdir()
        (fake_cargo_home / "config.toml").write_text(
            f'[build]\nrustc-wrapper = "{real_sccache}"\nincremental = false\n',
            encoding="utf-8",
        )

        daemon_env = {
            k: v for k, v in os.environ.items()
            if not k.startswith(("SCCACHE_", "INTENT_SCCACHE_"))
        }
        daemon_env.update(
            SCCACHE_SERVER_PORT=str(port),
            SCCACHE_IDLE_TIMEOUT="30",
            SCCACHE_DIR=str(sccache_dir),
            TMPDIR=str(sccache_tmp),
            TEMP=str(sccache_tmp),
            TMP=str(sccache_tmp),
        )

        wt = self.root / "wt_isolated"
        _write_rust_workspace(
            wt,
            self.ext_dep,
            core_lib_rs="pub fn val() -> i32 { ext_dep::base_value() }\n",
            services_main_rs="fn main() { let _ = intent_core::val(); }\n",
        )
        shared = self.root / "shared-isolated"

        try:
            start = subprocess.run(
                [real_sccache, "--start-server"],
                env=daemon_env, capture_output=True, text=True, check=False,
            )
            self.assertEqual(start.returncode, 0, start.stdout + start.stderr)

            test_env = _cargo_base_env(xdg_cache=self.cache)
            test_env["CARGO_HOME"] = str(fake_cargo_home)
            test_env["SCCACHE_SERVER_PORT"] = str(port)
            test_env["SCCACHE_DIR"] = str(sccache_dir)

            run = subprocess.run(
                [
                    sys.executable, "-S", "-B", str(ROOT / "scripts" / "shared_build_dir.py"),
                    "--intentd-dir", str(wt),
                    "--build-dir", str(shared),
                    "--force",
                    "--",
                    "cargo", "clippy", "--no-deps", "-p", "intent-services", "--", "-D", "warnings",
                ],
                cwd=wt, env=test_env, capture_output=True, text=True, timeout=120,
            )
            self.assertEqual(run.returncode, 0, run.stdout + run.stderr)

            stats = subprocess.run(
                [real_sccache, "--show-stats"],
                env=daemon_env, capture_output=True, text=True, check=True,
            )
            self.assertRegex(stats.stdout, r"Compile requests\s+0\b", stats.stdout)
        finally:
            subprocess.run(
                [real_sccache, "--stop-server"],
                env=daemon_env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                timeout=10, check=False,
            )
            short_temp.cleanup()

    @unittest.skipUnless(
        os.name != "nt" and shutil.which("sccache") and _has_real_clippy(),
        "POSIX real sccache and cargo-clippy are required for cross-worktree sccache clippy test",
    )
    def test_deleting_worktree_clippy_wrapper_does_not_break_other_worktree_under_sccache(self) -> None:
        real_sccache = shutil.which("sccache")
        toolchain_clippy = _resolve_toolchain_clippy_driver()
        if not real_sccache or not toolchain_clippy:
            self.skipTest("real sccache and resolved toolchain clippy-driver required")
        port = _free_port()
        tmp_parent = "/tmp" if (os.path.isdir("/tmp") and os.access("/tmp", os.W_OK | os.X_OK)) else None
        short_temp = tempfile.TemporaryDirectory(prefix="sc-wt-", dir=tmp_parent)
        short_root = Path(os.path.realpath(short_temp.name))
        sccache_dir = short_root / "c"
        sccache_tmp = short_root / "t"
        sccache_tmp.mkdir()
        out_dir = short_root / "out"
        out_dir.mkdir()
        probe_src = short_root / "probe.rs"
        probe_src.write_text("pub fn answer() -> i32 { 42 }\n", encoding="utf-8")

        wt_a = self.root / "wt_sccache_a"
        wt_b = self.root / "wt_sccache_b"
        for wt, val in ((wt_a, "1"), (wt_b, "2")):
            _write_rust_workspace(
                wt,
                self.ext_dep,
                core_lib_rs=f"pub fn val() -> i32 {{ ext_dep::base_value() + {val} }}\n",
                services_main_rs="fn main() { let _ = intent_core::val(); }\n",
            )
        shared = self.root / "shared-sccache"

        sccache_env = _cargo_base_env(xdg_cache=self.cache)
        sccache_env.pop("INTENT_SCCACHE_DISABLED", None)
        sccache_env.pop("CARGO_BUILD_RUSTC_WRAPPER", None)
        sccache_env.update(
            RUSTC_WRAPPER=real_sccache,
            CARGO_INCREMENTAL="0",
            SCCACHE_SERVER_PORT=str(port),
            SCCACHE_IDLE_TIMEOUT="30",
            SCCACHE_DIR=str(sccache_dir),
            TMPDIR=str(sccache_tmp),
            TEMP=str(sccache_tmp),
            TMP=str(sccache_tmp),
        )

        try:
            start = subprocess.run(
                [real_sccache, "--start-server"],
                env=sccache_env, capture_output=True, text=True, check=False,
            )
            self.assertEqual(start.returncode, 0, start.stdout + start.stderr)

            # 1. Run cargo clippy in wt_a under active sccache.
            run_a = subprocess.run(
                [
                    sys.executable, "-S", "-B", str(ROOT / "scripts" / "shared_build_dir.py"),
                    "--intentd-dir", str(wt_a),
                    "--build-dir", str(shared),
                    "--force",
                    "--",
                    "cargo", "clippy", "--no-deps", "-p", "intent-services", "--", "-D", "warnings",
                ],
                cwd=wt_a, env=sccache_env, capture_output=True, text=True, timeout=120,
            )
            self.assertEqual(run_a.returncode, 0, run_a.stdout + run_a.stderr)

            wt_a_wrappers_root = shared / shared_build_dir.WORKTREE_WRAPPERS_DIR / shared_build_dir.worktree_key(wt_a)
            a_clippy_wrappers = list(wt_a_wrappers_root.glob("wrap-*/clippy-driver"))
            self.assertEqual(len(a_clippy_wrappers), 1, a_clippy_wrappers)
            self.assertFalse(a_clippy_wrappers[0].is_symlink(), "clippy-driver wrapper must not be a symlink")

            # Also invoke sccache directly with wt_a's wrapper so sccache caches it as a Rust compiler.
            direct_a = subprocess.run(
                [
                    real_sccache, str(a_clippy_wrappers[0]),
                    "--crate-name", "direct_a", "--crate-type=lib", "--emit=dep-info,metadata",
                    str(probe_src), "--out-dir", str(out_dir),
                ],
                env=sccache_env, capture_output=True, text=True, timeout=30, check=False,
            )
            self.assertEqual(direct_a.returncode, 0, direct_a.stdout + direct_a.stderr)

            # 2. Delete wt_a's wrapper directory (simulating workspace archive or test teardown).
            shutil.rmtree(wt_a_wrappers_root)

            # 3. wt_b clippy, direct wt_b wrapper, and direct toolchain clippy-driver must all succeed.
            run_b = subprocess.run(
                [
                    sys.executable, "-S", "-B", str(ROOT / "scripts" / "shared_build_dir.py"),
                    "--intentd-dir", str(wt_b),
                    "--build-dir", str(shared),
                    "--force",
                    "--",
                    "cargo", "clippy", "--no-deps", "-p", "intent-services", "--", "-D", "warnings",
                ],
                cwd=wt_b, env=sccache_env, capture_output=True, text=True, timeout=120,
            )
            self.assertEqual(run_b.returncode, 0, run_b.stdout + run_b.stderr)

            wt_b_wrappers_root = shared / shared_build_dir.WORKTREE_WRAPPERS_DIR / shared_build_dir.worktree_key(wt_b)
            b_clippy_wrappers = list(wt_b_wrappers_root.glob("wrap-*/clippy-driver"))
            self.assertEqual(len(b_clippy_wrappers), 1, b_clippy_wrappers)
            self.assertFalse(b_clippy_wrappers[0].is_symlink())

            for label, compiler_bin in (
                ("wt_b_wrapper", str(b_clippy_wrappers[0])),
                ("toolchain_clippy", toolchain_clippy),
            ):
                with self.subTest(label=label):
                    direct = subprocess.run(
                        [
                            real_sccache, compiler_bin,
                            "--crate-name", f"direct_{label}", "--crate-type=lib", "--emit=dep-info,metadata",
                            str(probe_src), "--out-dir", str(out_dir),
                        ],
                        env=sccache_env, capture_output=True, text=True, timeout=30, check=False,
                    )
                    self.assertEqual(direct.returncode, 0, f"{label} failed:\n{direct.stdout}\n{direct.stderr}")
        finally:
            subprocess.run(
                [real_sccache, "--stop-server"],
                env=sccache_env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                timeout=10, check=False,
            )
            short_temp.cleanup()


FLOCK_CHILD = (
    "import fcntl, os, sys, time\n"
    "path, release = sys.argv[1], sys.argv[2]\n"
    "os.makedirs(os.path.dirname(path), exist_ok=True)\n"
    "handle = open(path, 'a')\n"
    "fcntl.flock(handle, fcntl.LOCK_EX)\n"
    "print(f'locked {os.getpid()}', flush=True)\n"
    "deadline = time.monotonic() + 120\n"
    "while release != '-' and not os.path.exists(release) and time.monotonic() < deadline:\n"
    "    time.sleep(0.05)\n"
    "sys.exit(int(sys.argv[3]) if len(sys.argv) > 3 else 0)\n"
)


@unittest.skipUnless(os.path.isfile("/proc/locks"), "the lock-wait watcher reads Linux /proc/locks")
class LockWaitWatchTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="lock-wait-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.build_dir = self.tmp / "build"
        self.lock = self.build_dir / "debug" / ".cargo-build-lock"
        self.release = self.tmp / "release"
        self.worktree_a = self.tmp / "wt-a"
        self.worktree_b = self.tmp / "wt-b"
        for worktree in (self.worktree_a, self.worktree_b):
            worktree.mkdir()
        self.env = {k: v for k, v in os.environ.items() if not k.startswith(("LOCK_WAIT_", "INTENT_BUILD_LOCK_"))}
        self.env.update({"LOCK_WAIT_POLL": "0.1", "LOCK_WAIT_GRACE": "0", "LOCK_WAIT_REPORT": "0.4"})

    def _wrapper(self, worktree: Path, target: str | None) -> list[str]:
        return [
            sys.executable, "-S", "-B", str(ROOT / "scripts" / "shared_build_dir.py"),
            "--intentd-dir", str(worktree), "--build-dir", str(self.build_dir), "--force",
            *(["--target", target] if target else []), "--",
        ]

    def _wrapped(self, worktree: Path, target: str, release: str = "-", code: int = 0) -> list[str]:
        return [*self._wrapper(worktree, target), sys.executable, "-c", FLOCK_CHILD, str(self.lock), release, str(code)]

    def _start_holder(self) -> tuple[subprocess.Popen, int]:
        holder = subprocess.Popen(
            self._wrapped(self.worktree_a, "check", str(self.release)),
            env=self.env, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
        )

        def stop() -> None:
            self.release.touch()
            try:
                holder.wait(timeout=10)
            except subprocess.TimeoutExpired:
                holder.kill()
                holder.wait()
            holder.stdout.close()

        self.addCleanup(stop)
        line = holder.stdout.readline().split()
        self.assertEqual(line[:1], ["locked"], "holder never took the lock")
        return holder, int(line[1])

    def test_waiter_names_holder_and_age_then_hints_and_gives_up_at_max(self) -> None:
        _, holder_pid = self._start_holder()
        env = dict(self.env, LOCK_WAIT_HINT="0.02", LOCK_WAIT_MAX="0.05")
        run = subprocess.run(
            self._wrapped(self.worktree_b, "clippy-postgres"),
            env=env, capture_output=True, text=True, timeout=60,
        )
        self.assertEqual(run.returncode, 75, run.stderr)
        self.assertNotIn("locked", run.stdout)
        self.assertRegex(run.stderr, r"clippy-postgres: waiting \d+s for the shared Cargo build-dir lock")
        self.assertIn(str(self.lock), run.stderr)
        self.assertRegex(run.stderr, rf"held by PID {holder_pid}, running \d+s")
        self.assertIn("target check", run.stderr)
        self.assertIn(f"worktree {os.path.realpath(self.worktree_a)}", run.stderr)
        self.assertIn("make test-select E=", run.stderr)
        self.assertIn("SHARED_BUILD_DIR=0 make clippy-postgres", run.stderr)
        self.assertIn("LOCK_WAIT_MAX=0.05", run.stderr)

    def test_waiter_reports_then_runs_when_holder_releases(self) -> None:
        holder, _ = self._start_holder()
        waiter = subprocess.Popen(
            self._wrapped(self.worktree_b, "check", code=7),
            env=self.env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        seen = []
        for line in waiter.stderr:
            seen.append(line)
            if "waiting" in line:
                self.release.touch()
                break
        out, err = waiter.communicate(timeout=60)
        stderr = "".join(seen) + err
        self.assertEqual(waiter.returncode, 7, stderr)
        self.assertIn("locked", out)
        self.assertIn("got the shared Cargo build-dir lock after", stderr)
        self.assertNotIn("make test-select", stderr)
        holder.wait(timeout=10)

    def test_short_wait_inside_grace_is_silent(self) -> None:
        holder, _ = self._start_holder()
        waiter = subprocess.Popen(
            self._wrapped(self.worktree_b, "check"),
            env=dict(self.env, LOCK_WAIT_GRACE="60"), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        time.sleep(1)
        self.release.touch()
        out, err = waiter.communicate(timeout=60)
        self.assertEqual(waiter.returncode, 0)
        self.assertIn("locked", out)
        self.assertEqual(err, "")
        holder.wait(timeout=10)

    def test_uncontended_run_is_silent_and_keeps_exit_status(self) -> None:
        run = subprocess.run(
            self._wrapped(self.worktree_b, "check", code=3),
            env=self.env, capture_output=True, text=True, timeout=30,
        )
        self.assertEqual(run.returncode, 3)
        self.assertEqual(run.stderr, "")

    def test_signalled_child_kills_the_wrapper_with_the_same_signal(self) -> None:
        run = subprocess.run(
            [*self._wrapper(self.worktree_b, None),
             sys.executable, "-c", "import os, signal; os.kill(os.getpid(), signal.SIGTERM)"],
            env=self.env, capture_output=True, text=True, timeout=30,
        )
        self.assertEqual(run.returncode, -15)

    def test_nested_wrapper_reports_once_under_the_outer_target(self) -> None:
        self._start_holder()
        run = subprocess.run(
            [*self._wrapper(self.worktree_b, "gate"), *self._wrapped(self.worktree_b, "check")],
            env=dict(self.env, LOCK_WAIT_MAX="0.03"), capture_output=True, text=True, timeout=60,
        )
        self.assertEqual(run.returncode, 75, run.stderr)
        lines = [line for line in run.stderr.splitlines() if line.startswith("[build-dir-lock]")]
        self.assertTrue(lines)
        self.assertTrue(all(line.startswith("[build-dir-lock] gate:") or "Fallbacks" in line for line in lines), lines)

    def test_watch_off_execs_the_command_in_place(self) -> None:
        proc = subprocess.Popen(
            self._wrapped(self.worktree_b, "check"),
            env=dict(self.env, LOCK_WAIT_WATCH="0"), stdout=subprocess.PIPE, text=True,
        )
        out, _ = proc.communicate(timeout=30)
        self.assertEqual(out.split(), ["locked", str(proc.pid)])


if __name__ == "__main__":
    unittest.main()
