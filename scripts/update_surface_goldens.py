#!/usr/bin/env python3
"""Refresh ws.* help-text goldens, ceilings, and budgets (`make update-surface-goldens`).

Runs the session-surface goldens, context-budget ceilings, condensed/compact
description budgets, and bound-method/index consistency tests through
`make test-select` with INTENTD_UPDATE_GOLDENS=1 against a throwaway
GATE_CACHE_DIR (so update-mode passes never write resume credits to the shared
cache), then reruns the exact same selection in plain mode (no update env) to
compile and verify every check — including rustfmt layout tests that skip
under INTENTD_UPDATE_GOLDENS=1 — and prints each changed file with its
golden/ceiling/budget deltas for PR review.

MAKE and INTENTD_DIR override the make command and intentd checkout path
(tests use a stub make and temporary checkout).
"""
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_INTENTD = "packages/intentd"

SESSION_GOLDENS_REL = "crates/intent-services/src/session_surface_goldens.rs"
CONTEXT_BUDGET_REL = "crates/intent-services/src/context_budget.rs"
TOOLS_REL = "crates/intent-acp/src/mcp_server/tools.rs"
TRACKED_FILES = (SESSION_GOLDENS_REL, CONTEXT_BUDGET_REL, TOOLS_REL)

UPDATE_VARS = ("INTENTD_UPDATE_GOLDENS",)

SURFACE_FILTERSET = (
    "(binary_id(=intent-services) & (test(/^session_surface_goldens::/) | test(/^context_budget::/)))"
    " | (binary_id(=intent-acp) & ("
    "test(=mcp_server::tools::tests::condensed_description_size_budget)"
    " | test(=mcp_server::tools::tests::compact_description_fits_within_truncation_budget)"
    " | test(=mcp_server::tools::tests::description_only_names_bound_methods)"
    " | test(=mcp_server::tools::tests::every_bound_method_is_documented)"
    " | test(=mcp_server::tools::tests::namespace_index_matches_documented_surface)"
    "))"
)

_CEILING_ROW_RE = re.compile(r'\(\s*"([^"]+)"\s*,\s*([0-9_]+)\s*,\s*([0-9_]+)\s*\)')


def _format_int(value):
    return f"{value:_}"


def _format_delta(delta):
    sign = "+" if delta >= 0 else "-"
    return f"{sign}{abs(delta):_}"


def _extract_table_block(text, name):
    marker = f"const {name}:"
    start = text.find(marker)
    if start < 0:
        return None
    end = text.find("];", start)
    if end < 0:
        return None
    return text[start:end + 2]


def _parse_ceiling_table(text, name):
    block = _extract_table_block(text, name)
    if block is None:
        return {}
    rows = {}
    for provider, top, sub in _CEILING_ROW_RE.findall(block):
        rows[provider] = (int(top.replace("_", "")), int(sub.replace("_", "")))
    return rows


def _parse_usize_const(text, name):
    match = re.search(rf"const\s+{re.escape(name)}\s*:\s*usize\s*=\s*([0-9_]+)\s*;", text)
    if not match:
        return None
    return int(match.group(1).replace("_", ""))


def _summarize_ceiling_delta(name, before_text, after_text):
    before = _parse_ceiling_table(before_text, name)
    after = _parse_ceiling_table(after_text, name)
    if before == after:
        return None
    added = [p for p in after if p not in before]
    top_deltas = []
    sub_deltas = []
    changed_count = 0
    for provider, (after_top, after_sub) in after.items():
        if provider not in before:
            continue
        before_top, before_sub = before[provider]
        if (before_top, before_sub) != (after_top, after_sub):
            changed_count += 1
            top_deltas.append(after_top - before_top)
            sub_deltas.append(after_sub - before_sub)
    parts = []
    if changed_count:
        def fmt_range(deltas):
            lo, hi = min(deltas), max(deltas)
            return _format_delta(lo) if lo == hi else f"{_format_delta(lo)}..{_format_delta(hi)}"

        unit = "provider" if changed_count == 1 else "providers"
        parts.append(f"top {fmt_range(top_deltas)}, sub {fmt_range(sub_deltas)} ({changed_count} {unit})")
    if added:
        parts.append(f"added {', '.join(added)}")
    detail = "; ".join(parts) if parts else "updated"
    return f"{name}: {detail}"


