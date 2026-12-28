#!/usr/bin/env python3
"""Local make build and Rust gates configure sccache safely off worktree temp dirs."""
import errno
import json
import os
from pathlib import Path
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
from make_fixture_env import fixture_env  # noqa: E402


def free_port():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(('127.0.0.1', 0))
        return sock.getsockname()[1]


def _pid_alive(pid):
    if pid is None:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    if os.path.isdir('/proc'):
        try:
            stat_text = Path(f'/proc/{pid}/stat').read_text(encoding='utf-8')
        except (FileNotFoundError, ProcessLookupError):
            return False
        except OSError as exc:
            if exc.errno in (errno.ENOENT, errno.ESRCH):
                return False
            return True
        rparen = stat_text.rfind(')')
        if rparen != -1 and stat_text[rparen + 2 : rparen + 3] in ('Z', 'X', 'x'):
            return False
    return True


def _port_closed(port):
    try:
        with socket.create_connection(('127.0.0.1', port), timeout=0.2):
            return False
    except ConnectionRefusedError:
        return True
    except OSError as exc:
        return exc.errno == errno.ECONNREFUSED


FAKE_SCCACHE = textwrap.dedent('''\
    #!{python}
    import errno
    import json
    import os
    from pathlib import Path
    import signal
    import socket
    import subprocess
    import sys
    import tempfile
    import time

    PORT = int(os.environ.get("SCCACHE_SERVER_PORT", "4226"))
    LOG = Path(os.environ["FAKE_SCCACHE_LOG"])
    PID_FILE = Path(os.environ["FAKE_SCCACHE_PID_FILE"])
    FAIL_STATS_FILE = Path(os.environ["FAKE_SCCACHE_FAIL_STATS_FILE"])

    def log(event, **extra):
        entry = {{"event": event, **extra}}
        with LOG.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry) + "\\n")

    def read_pid():
        try:
            return int(PID_FILE.read_text(encoding="utf-8").strip())
        except (OSError, ValueError):
            return None

    def pid_alive(pid):
        if pid is None:
            return False
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return False
        except PermissionError:
            return True
        except OSError:
            return False
        if os.path.isdir("/proc"):
            try:
                stat_text = Path(f"/proc/{{pid}}/stat").read_text(encoding="utf-8")
            except (FileNotFoundError, ProcessLookupError):
                return False
            except OSError as exc:
                if exc.errno in (errno.ENOENT, errno.ESRCH):
                    return False
                return True
            rparen = stat_text.rfind(")")
            if rparen != -1 and stat_text[rparen + 2 : rparen + 3] in ("Z", "X", "x"):
                return False
        return True

    def port_closed():
        try:
            with socket.create_connection(("127.0.0.1", PORT), timeout=0.2):
                return False
        except ConnectionRefusedError:
            return True
        except OSError as exc:
            return exc.errno == errno.ECONNREFUSED

    def wait_stopped(pid, timeout):
        deadline = time.monotonic() + timeout
        while True:
            if port_closed() and not pid_alive(pid):
                return True
            if time.monotonic() >= deadline:
                return False
            time.sleep(0.02)

    def signal_pid(pid, sig):
        if pid is None:
            return
        try:
            os.kill(pid, sig)
        except OSError:
            pass

    def remove_pid_file(pid):
        try:
            if PID_FILE.exists():
                if pid is None or PID_FILE.read_text(encoding="utf-8").strip() == str(pid):
                    PID_FILE.unlink()
        except OSError:
            pass

    def request(cmd, timeout=2.0):
        with socket.create_connection(("127.0.0.1", PORT), timeout=timeout) as conn:
            conn.sendall((cmd + "\\n").encode("utf-8"))
            data = b""
            while not data.endswith(b"\\n"):
                chunk = conn.recv(4096)
                if not chunk:
                    break
                data += chunk
            return data.decode("utf-8", "replace").strip()

    def serve():
        server_tmp = os.environ.get("TMPDIR") or "/tmp"
        poison_clippy = os.environ.get("FAKE_SCCACHE_POISON_CLIPPY") == "1"
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.settimeout(60.0)
        try:
            sock.bind(("127.0.0.1", PORT))
            PID_FILE.write_text(str(os.getpid()), encoding="utf-8")
            log(
                "server_started",
                pid=os.getpid(),
                tmpdir=os.environ.get("TMPDIR"),
                tmp=os.environ.get("TMP"),
                temp=os.environ.get("TEMP"),
            )
            sock.listen(16)
            while True:
                try:
                    conn, _ = sock.accept()
                except socket.timeout:
                    break
                try:
                    with conn:
                        conn.settimeout(5.0)
                        raw = b""
                        while not raw.endswith(b"\\n"):
                            chunk = conn.recv(4096)
                            if not chunk:
                                break
                            raw += chunk
                        cmd = raw.decode("utf-8", "replace").strip()
                        if not cmd:
                            continue
                        if cmd == "PING":
                            conn.sendall(b"OK\\n")
                        elif cmd == "STATS":
                            if FAIL_STATS_FILE.exists():
                                conn.sendall(b"ERR stats failed\\n")
                            else:
                                conn.sendall(b"OK\\n")
                        elif cmd == "STOP":
                            stop_delay = float(os.environ.get("FAKE_SCCACHE_STOP_DELAY", "0") or "0")
                            if stop_delay > 0:
                                time.sleep(stop_delay)
                            try:
                                conn.sendall(b"OK\\n")
                            except OSError:
                                pass
                            break
                        elif cmd == "COMPILE" or cmd.startswith("COMPILE "):
                            compiler = cmd[len("COMPILE"):].strip()
                            if not (os.path.isdir(server_tmp) and os.access(server_tmp, os.W_OK | os.X_OK)):
                                conn.sendall(
                                    f"ERR 254 sccache: error: Failed to create temp dir: No such file or directory (os error 2) at path \\"{{server_tmp}}/sccacheXXXXXX\\"\\n".encode("utf-8")
                                )
                            elif poison_clippy and os.path.basename(compiler) == "clippy-driver":
                                conn.sendall(
                                    b'ERR 254 sccache: error: failed to spawn "/tmp/deleted-wt/wrap-dead/clippy-driver": No such file or directory (os error 2)\\n'
                                )
                            else:
                                with tempfile.TemporaryDirectory(prefix="sccache", dir=server_tmp):
                                    pass
                                conn.sendall(b"OK\\n")
                        else:
                            conn.sendall(b"OK\\n")
                except OSError:
                    pass
        finally:
            sock.close()
            remove_pid_file(os.getpid())

    def start_daemon():
        try:
            request("STATS")
            sys.stderr.write("sccache: error: Server startup failed: Address in use\\n")
            return 2
        except OSError:
            pass
        child_env = dict(os.environ)
        if child_env.get("FAKE_SCCACHE_HIDE_MARKER") == "1":
            child_env.pop("SCCACHE_START_SERVER", None)
        else:
            child_env["SCCACHE_START_SERVER"] = "1"
        subprocess.Popen(
            [sys.executable, __file__, "--internal-serve"],
            env=child_env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            try:
                if request("PING", timeout=0.5) == "OK":
                    return 0
            except OSError:
                pass
            time.sleep(0.02)
        sys.stderr.write("sccache: error: timed out waiting for fake server startup\\n")
        return 2

    def main():
        args = sys.argv[1:]
        if args == ["--internal-serve"]:
            serve()
            return 0
        if args == ["--start-server"]:
            return start_daemon()
        if args == ["--stop-server"]:
            pid = read_pid()
            try:
                resp = request("STOP")
            except OSError:
                if pid is not None and pid_alive(pid):
                    if not wait_stopped(pid, 1.0):
                        signal_pid(pid, signal.SIGTERM)
                        if not wait_stopped(pid, 1.0):
                            signal_pid(pid, signal.SIGKILL)
                            wait_stopped(pid, 0.5)
                    remove_pid_file(pid)
                sys.stderr.write("sccache: error: couldn't connect to server\\n")
                return 2
            log("server_stopped", response=resp)
            if not wait_stopped(pid, 2.0):
                pid = pid or read_pid()
                signal_pid(pid, signal.SIGTERM)
                if not wait_stopped(pid, 1.0):
                    signal_pid(pid, signal.SIGKILL)
                    wait_stopped(pid, 1.0)
            remove_pid_file(pid)
            return 0 if (port_closed() and not pid_alive(pid)) else 2
        if args[:1] == ["--show-stats"]:
            try:
                resp = request("STATS")
            except OSError:
                sys.stdout.write("Compile requests                      0\\n")
                return 0
            if resp == "OK":
                sys.stdout.write("Compile requests                      0\\n")
                return 0
            sys.stderr.write(f"sccache: error: {{resp}}\\n")
            return 2
        # Compiler invocation: auto-start with caller TMPDIR if not running.
        compiler = args[0] if args else ""
        compile_cmd = f"COMPILE {{compiler}}" if compiler else "COMPILE"
        try:
            resp = request(compile_cmd)
        except OSError:
            rc = start_daemon()
            if rc != 0:
                return rc
            resp = request(compile_cmd)
        log("compile", response=resp, compiler=compiler, cwd=os.getcwd(), tmpdir=os.environ.get("TMPDIR"))
        if resp == "OK":
            return 0
        parts = resp.split(" ", 2)
        code = int(parts[1]) if len(parts) >= 2 and parts[1].isdigit() else 254
        msg = parts[2] if len(parts) >= 3 else resp
        sys.stderr.write(msg + "\\n")
        return code

    if __name__ == "__main__":
        raise SystemExit(main())
''')


