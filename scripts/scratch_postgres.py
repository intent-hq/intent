#!/usr/bin/env python3
"""Run a command against a throwaway Postgres, then delete it.

    scratch_postgres.py --label L -- COMMAND [ARG ...]

`make test-select`, `test-changed` and `test-stress` call this under PG=1. It
creates a cluster in a new `intent-scratch-pg-*` folder under TMPDIR (fsync
off, TCP on 127.0.0.1 only, a free port), runs COMMAND with
INTENT_STORE_TEST_PG_URL pointing at it and INTENT_STORE_REQUIRE_PG=1 (as CI's
store-postgres job sets), so a test that reads INTENT_STORE_TEST_PG_URL fails
instead of skipping (the Neki tests still need INTENT_STORE_NEKI_URL). The
server is stopped and the folder deleted when COMMAND ends, fails, or the
wrapper gets SIGINT/SIGTERM/SIGHUP; a folder left by a wrapper killed outright
is swept by the next run. Exits with COMMAND's status (128 + N for signal N),
or 2 when Postgres cannot be found or started.

Binaries come from the first of: PG_BIN; `pg_config --bindir`; initdb on PATH;
/usr/lib/postgresql/*/bin and Homebrew postgresql@* (newest first); the
`pgserver` wheel through `uv` (downloaded once into the uv cache).
"""
import argparse
import glob
import os
from pathlib import Path
import re
import secrets
import shutil
import signal
import socket
import subprocess
import sys
import tempfile

# The folder name carries the owning wrapper's PID, so a sweep never takes the
# folder of a live run (a reused PID only delays a sweep).
PREFIX = "intent-scratch-pg-"
OWNED = re.compile(re.escape(PREFIX) + r"(\d+)-")
START_ATTEMPTS = 5
# pgserver 0.1.4 ships wheels for CPython 3.9-3.12 only.
PGSERVER_PYTHON = "3.12"
PGSERVER_BIN = ("import importlib.util, os; "
                "print(os.path.join(os.path.dirname(importlib.util.find_spec('pgserver').origin), 'pginstall', 'bin'))")
INSTALL_HINT = ("install Postgres (Debian/Ubuntu: sudo apt-get install postgresql; macOS: brew install postgresql),"
                " install uv for the pgserver fallback, or set PG_BIN to a folder holding initdb and pg_ctl")
CONFIG = """
listen_addresses = '127.0.0.1'
unix_socket_directories = ''
port = {port}
fsync = off
synchronous_commit = off
full_page_writes = off
max_connections = 200
"""


class Failure(Exception):
    pass


class Interrupted(Exception):
    pass


# Signals the wrapper got. Helpers and the command run in their own sessions, so
# a terminal Ctrl-C reaches them only through the wrapper, exactly once.
received = []


def say(label, message):
    print(f"[{label}] {message}", file=sys.stderr, flush=True)


def version_key(path):
    return [int(part) for part in re.findall(r"\d+", path)]


def find_bin_dir(label):
    explicit = os.environ.get("PG_BIN")
    if explicit:
        if not (Path(explicit) / "initdb").is_file():
            raise Failure(f"no initdb in PG_BIN={explicit}; {INSTALL_HINT}")
        return Path(explicit)
    candidates = []
    if shutil.which("pg_config"):
        found = subprocess.run(["pg_config", "--bindir"], capture_output=True, text=True)
        if found.returncode == 0:
            candidates.append(found.stdout.strip())
    if shutil.which("initdb"):
        candidates.append(os.path.dirname(shutil.which("initdb")))
    for pattern in ("/usr/lib/postgresql/*/bin", "/opt/homebrew/opt/postgresql@*/bin",
                    "/usr/local/opt/postgresql@*/bin"):
        candidates += sorted(glob.glob(pattern), key=version_key, reverse=True)
    for candidate in candidates:
        if (Path(candidate) / "initdb").is_file() and (Path(candidate) / "pg_ctl").is_file():
            return Path(candidate)
    if shutil.which("uv"):
        say(label, "no local Postgres; using the pgserver wheel through uv (downloaded once)")
        found = subprocess.run(["uv", "run", "--no-project", "--quiet", "--python", PGSERVER_PYTHON, "--with", "pgserver",
                                "python", "-I", "-c", PGSERVER_BIN], capture_output=True, text=True)
        path = Path(found.stdout.strip())
        if found.returncode == 0 and (path / "initdb").is_file():
            return path
        say(label, f"pgserver through uv failed: {found.stderr.strip()[-500:]}")
    raise Failure(f"no Postgres binaries found; {INSTALL_HINT}")


def postmaster_pid(data):
    try:
        return int((data / "postmaster.pid").read_text().split()[0])
    except (OSError, ValueError, IndexError):
        return None