def _summarize_file_change(rel, before_text, after_text):
    notes = []
    if rel == SESSION_GOLDENS_REL:
        for table in ("FROZEN_SURFACES", "V3_10_WORKSPACE_API"):
            if _extract_table_block(before_text, table) != _extract_table_block(after_text, table):
                notes.append(table)
    elif rel == CONTEXT_BUDGET_REL:
        for table in ("CLEAN_CEILING", "REALISTIC_INJECTED_RULES_CEILING"):
            summary = _summarize_ceiling_delta(table, before_text, after_text)
            if summary:
                notes.append(summary)
    elif rel == TOOLS_REL:
        for const_name in ("CONDENSED_DESCRIPTION_BUDGET", "DESKTOP_SIGNATURES_ALLOWANCE"):
            before_val = _parse_usize_const(before_text, const_name)
            after_val = _parse_usize_const(after_text, const_name)
            if before_val is not None and after_val is not None and before_val != after_val:
                delta = _format_delta(after_val - before_val)
                notes.append(
                    f"{const_name}: {_format_int(before_val)} -> {_format_int(after_val)} ({delta} bytes)"
                )
    return "; ".join(notes)


def _snapshot(intentd_root):
    out = {}
    for rel in TRACKED_FILES:
        path = intentd_root / rel
        out[rel] = path.read_text(encoding="utf-8") if path.exists() else None
    return out


def test_select(root, cache_dir=None, **env):
    make = os.environ.get("MAKE", "make")
    command = [
        make, "--no-print-directory", "-C", str(root), "test-select",
        "RESUME=0", "NO_FAIL_FAST=1", "LINTS=0", f"E={SURFACE_FILTERSET}",
    ]
    if cache_dir is not None:
        command.append(f"GATE_CACHE_DIR={cache_dir}")
    base = {k: v for k, v in os.environ.items() if k not in UPDATE_VARS}
    return subprocess.run(command, env={**base, **env}, check=False).returncode


def main(root=ROOT, intentd_dir=None):
    rel_intentd = intentd_dir if intentd_dir is not None else (os.environ.get("INTENTD_DIR") or DEFAULT_INTENTD)
    intentd_path = Path(rel_intentd)
    intentd_root = intentd_path if intentd_path.is_absolute() else (Path(root) / intentd_path)
    display_prefix = str(intentd_path).rstrip("/")

    before = _snapshot(intentd_root)
    print(
        "[update-surface-goldens] refreshing surface goldens, ceilings, and budgets with INTENTD_UPDATE_GOLDENS=1",
        flush=True,
    )
    with tempfile.TemporaryDirectory(prefix="update-surface-goldens-cache-") as scratch_cache:
        code = test_select(root, cache_dir=scratch_cache, INTENTD_UPDATE_GOLDENS="1")
    if code != 0:
        print("[update-surface-goldens] failed: fix the error above and rerun", file=sys.stderr)
        return code

    after = _snapshot(intentd_root)
    changed = [rel for rel in TRACKED_FILES if before[rel] != after[rel]]

    print("[update-surface-goldens] verifying surface goldens, budgets, layout, and bound-method checks in normal mode", flush=True)
    code = test_select(root)
    if code != 0:
        print(
            "[update-surface-goldens] verification failed after refresh: fix the error above and rerun",
            file=sys.stderr,
        )
        return code

    if not changed:
        print("[update-surface-goldens] no surface golden, ceiling, or budget changed; all surface checks passed")
        return 0

    print("[update-surface-goldens] refreshed and verified; changed files (review each diff):")
    for rel in changed:
        detail = _summarize_file_change(rel, before[rel] or "", after[rel] or "")
        suffix = f" ({detail})" if detail else ""
        print(f"  {display_prefix}/{rel}{suffix}")
    print(
        "[update-surface-goldens] next: review the deltas above, record why any raised ceiling or budget "
        "grew in its comment/PR body, and confirm the edit is an additive bound command "
        "(wording/behavior changes to existing commands need `make new-harness-version`)."
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
