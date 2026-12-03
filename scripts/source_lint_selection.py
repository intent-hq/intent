#!/usr/bin/env python3
"""Print the source lints `make test-select` runs after E, as one filterset.

    source_lint_selection.py --label L --intentd-dir DIR --base REF

The crates/*/tests/*_lint.rs targets scan other crates' source, and CI's check
job runs every one, but a filtered run skipped them: intentd#4018 failed CI
twice on lints after a passing `make test-select`. intentd's
`changed-tests.sh --print-lints` lists them when the intentd branch (committed,
staged, unstaged or untracked work since merge-base(HEAD, REF)) changes
crates/, the same selection `make test-changed` adds. This prints them on
stdout as one nextest filterset (nothing when there are none) and one note on
stderr. It always exits 0: when the list cannot be made, the note says so and
E runs alone.
"""
import argparse
import os
import subprocess
import sys


def lint_filterset(listing):
    """`binary_id(=<crate>::<target>)` terms ORed, from "<crate>\\t<target>" lines."""
    terms = []
    for line in listing.splitlines():
        crate, _, target = line.partition("\t")
        if crate and target:
            terms.append(f"binary_id(={crate}::{target})")
    return " | ".join(terms), len(terms)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--label", required=True)
    parser.add_argument("--intentd-dir", required=True)
    parser.add_argument("--base", required=True)
    args = parser.parse_args()
    script = os.path.join(args.intentd_dir, "scripts", "changed-tests.sh")
    try:
        run = subprocess.run(["bash", script, "--print-lints", "--base", args.base],
                             capture_output=True, text=True, timeout=120, stdin=subprocess.DEVNULL)
        failure = None if run.returncode == 0 else f"exited {run.returncode}"
        detail = run.stderr.strip().splitlines()[-1:] if run.returncode else []
    except (OSError, subprocess.SubprocessError) as error:
        failure, detail = "could not run", [str(error)]
    if failure:
        reason = f"changed-tests.sh --print-lints {failure}" + (f": {detail[0]}" if detail else "")
        print(f"[{args.label}] could not list the source lints ({reason}); E runs alone, "
              "so run make test-changed before pushing", file=sys.stderr)
        return 0
    filterset, count = lint_filterset(run.stdout)
    if count:
        lints = "source lint" if count == 1 else f"{count} source lints"
        print(f"[{args.label}] crates/ changed vs {args.base}: the {lints} (*_lint) "
              "run after E, as in CI; LINTS=0 skips them", file=sys.stderr)
        print(filterset)
    return 0


if __name__ == "__main__":
    sys.exit(main())
