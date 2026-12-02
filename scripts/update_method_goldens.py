#!/usr/bin/env python3
"""Refresh every snapshot a new daemon method touches (`make update-method-goldens`).

Reruns the intent-transport method snapshot tests through `make test-select`
with INTENTD_UPDATE_GOLDENS=1. When the client.hello capabilities differ from
intentd's fixture copy, it reruns that test with UPDATE_HELLO_CAPABILITIES=1 to
rewrite the canonical docs/protocol fixture. Then it prints the snapshot files
that changed, for review.

MAKE overrides the make command (tests use a stub).
"""
import hashlib
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
INTENTD = "packages/intentd"
GOLDENS = f"{INTENTD}/crates/intent-transport/tests/goldens"
HELLO_CANONICAL = "docs/protocol/fixtures/hello/capabilities.json"
SNAPSHOTS = (
    f"{GOLDENS}/method_catalog.txt",
    f"{GOLDENS}/agent_rpc_classes.txt",
    f"{GOLDENS}/node_mode_refused.txt",
    HELLO_CANONICAL,
)
HELLO_TEST = "client::hello_capabilities_fixture::hello_capabilities_match_the_protocol_fixture"
GOLDEN_TESTS = (
    "catalog::tests::method_catalog_matches_golden",
    "agent_rpc::tests::agent_rpc_classes_match_golden",
    "catalog::node_mode_tests::node_mode_refused_remainder_matches_golden",
    HELLO_TEST,
)


def filterset(tests):
    return "package(intent-transport) & (" + " | ".join(f"test(={t})" for t in tests) + ")"


def digests(root):
    out = {}
    for rel in SNAPSHOTS:
        path = root / rel
        out[rel] = hashlib.sha256(path.read_bytes()).hexdigest() if path.exists() else None
    return out


def test_select(root, tests, **env):
    make = os.environ.get("MAKE", "make")
    command = [make, "--no-print-directory", "-C", str(root), "test-select",
               "RESUME=0", "NO_FAIL_FAST=1", f"E={filterset(tests)}"]
    return subprocess.run(command, env={**os.environ, **env}, check=False).returncode


def main(root=ROOT):
    before = digests(root)
    print("[update-method-goldens] rerunning the method snapshot tests with INTENTD_UPDATE_GOLDENS=1", flush=True)
    if test_select(root, GOLDEN_TESTS, INTENTD_UPDATE_GOLDENS="1") != 0:
        print("[update-method-goldens] the run failed; if only the client.hello capabilities differ, "
              f"rewriting {HELLO_CANONICAL} with UPDATE_HELLO_CAPABILITIES=1", flush=True)
        code = test_select(root, (HELLO_TEST,), UPDATE_HELLO_CAPABILITIES="1")
        if code != 0:
            print("[update-method-goldens] failed: fix the error above and rerun", file=sys.stderr)
            return code
    after = digests(root)
    changed = [rel for rel in SNAPSHOTS if before[rel] != after[rel]]
    if not changed:
        print("[update-method-goldens] no snapshot changed")
        return 0
    print("[update-method-goldens] changed snapshots (review each diff):")
    for rel in changed:
        print(f"  {rel}")
    if HELLO_CANONICAL in changed:
        print(f"[update-method-goldens] next: check the {HELLO_CANONICAL} diff keeps the capabilities "
              "other pending PRs documented (docs lead), land it in an intent PR, then from the merged "
              "commit run: node scripts/hello-capabilities-contract.mjs export --source-root . "
              f"--source-commit <merged sha> --component intentd --component-root {INTENTD}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
