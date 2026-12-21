#!/usr/bin/env python3
"""Refresh every snapshot a new daemon method touches (`make update-method-goldens`).

Reruns the intent-transport method snapshot tests (the eight goldens a new
router method lands in; intentd's `make method-registries` lists the hand-kept
tables to fill first) through `make test-select` with INTENTD_UPDATE_GOLDENS=1,
then checks the client.hello capabilities test
on its own. Only when that check fails does it rerun the test with
UPDATE_HELLO_CAPABILITIES=1, which rewrites the canonical docs/protocol fixture
from the daemon (dropping capabilities documented ahead of it). Then it prints
the snapshot files that changed, for review.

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
    f"{GOLDENS}/method_access.txt",
    f"{GOLDENS}/cloud_tenant_methods.txt",
    f"{GOLDENS}/replica_methods.txt",
    f"{GOLDENS}/replica_resource_classes.txt",
    f"{GOLDENS}/replica_forward_deadlines.txt",
    HELLO_CANONICAL,
)
UPDATE_VARS = ("INTENTD_UPDATE_GOLDENS", "UPDATE_HELLO_CAPABILITIES")
HELLO_TEST = "client::hello_capabilities_fixture::hello_capabilities_match_the_protocol_fixture"
GOLDEN_TESTS = (
    "catalog::tests::method_catalog_matches_golden",
    "agent_rpc::tests::agent_rpc_classes_match_golden",
    "catalog::node_mode_tests::node_mode_refused_remainder_matches_golden",
    "catalog::tests::method_access_matches_golden",
    "catalog::cloud_tenant_tests::cloud_tenant_classes_match_golden",
    "replica_gate::tests::every_method_has_a_replica_decision",
    "replica_resource::tests::every_refused_method_has_a_resource_class_and_extractor",
    "forward_deadline::tests::every_forwarded_method_has_a_deadline",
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
               "RESUME=0", "NO_FAIL_FAST=1", "LINTS=0", f"E={filterset(tests)}"]
    base = {k: v for k, v in os.environ.items() if k not in UPDATE_VARS}
    return subprocess.run(command, env={**base, **env}, check=False).returncode


def main(root=ROOT):
    before = digests(root)
    print("[update-method-goldens] rerunning the method snapshot tests with INTENTD_UPDATE_GOLDENS=1", flush=True)
    code = test_select(root, GOLDEN_TESTS, INTENTD_UPDATE_GOLDENS="1")
    if code == 0:
        print("[update-method-goldens] checking the client.hello capabilities against intentd's copy", flush=True)
        if test_select(root, (HELLO_TEST,)) != 0:
            print("[update-method-goldens] the daemon announces capabilities the copy lacks: "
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
