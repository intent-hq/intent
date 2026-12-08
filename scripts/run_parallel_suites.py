#!/usr/bin/env python3
"""Run independent CI suite commands concurrently with grouped output.

Reads one shell command per line from stdin (ignoring blank lines and `#`
comments), executes them in a bounded worker pool via `bash -e -c`, prints
each suite's buffered output atomically as it completes, and exits non-zero
if any suite fails (or if no commands were provided).
"""
from concurrent.futures import ThreadPoolExecutor, as_completed
import argparse
import os
import subprocess
import sys
import threading
import time


def parse_commands(text):
    commands = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        commands.append(line)
    return commands


def default_jobs():
    env_val = os.environ.get("PARALLEL_SUITES_JOBS", "").strip()
    if env_val:
        try:
            parsed = int(env_val)
            if parsed >= 1:
                return parsed
        except ValueError:
            pass
    return max(2, min(8, os.cpu_count() or 4))


def run_one(command, cwd=None, env=None):
    start = time.monotonic()
    result = subprocess.run(
        ["bash", "-e", "-c", command],
        cwd=cwd,
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    elapsed = time.monotonic() - start
    return command, result.returncode, elapsed, result.stdout


def run_commands(commands, jobs=None, cwd=None, env=None, out=None, err=None):
    out = sys.stdout if out is None else out
    err = sys.stderr if err is None else err
    if not commands:
        print("run-parallel-suites: no commands provided on stdin", file=err)
        return 2
    workers = max(1, min(len(commands), jobs if jobs is not None else default_jobs()))
    print(f"run-parallel-suites: running {len(commands)} suite(s) with {workers} worker(s)", file=out, flush=True)
    lock = threading.Lock()
    failed = []
    started = time.monotonic()

    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = [pool.submit(run_one, cmd, cwd, env) for cmd in commands]
        for future in as_completed(futures):
            cmd, code, elapsed, output = future.result()
            tag = "ok" if code == 0 else f"FAIL exit={code}"
            with lock:
                print(f"== [{tag} {elapsed:.1f}s] {cmd}", file=out, flush=True)
                if output:
                    if not output.endswith("\n"):
                        output += "\n"
                    out.write(output)
                    out.flush()
            if code != 0:
                failed.append((cmd, code, elapsed))

    total = time.monotonic() - started
    if failed:
        print(f"run-parallel-suites: {len(failed)}/{len(commands)} suite(s) FAILED in {total:.1f}s:", file=err)
        for cmd, code, elapsed in failed:
            print(f"  - [exit={code} {elapsed:.1f}s] {cmd}", file=err)
        return 1
    print(f"run-parallel-suites: all {len(commands)} suite(s) passed in {total:.1f}s", file=out, flush=True)
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description="Run independent shell/Python suites in parallel.")
    parser.add_argument("--jobs", "-j", type=int, default=None, help="Max concurrent workers (default: PARALLEL_SUITES_JOBS or min(8, cpus))")
    args = parser.parse_args(argv)
    commands = parse_commands(sys.stdin.read())
    return run_commands(commands, jobs=args.jobs)


if __name__ == "__main__":
    sys.exit(main())