class LocalCache(unittest.TestCase):
    def run_build(self, configured=False, binary=True, wrapper=None, disabled=False):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / 'Cargo.toml').write_text('')
            for name, script in {
                'cargo': '#!/bin/sh\nprintf "wrapper=%s\\nendpoint=%s\\n" "$RUSTC_WRAPPER" "$SCCACHE_WEBDAV_ENDPOINT"\n',
                'bash': '#!/bin/sh\nexec /bin/bash "$@"\n',
                'python3': f'#!/bin/sh\nexec "{sys.executable}" "$@"\n',
                **({'sccache': '#!/bin/sh\nexit 0\n'} if binary else {}),
            }.items():
                p = root / name
                p.write_text(script)
                p.chmod(0o755)
            env = fixture_env(
                PATH=temp,
                XDG_CACHE_HOME=str(root / 'cache'),
                SCCACHE_SERVER_PORT=str(free_port()),
            )
            if configured:
                env.update(SCCACHE_WEBDAV_ENDPOINT='https://cache.example.com', SCCACHE_WEBDAV_TOKEN='fixture-secret')
            if wrapper is not None:
                env['RUSTC_WRAPPER'] = wrapper
            if disabled:
                env['INTENT_SCCACHE_DISABLED'] = '1'
            # Use the real recipe with the preflight overridden by a test-only makefile.
            fixture = root / 'fixture.mk'
            fixture.write_text(f'include {ROOT}/Makefile\nensure-intentd-submodule: ;\n')
            result = subprocess.run(
                ['/usr/bin/make', '-s', '-f', str(fixture), 'build', f'INTENTD_DIR={root}', f'PATH={temp}'],
                env=env, cwd=ROOT, capture_output=True, text=True,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertNotIn('fixture-secret', result.stdout + result.stderr)
            return result.stdout

    def test_configured(self):
        self.assertIn('wrapper=sccache', self.run_build(configured=True))

    def test_unconfigured(self):
        self.assertIn('wrapper=\n', self.run_build())

    def test_missing_tool(self):
        self.assertIn('wrapper=\n', self.run_build(configured=True, binary=False))

    def test_explicit_wrapper(self):
        self.assertIn('wrapper=custom', self.run_build(configured=True, wrapper='custom'))

    def test_explicit_disabled_wrapper(self):
        self.assertIn('wrapper=\n', self.run_build(configured=True, wrapper=''))

    # setup-sccache.py leaves the WebDAV values but no RUSTC_WRAPPER when the
    # job's server cannot start; re-wrapping would hit sccache's 10 s startup
    # timeout again (intent-hq/intent#8802), so its marker keeps the build uncached.
    def test_ci_fallback_marker(self):
        self.assertIn('wrapper=\n', self.run_build(configured=True, disabled=True))


class SccacheTempDirSafety(unittest.TestCase):
    """Shared sccache server stays off worktree TMPDIRs and recovers if poisoned."""

    def setUp(self):
        # Place the test root under /tmp when writable so host $HOME/.cargo/config.toml
        # is never an ancestor of self.root when the caller's TMPDIR lives under $HOME.
        tmp_parent = '/tmp' if (os.path.isdir('/tmp') and os.access('/tmp', os.W_OK | os.X_OK)) else None
        self.temp_obj = tempfile.TemporaryDirectory(prefix='test-local-sccache-', dir=tmp_parent)
        self.root = Path(self.temp_obj.name)
        self.bin = self.root / 'bin'
        self.bin.mkdir()
        self.home = self.root / 'home'
        self.home.mkdir()
        self.durable_tmp = self.root / 'durable-tmp'
        self.durable_tmp.mkdir()
        self.port = free_port()
        self.log = self.root / 'fake-sccache.jsonl'
        self.pid_file = self.root / 'fake-sccache.pid'
        self.fail_stats_file = self.root / 'fail-stats'

        self.sccache = self.bin / 'sccache'
        self.sccache.write_text(FAKE_SCCACHE.format(python=sys.executable), encoding='utf-8')
        self.sccache.chmod(0o755)
        self.rustc = self.bin / 'rustc'
        self.rustc.write_text('#!/bin/sh\nexit 0\n', encoding='utf-8')
        self.rustc.chmod(0o755)

        # unittest runs addCleanup in LIFO order: stop the fake server before deleting temp_obj.
        self.addCleanup(self.temp_obj.cleanup)
        self.addCleanup(self._cleanup_server)

    def _read_server_pid(self):
        try:
            return int(self.pid_file.read_text(encoding='utf-8').strip())
        except (OSError, ValueError):
            return None

    def _wait_server_stopped(self, pid, timeout):
        deadline = time.monotonic() + timeout
        while True:
            if _port_closed(self.port) and not _pid_alive(pid):
                return True
            if time.monotonic() >= deadline:
                return False
            time.sleep(0.02)

    def _cleanup_server(self, stop_timeout=5.0, term_timeout=2.0, kill_timeout=2.0):
        pid = self._read_server_pid()
        if pid is None and _port_closed(self.port):
            self.pid_file.unlink(missing_ok=True)
            return

        stop_ok = False
        if not _port_closed(self.port):
            try:
                res = subprocess.run(
                    [str(self.sccache), '--stop-server'],
                    env=self.base_env(),
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=stop_timeout,
                    check=False,
                )
                stop_ok = res.returncode == 0
            except (OSError, subprocess.SubprocessError):
                pass
            if pid is None:
                pid = self._read_server_pid()

        grace_timeout = 0.5 if (stop_ok or _port_closed(self.port)) else 0.0
        if not self._wait_server_stopped(pid, grace_timeout):
            pid = pid or self._read_server_pid()
            if pid is not None and _pid_alive(pid):
                try:
                    os.kill(pid, signal.SIGTERM)
                except OSError:
                    pass
            if not self._wait_server_stopped(pid, term_timeout):
                pid = pid or self._read_server_pid()
                if pid is not None and _pid_alive(pid):
                    try:
                        os.kill(pid, signal.SIGKILL)
                    except OSError:
                        pass
                if not self._wait_server_stopped(pid, kill_timeout):
                    raise RuntimeError(
                        f'fake sccache server on port {self.port} (pid={pid}) did not exit cleanly '
                        f'(pid_alive={_pid_alive(pid)}, port_closed={_port_closed(self.port)})'
                    )

        self.pid_file.unlink(missing_ok=True)

    def base_env(self, worktree_tmp=None, **overrides):
        env = fixture_env(
            HOME=str(self.home),
            PATH=f'{self.bin}{os.pathsep}{os.environ["PATH"]}',
            SCCACHE_SERVER_PORT=str(self.port),
            INTENT_SCCACHE_TMPDIR=str(self.durable_tmp),
            FAKE_SCCACHE_LOG=str(self.log),
            FAKE_SCCACHE_PID_FILE=str(self.pid_file),
            FAKE_SCCACHE_FAIL_STATS_FILE=str(self.fail_stats_file),
        )
        if worktree_tmp is not None:
            env['TMPDIR'] = str(worktree_tmp)
            env['TEMP'] = str(worktree_tmp)
            env['TMP'] = str(worktree_tmp)
        env.update(overrides)
        return env

    def read_events(self):
        if not self.log.exists():
            return []
        return [json.loads(line) for line in self.log.read_text(encoding='utf-8').splitlines() if line.strip()]

    def write_cargo_config(self, directory, content):
        cfg_dir = directory / '.cargo'
        cfg_dir.mkdir(parents=True, exist_ok=True)
        (cfg_dir / 'config.toml').write_text(content, encoding='utf-8')

    def test_starts_server_with_durable_tmpdir_and_preserves_child_tmpdir(self):
        wt_tmp = self.root / 'worktree-1' / 'tmp'
        wt_tmp.mkdir(parents=True)
        env = self.base_env(worktree_tmp=wt_tmp, RUSTC_WRAPPER='sccache')
        result = subprocess.run(
            [
                'bash', str(ROOT / 'scripts/with-sccache.sh'),
                'bash', '-c',
                'printf "child_tmpdir=%s\\nchild_temp=%s\\nchild_tmp=%s\\n" "$TMPDIR" "$TEMP" "$TMP" && sccache rustc --emit=dep-info',
            ],
            env=env, cwd=self.root, capture_output=True, text=True, check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(f'child_tmpdir={wt_tmp}\n', result.stdout)
        self.assertIn(f'child_temp={wt_tmp}\n', result.stdout)
        self.assertIn(f'child_tmp={wt_tmp}\n', result.stdout)

        starts = [e for e in self.read_events() if e['event'] == 'server_started']
        self.assertEqual(len(starts), 1, starts)
        self.assertEqual(starts[0]['tmpdir'], str(self.durable_tmp))
        self.assertEqual(starts[0]['temp'], str(self.durable_tmp))
        self.assertEqual(starts[0]['tmp'], str(self.durable_tmp))

        # Deleting the worktree TMPDIR must not break subsequent builds against the shared server.
        shutil.rmtree(wt_tmp)
        wt2_tmp = self.root / 'worktree-2' / 'tmp'
        wt2_tmp.mkdir(parents=True)
        follow = subprocess.run(
            [str(self.sccache), 'rustc', '--emit=dep-info'],
            env=self.base_env(worktree_tmp=wt2_tmp),
            capture_output=True, text=True, check=False,
        )
        self.assertEqual(follow.returncode, 0, follow.stderr)

    def test_restarts_existing_server_pointing_at_deleted_worktree_tmpdir(self):
        # Simulate an old worktree starting sccache directly with its own TMPDIR, then being deleted.
        old_tmp = self.root / 'deleted-worktree' / 'tmp'
        old_tmp.mkdir(parents=True)
        start = subprocess.run(
            [str(self.sccache), '--start-server'],
            env=self.base_env(worktree_tmp=old_tmp),
            capture_output=True, text=True, check=False,
        )
        self.assertEqual(start.returncode, 0, start.stderr)
        shutil.rmtree(old_tmp)

        # Confirm the poisoned server actually fails compiles before recovery.
        broken = subprocess.run(
            [str(self.sccache), 'rustc', '--emit=dep-info'],
            env=self.base_env(),
            capture_output=True, text=True, check=False,
        )
        self.assertEqual(broken.returncode, 254)
        self.assertIn('Failed to create temp dir', broken.stderr)

        # Running with-sccache.sh detects the deleted server TMPDIR and restarts it on durable_tmp.
        new_tmp = self.root / 'active-worktree' / 'tmp'
        new_tmp.mkdir(parents=True)
        recovered = subprocess.run(
            ['bash', str(ROOT / 'scripts/with-sccache.sh'), str(self.sccache), 'rustc', '--emit=dep-info'],
            env=self.base_env(worktree_tmp=new_tmp, RUSTC_WRAPPER='sccache'),
            cwd=self.root, capture_output=True, text=True, check=False,
        )
        self.assertEqual(recovered.returncode, 0, recovered.stderr)
        self.assertIn('restarting sccache server', recovered.stderr)
        self.assertEqual(recovered.stdout, '')

        starts = [e for e in self.read_events() if e['event'] == 'server_started']
        self.assertEqual(len(starts), 2, starts)
        self.assertEqual(starts[0]['tmpdir'], str(old_tmp))
        self.assertEqual(starts[1]['tmpdir'], str(self.durable_tmp))

        # Deleting the second worktree TMPDIR also leaves the recovered server working.
        shutil.rmtree(new_tmp)
        follow = subprocess.run(
            [str(self.sccache), 'rustc', '--emit=dep-info'],
            env=self.base_env(),
            capture_output=True, text=True, check=False,
        )
        self.assertEqual(follow.returncode, 0, follow.stderr)

    def test_restarts_server_via_health_probe_when_proc_env_unavailable(self):
        # Hide SCCACHE_START_SERVER so process-env inspection returns unknown (as on restricted hosts/macOS),
        # exercising the compile health-probe recovery path.
        old_tmp = self.root / 'deleted-no-proc' / 'tmp'
        old_tmp.mkdir(parents=True)
        start = subprocess.run(
            [str(self.sccache), '--start-server'],
            env=self.base_env(worktree_tmp=old_tmp, FAKE_SCCACHE_HIDE_MARKER='1'),
            capture_output=True, text=True, check=False,
        )
        self.assertEqual(start.returncode, 0, start.stderr)
        shutil.rmtree(old_tmp)

        new_tmp = self.root / 'next-worktree' / 'tmp'
        new_tmp.mkdir(parents=True)
        recovered = subprocess.run(
            ['bash', str(ROOT / 'scripts/with-sccache.sh'), str(self.sccache), 'rustc', '--emit=dep-info'],
            env=self.base_env(worktree_tmp=new_tmp, RUSTC_WRAPPER='sccache'),
            cwd=self.root, capture_output=True, text=True, check=False,
        )
        self.assertEqual(recovered.returncode, 0, recovered.stderr)
        self.assertIn('restarting sccache server', recovered.stderr)
        starts = [e for e in self.read_events() if e['event'] == 'server_started']
        self.assertEqual(len(starts), 2, starts)
        self.assertEqual(starts[1]['tmpdir'], str(self.durable_tmp))

    def test_restarts_server_when_show_stats_fails(self):
        start = subprocess.run(
            [str(self.sccache), '--start-server'],
            env=self.base_env(worktree_tmp=self.durable_tmp),
            capture_output=True, text=True, check=False,
        )
        self.assertEqual(start.returncode, 0, start.stderr)
        self.fail_stats_file.write_text('1', encoding='utf-8')
        try:
            recovered = subprocess.run(
                ['bash', str(ROOT / 'scripts/with-sccache.sh'), '--ensure-server'],
                env=self.base_env(RUSTC_WRAPPER='sccache'),
                cwd=self.root, capture_output=True, text=True, check=False,
            )
            self.assertEqual(recovered.returncode, 0, recovered.stderr)
            self.assertIn('restarting sccache server', recovered.stderr)
            starts = [e for e in self.read_events() if e['event'] == 'server_started']
            self.assertEqual(len(starts), 2, starts)
        finally:
            self.fail_stats_file.unlink(missing_ok=True)

    def test_healthy_running_server_is_not_restarted(self):
        start = subprocess.run(
            [str(self.sccache), '--start-server'],
            env=self.base_env(worktree_tmp=self.durable_tmp),
            capture_output=True, text=True, check=False,
        )
        self.assertEqual(start.returncode, 0, start.stderr)
        wt_tmp = self.root / 'other-worktree' / 'tmp'
        wt_tmp.mkdir(parents=True)
        run = subprocess.run(
            ['bash', str(ROOT / 'scripts/with-sccache.sh'), '--ensure-server'],
            env=self.base_env(worktree_tmp=wt_tmp, RUSTC_WRAPPER='sccache'),
            cwd=self.root, capture_output=True, text=True, check=False,
        )
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertEqual(run.stdout, '')
        self.assertEqual(run.stderr, '')
        starts = [e for e in self.read_events() if e['event'] == 'server_started']
        stops = [e for e in self.read_events() if e['event'] == 'server_stopped']
        self.assertEqual(len(starts), 1, starts)
        self.assertEqual(len(stops), 0, stops)

    def test_cargo_config_activates_preflight_without_exporting_rustc_wrapper(self):
        self.write_cargo_config(self.home, '[build]\nrustc-wrapper = "sccache"\n')
        wt_tmp = self.root / 'cfg-worktree' / 'tmp'
        wt_tmp.mkdir(parents=True)
        run = subprocess.run(
            [
                'bash', str(ROOT / 'scripts/with-sccache.sh'),
                'bash', '-c', 'printf "wrapper=%s\\n" "${RUSTC_WRAPPER-unset}"',
            ],
            env=self.base_env(worktree_tmp=wt_tmp),
            cwd=self.root, capture_output=True, text=True, check=False,
        )
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertEqual(run.stdout, 'wrapper=unset\n')
        starts = [e for e in self.read_events() if e['event'] == 'server_started']
        self.assertEqual(len(starts), 1, starts)
        self.assertEqual(starts[0]['tmpdir'], str(self.durable_tmp))

        # Explicit disables (RUSTC_WRAPPER="", custom wrapper, INTENT_SCCACHE_DISABLED=1) skip sccache.
        self._cleanup_server()
        self.log.unlink(missing_ok=True)
        for overrides in (
            {'RUSTC_WRAPPER': ''},
            {'RUSTC_WRAPPER': 'custom-wrapper'},
            {'INTENT_SCCACHE_DISABLED': '1'},
        ):
            with self.subTest(overrides=overrides):
                skipped = subprocess.run(
                    ['bash', str(ROOT / 'scripts/with-sccache.sh'), '--ensure-server'],
                    env=self.base_env(worktree_tmp=wt_tmp, **overrides),
                    cwd=self.root, capture_output=True, text=True, check=False,
                )
                self.assertEqual(skipped.returncode, 0, skipped.stderr)
                self.assertEqual(self.read_events(), [])

    def test_makefile_rust_gates_recover_poisoned_sccache_and_skip_dry_run(self):
        self.write_cargo_config(self.home, '[build]\nrustc-wrapper = "sccache"\n')
        intentd = self.root / 'intentd'
        intentd.mkdir()
        (intentd / 'Cargo.toml').write_text('[workspace]\n', encoding='utf-8')
        cargo = self.bin / 'cargo'
        cargo.write_text(
            '#!/bin/sh\n'
            'if [ "$1" = "clippy" ]; then exec sccache rustc --emit=dep-info; fi\n'
            'exit 0\n',
            encoding='utf-8',
        )
        cargo.chmod(0o755)
        fixture = self.root / 'fixture.mk'
        fixture.write_text(
            f'include {ROOT}/Makefile\n'
            'ensure-intentd-submodule: ;\n'
            'intentd-tree-preflight: ;\n',
            encoding='utf-8',
        )

        # Poison the server with a deleted worktree TMPDIR, then run `make clippy`.
        old_tmp = self.root / 'dead-wt' / 'tmp'
        old_tmp.mkdir(parents=True)
        self.assertEqual(
            subprocess.run([str(self.sccache), '--start-server'], env=self.base_env(worktree_tmp=old_tmp),
                           capture_output=True, text=True, check=False).returncode,
            0,
        )
        shutil.rmtree(old_tmp)

        wt_tmp = self.root / 'live-wt' / 'tmp'
        wt_tmp.mkdir(parents=True)
        clippy = subprocess.run(
            ['/usr/bin/make', '-s', '-f', str(fixture), 'clippy',
             f'INTENTD_DIR={intentd}', 'SHARED_BUILD_DIR=0', 'COMPACT=0'],
            env=self.base_env(worktree_tmp=wt_tmp),
            cwd=ROOT, capture_output=True, text=True, check=False,
        )
        self.assertEqual(clippy.returncode, 0, clippy.stdout + clippy.stderr)
        self.assertIn('restarting sccache server', clippy.stderr)
        starts = [e for e in self.read_events() if e['event'] == 'server_started']
        self.assertEqual(len(starts), 2, starts)
        self.assertEqual(starts[1]['tmpdir'], str(self.durable_tmp))

        # DRY_RUN=1 on test-changed must not start or touch sccache.
        self._cleanup_server()
        self.log.unlink(missing_ok=True)
        (intentd / 'scripts').mkdir()
        changed = intentd / 'scripts' / 'changed-tests.sh'
        changed.write_text('#!/bin/sh\necho dry-run-plan\n', encoding='utf-8')
        changed.chmod(0o755)
        dry = subprocess.run(
            ['/usr/bin/make', '-s', '-f', str(fixture), 'test-changed',
             f'INTENTD_DIR={intentd}', 'DRY_RUN=1', 'HERMETIC=0'],
            env=self.base_env(worktree_tmp=wt_tmp),
            cwd=ROOT, capture_output=True, text=True, check=False,
        )
        self.assertEqual(dry.returncode, 0, dry.stdout + dry.stderr)
        self.assertEqual(self.read_events(), [])

    def test_concurrent_recovery_restarts_poisoned_server_once(self):
        old_tmp = self.root / 'concurrent-dead-wt' / 'tmp'
        old_tmp.mkdir(parents=True)
        start = subprocess.run(
            [str(self.sccache), '--start-server'],
            env=self.base_env(worktree_tmp=old_tmp, FAKE_SCCACHE_STOP_DELAY='0.2'),
            capture_output=True, text=True, check=False,
        )
        self.assertEqual(start.returncode, 0, start.stderr)
        shutil.rmtree(old_tmp)

        new_tmp = self.root / 'concurrent-live-wt' / 'tmp'
        new_tmp.mkdir(parents=True)
        env = self.base_env(worktree_tmp=new_tmp, RUSTC_WRAPPER='sccache')
        procs = [
            subprocess.Popen(
                ['bash', str(ROOT / 'scripts/with-sccache.sh'), str(self.sccache), 'rustc', '--emit=dep-info'],
                env=env, cwd=self.root, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            )
            for _ in range(4)
        ]
        results = [(*p.communicate(timeout=30), p.returncode) for p in procs]
        for out, err, rc in results:
            self.assertEqual(rc, 0, f'out={out!r} err={err!r}')

        starts = [e for e in self.read_events() if e['event'] == 'server_started']
        stops = [e for e in self.read_events() if e['event'] == 'server_stopped']
        self.assertEqual(len(starts), 2, starts)
        self.assertEqual(len(stops), 1, stops)
        self.assertEqual(starts[1]['tmpdir'], str(self.durable_tmp))

    def test_ensure_server_ignores_webdav_endpoint_and_supports_cargo_env_and_parallel(self):
        wt_tmp = self.root / 'env-wt' / 'tmp'
        wt_tmp.mkdir(parents=True)
        # --ensure-server does not export RUSTC_WRAPPER, so WebDAV endpoint alone must not start a daemon,
        # nor shadow an explicit project-level rustc-wrapper = "".
        idle = subprocess.run(
            ['bash', str(ROOT / 'scripts/with-sccache.sh'), '--ensure-server'],
            env=self.base_env(worktree_tmp=wt_tmp, SCCACHE_WEBDAV_ENDPOINT='https://cache.example.com'),
            cwd=self.root, capture_output=True, text=True, check=False,
        )
        self.assertEqual(idle.returncode, 0, idle.stderr)
        self.assertEqual(self.read_events(), [])

        disabled_proj = self.root / 'disabled-proj'
        disabled_proj.mkdir()
        self.write_cargo_config(disabled_proj, '[build]\nrustc-wrapper = ""\n')
        self.write_cargo_config(self.home, '[build]\nrustc-wrapper = "sccache"\n')
        shadow = subprocess.run(
            ['bash', str(ROOT / 'scripts/with-sccache.sh'), '--ensure-server', '--cwd', str(disabled_proj)],
            env=self.base_env(worktree_tmp=wt_tmp, SCCACHE_WEBDAV_ENDPOINT='https://cache.example.com'),
            cwd=self.root, capture_output=True, text=True, check=False,
        )
        self.assertEqual(shadow.returncode, 0, shadow.stderr)
        self.assertEqual(self.read_events(), [])
        (self.home / '.cargo' / 'config.toml').unlink()

        # CARGO_BUILD_RUSTC_WRAPPER=sccache activates preflight.
        via_cargo_env = subprocess.run(
            ['bash', str(ROOT / 'scripts/with-sccache.sh'), '--ensure-server'],
            env=self.base_env(worktree_tmp=wt_tmp, CARGO_BUILD_RUSTC_WRAPPER='sccache'),
            cwd=self.root, capture_output=True, text=True, check=False,
        )
        self.assertEqual(via_cargo_env.returncode, 0, via_cargo_env.stderr)
        self.assertEqual(len([e for e in self.read_events() if e['event'] == 'server_started']), 1)

        # PARALLEL=1 (rustc-parallel.sh + INTENT_PARALLEL_INNER_WRAPPER=sccache) activates preflight too.
        self._cleanup_server()
        self.log.unlink(missing_ok=True)
        via_parallel = subprocess.run(
            ['bash', str(ROOT / 'scripts/with-sccache.sh'), '--ensure-server'],
            env=self.base_env(
                worktree_tmp=wt_tmp,
                RUSTC_WRAPPER=str(ROOT / 'scripts/rustc-parallel.sh'),
                INTENT_PARALLEL_INNER_WRAPPER='sccache',
            ),
            cwd=self.root, capture_output=True, text=True, check=False,
        )
        self.assertEqual(via_parallel.returncode, 0, via_parallel.stderr)
        starts = [e for e in self.read_events() if e['event'] == 'server_started']
        self.assertEqual(len(starts), 1, starts)
        self.assertEqual(starts[0]['tmpdir'], str(self.durable_tmp))

    def test_health_probe_uses_durable_tmpdir_and_probe_cwd(self):
        probe_dir = self.root / 'intentd-subdir'
        probe_dir.mkdir()
        wt_tmp = self.root / 'probe-wt' / 'tmp'
        wt_tmp.mkdir(parents=True)
        start = subprocess.run(
            [str(self.sccache), '--start-server'],
            env=self.base_env(worktree_tmp=self.durable_tmp, FAKE_SCCACHE_HIDE_MARKER='1'),
            capture_output=True, text=True, check=False,
        )
        self.assertEqual(start.returncode, 0, start.stderr)
        run = subprocess.run(
            ['bash', str(ROOT / 'scripts/with-sccache.sh'), '--ensure-server', '--cwd', str(probe_dir)],
            env=self.base_env(worktree_tmp=wt_tmp, RUSTC_WRAPPER='sccache'),
            cwd=self.root, capture_output=True, text=True, check=False,
        )
        self.assertEqual(run.returncode, 0, run.stderr)
        compiles = [e for e in self.read_events() if e['event'] == 'compile']
        self.assertGreaterEqual(len(compiles), 1, compiles)
        for event in compiles:
            self.assertEqual(event['tmpdir'], str(self.durable_tmp))
            self.assertEqual(Path(event['cwd']).resolve(), probe_dir.resolve())

    def test_restarts_healthy_tmpdir_server_when_clippy_probe_fails(self):
        clippy = self.bin / 'clippy-driver'
        clippy.write_text('#!/bin/sh\nexit 0\n', encoding='utf-8')
        clippy.chmod(0o755)

        start = subprocess.run(
            [str(self.sccache), '--start-server'],
            env=self.base_env(worktree_tmp=self.durable_tmp, FAKE_SCCACHE_POISON_CLIPPY='1'),
            capture_output=True, text=True, check=False,
        )
        self.assertEqual(start.returncode, 0, start.stderr)

        # rustc still succeeds while clippy-driver fails with exit 254 on the poisoned daemon.
        rustc_ok = subprocess.run(
            [str(self.sccache), str(self.rustc), '--emit=dep-info'],
            env=self.base_env(worktree_tmp=self.durable_tmp),
            capture_output=True, text=True, check=False,
        )
        self.assertEqual(rustc_ok.returncode, 0, rustc_ok.stderr)
        clippy_broken = subprocess.run(
            [str(self.sccache), str(clippy), '--emit=dep-info'],
            env=self.base_env(worktree_tmp=self.durable_tmp),
            capture_output=True, text=True, check=False,
        )
        self.assertEqual(clippy_broken.returncode, 254)
        self.assertIn('No such file or directory', clippy_broken.stderr)

        # Even though TMPDIR is healthy, with-sccache.sh probes clippy-driver and restarts the daemon.
        recovered = subprocess.run(
            ['bash', str(ROOT / 'scripts/with-sccache.sh'), '--ensure-server'],
            env=self.base_env(worktree_tmp=self.durable_tmp, RUSTC_WRAPPER='sccache'),
            cwd=self.root, capture_output=True, text=True, check=False,
        )
        self.assertEqual(recovered.returncode, 0, recovered.stderr)
        self.assertIn('restarting sccache server', recovered.stderr)
        starts = [e for e in self.read_events() if e['event'] == 'server_started']
        self.assertEqual(len(starts), 2, starts)

        clippy_ok = subprocess.run(
            [str(self.sccache), str(clippy), '--emit=dep-info'],
            env=self.base_env(worktree_tmp=self.durable_tmp),
            capture_output=True, text=True, check=False,
        )
        self.assertEqual(clippy_ok.returncode, 0, clippy_ok.stderr)

    def test_cleanup_server_waits_for_slow_stop_exit_and_port_close(self):
        start = subprocess.run(
            [str(self.sccache), '--start-server'],
            env=self.base_env(worktree_tmp=self.durable_tmp, FAKE_SCCACHE_STOP_DELAY='0.3'),
            capture_output=True, text=True, check=False,
        )
        self.assertEqual(start.returncode, 0, start.stderr)
        pid = self._read_server_pid()
        self.assertIsNotNone(pid)
        self.assertTrue(_pid_alive(pid))
        self.assertFalse(_port_closed(self.port))

        self._cleanup_server()
        self.assertTrue(_port_closed(self.port))
        self.assertFalse(_pid_alive(pid))
        self.assertFalse(self.pid_file.exists())

        self.log.unlink(missing_ok=True)
        restart = subprocess.run(
            ['bash', str(ROOT / 'scripts/with-sccache.sh'), '--ensure-server'],
            env=self.base_env(RUSTC_WRAPPER='sccache'),
            cwd=self.root, capture_output=True, text=True, check=False,
        )
        self.assertEqual(restart.returncode, 0, restart.stderr)
        starts = [e for e in self.read_events() if e['event'] == 'server_started']
        self.assertEqual(len(starts), 1, starts)
        self.assertNotEqual(starts[0]['pid'], pid)

    def test_cleanup_server_kills_unresponsive_server_and_waits_for_exit(self):
        start = subprocess.run(
            [str(self.sccache), '--start-server'],
            env=self.base_env(worktree_tmp=self.durable_tmp, FAKE_SCCACHE_STOP_DELAY='5'),
            capture_output=True, text=True, check=False,
        )
        self.assertEqual(start.returncode, 0, start.stderr)
        pid = self._read_server_pid()
        self.assertIsNotNone(pid)

        self._cleanup_server(stop_timeout=0.3, term_timeout=2.0, kill_timeout=2.0)
        self.assertTrue(_port_closed(self.port))
        self.assertFalse(_pid_alive(pid))
        self.assertFalse(self.pid_file.exists())

        self.log.unlink(missing_ok=True)
        restart = subprocess.run(
            ['bash', str(ROOT / 'scripts/with-sccache.sh'), '--ensure-server'],
            env=self.base_env(RUSTC_WRAPPER='sccache'),
            cwd=self.root, capture_output=True, text=True, check=False,
        )
        self.assertEqual(restart.returncode, 0, restart.stderr)
        starts = [e for e in self.read_events() if e['event'] == 'server_started']
        self.assertEqual(len(starts), 1, starts)

    @unittest.skipUnless(
        shutil.which('sccache') and shutil.which('rustc'),
        'real sccache and rustc are required for the live daemon regression test',
    )
    def test_real_sccache_recovers_from_deleted_worktree_tmpdir(self):
        real_sccache = shutil.which('sccache')
        real_port = free_port()
        # Keep paths short so sccache's `<TMPDIR>/sccacheXXXXXX/sock` startup socket
        # stays well below Linux (108) / macOS (104) SUN_LEN even under long agent TMPDIRs.
        short_parent = '/tmp' if (os.path.isdir('/tmp') and os.access('/tmp', os.W_OK | os.X_OK)) else None
        short_temp = tempfile.TemporaryDirectory(prefix='sc-', dir=short_parent)
        short_root = Path(short_temp.name)
        old_tmp = short_root / 'o'
        old_tmp.mkdir()
        new_tmp = short_root / 'n'
        new_tmp.mkdir()
        durable_tmp = short_root / 'd'
        durable_tmp.mkdir()
        out_dir = short_root / 'out'
        out_dir.mkdir()
        src = short_root / 'p.rs'
        src.write_text('pub fn answer() -> i32 { 42 }\n', encoding='utf-8')

        def real_env(tmpdir):
            env = {
                k: v for k, v in os.environ.items()
                if not k.startswith(('SCCACHE_', 'INTENT_SCCACHE_'))
            }
            env.update(
                SCCACHE_SERVER_PORT=str(real_port),
                SCCACHE_IDLE_TIMEOUT='30',
                SCCACHE_DIR=str(short_root / 'c'),
                INTENT_SCCACHE_TMPDIR=str(durable_tmp),
                TMPDIR=str(tmpdir),
                TEMP=str(tmpdir),
                TMP=str(tmpdir),
                RUSTC_WRAPPER=real_sccache,
            )
            return env

        compile_cmd = [
            real_sccache, 'rustc', '--crate-name', 'sccache_tmp_repro',
            '--crate-type=lib', '--emit=dep-info,metadata', str(src), '--out-dir', str(out_dir),
        ]
        try:
            start = subprocess.run(
                [real_sccache, '--start-server'],
                env=real_env(old_tmp), capture_output=True, text=True, check=False,
            )
            self.assertEqual(start.returncode, 0, start.stdout + start.stderr)
            shutil.rmtree(old_tmp)

            broken = subprocess.run(
                compile_cmd, env=real_env(new_tmp), capture_output=True, text=True, check=False,
            )
            self.assertNotEqual(broken.returncode, 0)
            self.assertIn('Failed to create temp dir', broken.stderr)

            recovered = subprocess.run(
                ['bash', str(ROOT / 'scripts/with-sccache.sh'), *compile_cmd],
                env=real_env(new_tmp), cwd=short_root, capture_output=True, text=True, check=False,
            )
            self.assertEqual(recovered.returncode, 0, recovered.stdout + recovered.stderr)
            self.assertIn('restarting sccache server', recovered.stderr)

            # Deleting new_tmp too proves the restarted server uses durable_tmp, not new_tmp.
            shutil.rmtree(new_tmp)
            after_delete = subprocess.run(
                compile_cmd, env=real_env(durable_tmp), capture_output=True, text=True, check=False,
            )
            self.assertEqual(after_delete.returncode, 0, after_delete.stdout + after_delete.stderr)
        finally:
            subprocess.run(
                [real_sccache, '--stop-server'],
                env=real_env(durable_tmp),
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=10,
                check=False,
            )
            short_temp.cleanup()

    @unittest.skipUnless(
        shutil.which('sccache') and shutil.which('rustc') and shutil.which('clippy-driver'),
        'real sccache, rustc, and clippy-driver are required for the live clippy recovery test',
    )
    def test_real_sccache_recovers_from_deleted_clippy_driver_symlink(self):
        real_sccache = shutil.which('sccache')
        clippy_on_path = shutil.which('clippy-driver')
        assert real_sccache and clippy_on_path

        real_port = free_port()
        short_parent = '/tmp' if (os.path.isdir('/tmp') and os.access('/tmp', os.W_OK | os.X_OK)) else None
        short_temp = tempfile.TemporaryDirectory(prefix='sc-clippy-', dir=short_parent)
        self.addCleanup(short_temp.cleanup)
        short_root = Path(os.path.realpath(short_temp.name))
        durable_tmp = short_root / 'd'
        durable_tmp.mkdir()
        out_dir = short_root / 'out'
        out_dir.mkdir()
        src = short_root / 'p.rs'
        src.write_text('pub fn answer() -> i32 { 42 }\n', encoding='utf-8')

        def real_env():
            env = {
                k: v for k, v in os.environ.items()
                if not k.startswith(('SCCACHE_', 'INTENT_SCCACHE_'))
            }
            env.update(
                SCCACHE_SERVER_PORT=str(real_port),
                SCCACHE_IDLE_TIMEOUT='30',
                SCCACHE_DIR=str(short_root / 'c'),
                INTENT_SCCACHE_TMPDIR=str(durable_tmp),
                TMPDIR=str(durable_tmp),
                TEMP=str(durable_tmp),
                TMP=str(durable_tmp),
                RUSTC_WRAPPER=real_sccache,
            )
            return env

        rustup = Path(os.path.abspath(clippy_on_path)).with_name('rustup')
        if rustup.is_file() and os.access(rustup, os.X_OK):
            which_run = subprocess.run(
                [str(rustup), 'which', 'clippy-driver'],
                cwd=short_root,
                env={**real_env(), 'RUSTUP_AUTO_INSTALL': '0'},
                capture_output=True, text=True, check=False,
            )
            toolchain_clippy = which_run.stdout.strip()
            if which_run.returncode != 0 or not toolchain_clippy or not Path(toolchain_clippy).is_file():
                self.skipTest('clippy-driver component is not installed for the active rustup toolchain')
            toolchain_clippy = os.path.realpath(toolchain_clippy)
        else:
            toolchain_clippy = os.path.realpath(clippy_on_path)

        dead_dir = short_root / 'dead'
        dead_dir.mkdir()
        dead_link = dead_dir / 'clippy-driver'
        dead_link.symlink_to(toolchain_clippy)

        try:
            start = subprocess.run(
                [real_sccache, '--start-server'],
                env=real_env(), capture_output=True, text=True, check=False,
            )
            self.assertEqual(start.returncode, 0, start.stdout + start.stderr)

            # Poison the daemon with a symlinked clippy-driver, then remove the symlink.
            poison = subprocess.run(
                [
                    real_sccache, str(dead_link),
                    '--crate-name', 'clippy_poison', '--crate-type=lib',
                    '--emit=dep-info,metadata', str(src), '--out-dir', str(out_dir),
                ],
                env=real_env(), capture_output=True, text=True, check=False,
            )
            self.assertEqual(poison.returncode, 0, poison.stdout + poison.stderr)
            shutil.rmtree(dead_dir)

            # Confirm rustc still works while direct toolchain clippy-driver fails on the deleted symlink.
            rustc_ok = subprocess.run(
                [
                    real_sccache, 'rustc',
                    '--crate-name', 'rustc_ok', '--crate-type=lib',
                    '--emit=dep-info,metadata', str(src), '--out-dir', str(out_dir),
                ],
                env=real_env(), capture_output=True, text=True, check=False,
            )
            self.assertEqual(rustc_ok.returncode, 0, rustc_ok.stdout + rustc_ok.stderr)

            broken = subprocess.run(
                [
                    real_sccache, toolchain_clippy,
                    '--crate-name', 'clippy_broken', '--crate-type=lib',
                    '--emit=dep-info,metadata', str(src), '--out-dir', str(out_dir),
                ],
                env=real_env(), capture_output=True, text=True, check=False,
            )
            self.assertNotEqual(broken.returncode, 0)
            self.assertIn('No such file or directory', broken.stderr)

            # with-sccache.sh detects the stale cached clippy-driver even with a healthy TMPDIR and restarts.
            recovered = subprocess.run(
                ['bash', str(ROOT / 'scripts/with-sccache.sh'), '--ensure-server', '--cwd', str(short_root)],
                env=real_env(), cwd=short_root, capture_output=True, text=True, check=False,
            )
            self.assertEqual(recovered.returncode, 0, recovered.stdout + recovered.stderr)
            self.assertIn('restarting sccache server', recovered.stderr)

            after = subprocess.run(
                [
                    real_sccache, toolchain_clippy,
                    '--crate-name', 'clippy_recovered', '--crate-type=lib',
                    '--emit=dep-info,metadata', str(src), '--out-dir', str(out_dir),
                ],
                env=real_env(), capture_output=True, text=True, check=False,
            )
            self.assertEqual(after.returncode, 0, after.stdout + after.stderr)
        finally:
            subprocess.run(
                [real_sccache, '--stop-server'],
                env=real_env(),
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=10,
                check=False,
            )
            short_temp.cleanup()


if __name__ == '__main__':
    unittest.main()