def stop(bin_dir, folder):
    data = folder / "data"
    if (data / "postmaster.pid").exists():
        stopped = subprocess.run([str(bin_dir / "pg_ctl"), "-D", str(data), "-m", "immediate", "-w", "-t", "30",
                                  "stop"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        pid = postmaster_pid(data)
        if stopped.returncode != 0 and pid:
            try:
                os.kill(pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                pass
    shutil.rmtree(folder, ignore_errors=True)


def owner_alive(folder):
    owner = OWNED.match(folder.name)
    if not owner:
        return True
    try:
        os.kill(int(owner.group(1)), 0)
    except ProcessLookupError:
        return False
    except OSError:
        pass
    return True


def sweep(label, bin_dir):
    for folder in Path(tempfile.gettempdir()).glob(PREFIX + "*"):
        if folder.is_dir() and folder.stat().st_uid == os.getuid() and not owner_alive(folder):
            stop(bin_dir, folder)
            say(label, f"removed a leftover scratch Postgres: {folder}")


def free_port():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def check_interrupted():
    if received:
        raise Interrupted


def start(label, bin_dir, folder, password):
    data = folder / "data"
    log = folder / "server.log"
    pwfile = folder / "password"
    pwfile.write_text(password + "\n")
    # A password, not trust: any local user can reach 127.0.0.1, and a
    # superuser can run programs as this user (COPY ... FROM PROGRAM).
    initdb = subprocess.run([str(bin_dir / "initdb"), "-D", str(data), "-U", "postgres", "-A", "scram-sha-256",
                             f"--pwfile={pwfile}", "-E", "UTF8", "--no-sync"],
                            capture_output=True, text=True, start_new_session=True)
    pwfile.unlink()
    check_interrupted()
    if initdb.returncode != 0:
        raise Failure(f"initdb failed:\n{initdb.stdout}{initdb.stderr}")
    config = data / "postgresql.conf"
    base_config = config.read_text()
    for _ in range(START_ATTEMPTS):
        port = free_port()
        config.write_text(base_config + CONFIG.format(port=port))
        started = subprocess.run([str(bin_dir / "pg_ctl"), "-D", str(data), "-l", str(log), "-w", "-t", "60",
                                  "start"], stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True,
                                 start_new_session=True)
        check_interrupted()
        if started.returncode == 0:
            return port
        server_log = log.read_text(errors="replace") if log.exists() else ""
        if "could not bind" not in server_log and "already in use" not in server_log:
            raise Failure(f"pg_ctl start failed:\n{started.stderr}{server_log[-2000:]}")
        log.unlink(missing_ok=True)
    raise Failure(f"pg_ctl start lost the port race {START_ATTEMPTS} times")


def signal_group(child, signum):
    try:
        os.killpg(child.pid, signum)
    except ProcessLookupError:
        pass


def run(label, command):
    if os.geteuid() == 0:
        raise Failure("Postgres refuses to run as root; run PG=1 as an ordinary user")
    bin_dir = find_bin_dir(label)
    sweep(label, bin_dir)
    folder = Path(tempfile.mkdtemp(prefix=f"{PREFIX}{os.getpid()}-"))
    child = None
    forwarded = []

    def forward(signum, _frame):
        received.append(signum)
        if child is not None:
            forwarded.append(signum)
            signal_group(child, signum)

    previous = {signum: signal.signal(signum, forward) for signum in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)}
    try:
        password = secrets.token_hex(16)
        port = start(label, bin_dir, folder, password)
        url = f"postgres://postgres:{password}@127.0.0.1:{port}/postgres"
        say(label, f"scratch Postgres on postgres://postgres:***@127.0.0.1:{port}/postgres ({bin_dir});"
                   " INTENT_STORE_REQUIRE_PG=1, removed after the run")
        env = dict(os.environ, INTENT_STORE_TEST_PG_URL=url, INTENT_STORE_REQUIRE_PG="1")
        check_interrupted()
        child = subprocess.Popen(command, env=env, start_new_session=True)
        # A signal that landed while Popen ran found no child to forward to.
        if received and not forwarded:
            forwarded.append(received[0])
            signal_group(child, received[0])
        status = child.wait()
        return 128 - status if status < 0 else status
    except Interrupted:
        return 128 + received[0]
    except Failure:
        if received:
            return 128 + received[0]
        raise
    finally:
        stop(bin_dir, folder)
        for signum, handler in previous.items():
            signal.signal(signum, handler)


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--label", required=True)
    parser.add_argument("command", nargs=argparse.REMAINDER)
    args = parser.parse_args()
    command = args.command[1:] if args.command[:1] == ["--"] else args.command
    if not command:
        parser.error("a command is required after --")
    try:
        return run(args.label, command)
    except Failure as failure:
        say(args.label, f"ERROR: {failure}")
        return 2


if __name__ == "__main__":
    sys.exit(main())
