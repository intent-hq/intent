"""Check parity between root Makefile Rust gates and packages/intentd/Makefile."""
from __future__ import annotations

import datetime
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from intentd_checkout import skip_unless_intentd  # noqa: E402
from make_fixture_env import fixture_env  # noqa: E402

# Targets in cross-repo transition between the root Makefile and
# packages/intentd/Makefile: target -> ISO backstop date (YYYY-MM-DD).
# Keep empty in steady state. When adding or removing a Rust gate in the root
# Makefile before the intentd submodule pin catches up, add a short-dated entry
# here so both this PR and auto-bump-submodules stay green, then delete it once
# the pin has landed (the check fails after the backstop date).
#
# Merged in intent-hq/intentd#4699 (2b167ae6ede6); waiting on
# auto/submodule-bump (#11928) to advance the packages/intentd pin past 7d7d9af.
PENDING_TRANSITION: dict[str, str] = {
    "check-changed": "2027-01-06",
    "clippy-postgres": "2027-01-06",
    "coverage-all": "2027-01-06",
    "coverage-e2e": "2027-01-06",
    "shear": "2027-01-06",
}

_VAR_ASSIGN_RE = re.compile(
    r"^(?:(?:export|override)\s+)*([A-Za-z_][A-Za-z0-9_]*)\s*(:=|::=|:::=|\?=|=|\+=)\s*(.*)$"
)
_RULE_RE = re.compile(r"^([A-Za-z0-9_-]+(?:[ \t]+[A-Za-z0-9_-]+)*)[ \t]*:(?![:=])(.*)$")
_TARGET_VAR_RE = re.compile(
    r"^\s*(?:(?:export|override|private|undefine)\b|[A-Za-z_][A-Za-z0-9_]*\s*(?::=|::=|:::=|\+=|\?=|=))"
)
_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

_GIT_ENV = {
    "GIT_AUTHOR_NAME": "test",
    "GIT_AUTHOR_EMAIL": "test@example.invalid",
    "GIT_COMMITTER_NAME": "test",
    "GIT_COMMITTER_EMAIL": "test@example.invalid",
    "GIT_CONFIG_GLOBAL": os.devnull,
    "GIT_CONFIG_NOSYSTEM": "1",
}


def _logical_lines(text: str) -> list[str]:
    logical: list[str] = []
    buf = ""
    for raw in text.splitlines():
        line = raw.lstrip() if buf else raw
        if line.endswith("\\"):
            buf += line[:-1].rstrip() + " "
        else:
            logical.append(buf + line)
            buf = ""
    if buf:
        logical.append(buf)
    return logical


def extract_make_var_words(makefile_text: str, var_name: str, *, label: str = "Makefile") -> list[str]:
    found = False
    words: list[str] = []
    for line in _logical_lines(makefile_text):
        if line.startswith("\t") or line.lstrip().startswith("#"):
            continue
        match = _VAR_ASSIGN_RE.match(line)
        if not match or match.group(1) != var_name:
            continue
        found = True
        op = match.group(2)
        rhs = match.group(3).split("#", 1)[0]
        if op != "+=":
            words = []
        words.extend(rhs.split())
    if not found:
        raise AssertionError(f"{var_name} assignment not found in {label}")
    if not words:
        raise AssertionError(f"{var_name} is empty in {label}")
    return words


def extract_make_targets(makefile_text: str) -> tuple[set[str], set[str]]:
    """Return (defined_targets, documented_targets) from explicit Make rules."""
    defined: set[str] = set()
    documented: set[str] = set()
    for line in _logical_lines(makefile_text):
        if line.startswith("\t") or line.lstrip().startswith("#"):
            continue
        match = _RULE_RE.match(line)
        if not match:
            continue
        rest = match.group(2)
        if _TARGET_VAR_RE.match(rest):
            continue
        names = match.group(1).split()
        defined.update(names)
        if "## " in rest:
            documented.update(names)
    return defined, documented


def extract_root_rust_gate_targets(root_makefile: str) -> set[str]:
    tree_gates = set(extract_make_var_words(root_makefile, "INTENTD_TREE_GATES", label="root Makefile"))
    compact_targets = set(extract_make_var_words(root_makefile, "COMPACT_TARGETS", label="root Makefile"))
    _defined, documented = extract_make_targets(root_makefile)
    gates = (tree_gates | compact_targets) & documented
    if not gates:
        raise AssertionError("no documented Rust gate targets found in root Makefile")
    return gates


def extract_forwarded_targets(intentd_makefile: str) -> list[str]:
    return extract_make_var_words(
        intentd_makefile, "FORWARDED_TARGETS", label="packages/intentd/Makefile"
    )


def assert_makefile_forwarder_parity(
    root_makefile: str,
    intentd_makefile: str,
    pending_transition: dict[str, str] | None = None,
    today: str | None = None,
) -> None:
    if pending_transition is None:
        pending_transition = PENDING_TRANSITION
    if today is None:
        today = datetime.date.today().isoformat()

    root_defined, _root_documented = extract_make_targets(root_makefile)
    expected_gates = extract_root_rust_gate_targets(root_makefile)
    forwarded = extract_forwarded_targets(intentd_makefile)
    intentd_local = extract_make_targets(intentd_makefile)[0] - {"forward-gates"}

    problems: list[str] = []

    seen: set[str] = set()
    duplicates: list[str] = []
    for target in forwarded:
        if target in seen and target not in duplicates:
            duplicates.append(target)
        seen.add(target)
    if duplicates:
        problems.append(
            f"duplicate target(s) in packages/intentd/Makefile FORWARDED_TARGETS: {', '.join(duplicates)}"
        )

    forwarded_set = set(forwarded)
    collisions = sorted(forwarded_set & intentd_local)
    if collisions:
        problems.append(
            "FORWARDED_TARGETS collides with local target(s) in packages/intentd/Makefile: "
            + ", ".join(collisions)
        )

    for target, until in sorted(pending_transition.items()):
        if not _ISO_DATE_RE.match(until):
            problems.append(
                f"PENDING_TRANSITION entry '{target}' has non-ISO date '{until}' (expected YYYY-MM-DD)"
            )
        elif today > until:
            problems.append(
                f"PENDING_TRANSITION entry '{target}' expired on {until}: "
                "update packages/intentd/Makefile FORWARDED_TARGETS and remove the entry"
            )
        if target not in root_defined and target not in forwarded_set:
            problems.append(
                f"PENDING_TRANSITION entry '{target}' appears in neither Makefile; remove it"
            )

    missing = sorted(expected_gates - forwarded_set - set(pending_transition))
    if missing:
        problems.append(
            "root Makefile Rust gate target(s) missing from packages/intentd/Makefile FORWARDED_TARGETS: "
            + ", ".join(missing)
        )

    stale = sorted(forwarded_set - root_defined - set(pending_transition))
    if stale:
        problems.append(
            "packages/intentd/Makefile FORWARDED_TARGETS lists target(s) not defined in root Makefile: "
            + ", ".join(stale)
        )

    if problems:
        raise AssertionError(
            "Rust gate Makefile forwarder parity drift between Makefile and packages/intentd/Makefile:\n  - "
            + "\n  - ".join(problems)
            + "\nFix: update FORWARDED_TARGETS in packages/intentd/Makefile (or add a dated "
            "PENDING_TRANSITION entry in scripts/test_intentd_makefile_forwarder.py while a "
            "submodule pin bump is in flight)."
        )


class MakefileForwarderParityTests(unittest.TestCase):
    SAMPLE_ROOT = """COMPACT_TARGETS := gate check check-changed clippy build-intentd test test-intentd
INTENTD_TREE_GATES := fmt shear clippy check-changed test-intentd test-changed

gate check check-changed clippy test test-intentd test-changed: export CARGO_TERM_PROGRESS_WHEN ?= never
.PHONY: gate check check-changed clippy fmt shear test test-intentd test-changed build-intentd update-method-goldens build

build: build-intentd ## Build Rust workspace
build-intentd:
\t@true
fmt: ## Format check
\t@true
shear: ## Unused deps
\t@true
clippy: ## Clippy
\t@true
check: fmt shear clippy ## Run checks
\t@true
check-changed: ## Check changed crates
\t@true
test: test-intentd ## Run tests
test-intentd:
\t@true
test-changed: ## Test changed crates
\t@true
gate: check ## Full gate
\t@true
update-method-goldens: ## Refresh method goldens
\t@true
"""

    SAMPLE_INTENTD = """MONOREPO_ROOT := ../..
FORWARDED_TARGETS := check check-changed test test-changed gate \\
\tupdate-method-goldens fmt shear clippy

.PHONY: help method-registries $(FORWARDED_TARGETS)

help:
\t@echo help

method-registries:
\t@true

$(FORWARDED_TARGETS): forward-gates
forward-gates:
\t$(MAKE) -C $(MONOREPO_ROOT) $(filter $(FORWARDED_TARGETS),$(MAKECMDGOALS))
"""

    def test_in_sync_makefiles_pass_and_exclude_internal_or_non_gate_targets(self):
        self.assertEqual(
            extract_root_rust_gate_targets(self.SAMPLE_ROOT),
            {"check", "check-changed", "clippy", "fmt", "gate", "shear", "test", "test-changed"},
        )
        assert_makefile_forwarder_parity(self.SAMPLE_ROOT, self.SAMPLE_INTENTD, {})

    def test_fails_when_root_rust_gate_is_missing_from_forwarder(self):
        missing_check_changed = self.SAMPLE_INTENTD.replace(" check-changed", "")
        with self.assertRaisesRegex(
            AssertionError,
            r"missing from packages/intentd/Makefile FORWARDED_TARGETS: check-changed",
        ):
            assert_makefile_forwarder_parity(self.SAMPLE_ROOT, missing_check_changed, {})

        root_with_new_gate = self.SAMPLE_ROOT.replace(
            "INTENTD_TREE_GATES := fmt", "INTENTD_TREE_GATES := fmt check-new"
        ) + "check-new: ## New Rust gate\n\t@true\n"
        with self.assertRaisesRegex(
            AssertionError,
            r"missing from packages/intentd/Makefile FORWARDED_TARGETS: check-new",
        ):
            assert_makefile_forwarder_parity(root_with_new_gate, self.SAMPLE_INTENTD, {})

    def test_fails_when_forwarded_target_no_longer_exists_in_root(self):
        stale_forwarder = self.SAMPLE_INTENTD.replace("clippy", "clippy removed-gate")
        with self.assertRaisesRegex(
            AssertionError,
            r"FORWARDED_TARGETS lists target\(s\) not defined in root Makefile: removed-gate",
        ):
            assert_makefile_forwarder_parity(self.SAMPLE_ROOT, stale_forwarder, {})

        # Leaving a removed target only in .PHONY or target-specific export must not hide it.
        root_only_phony = (
            self.SAMPLE_ROOT
            + ".PHONY: ghost-gate\nghost-gate: export FOO := 1\n"
        )
        ghost_forwarder = self.SAMPLE_INTENTD.replace("clippy", "clippy ghost-gate")
        with self.assertRaisesRegex(
            AssertionError,
            r"FORWARDED_TARGETS lists target\(s\) not defined in root Makefile: ghost-gate",
        ):
            assert_makefile_forwarder_parity(root_only_phony, ghost_forwarder, {})

    def test_fails_on_duplicate_or_local_target_collision(self):
        dup_forwarder = self.SAMPLE_INTENTD.replace("clippy", "clippy check")
        with self.assertRaisesRegex(AssertionError, r"duplicate target\(s\).*check"):
            assert_makefile_forwarder_parity(self.SAMPLE_ROOT, dup_forwarder, {})

        colliding_forwarder = self.SAMPLE_INTENTD.replace("clippy", "clippy method-registries")
        root_with_method_registries = self.SAMPLE_ROOT + "method-registries: ## Method registries\n\t@true\n"
        with self.assertRaisesRegex(AssertionError, r"collides with local target\(s\).*method-registries"):
            assert_makefile_forwarder_parity(root_with_method_registries, colliding_forwarder, {})

    def test_missing_required_variables_fail_loudly(self):
        with self.assertRaisesRegex(AssertionError, r"FORWARDED_TARGETS assignment not found"):
            assert_makefile_forwarder_parity(self.SAMPLE_ROOT, "help:\n\t@true\n", {})
        with self.assertRaisesRegex(AssertionError, r"INTENTD_TREE_GATES assignment not found"):
            assert_makefile_forwarder_parity(
                self.SAMPLE_ROOT.replace("INTENTD_TREE_GATES", "OTHER_GATES"),
                self.SAMPLE_INTENTD,
                {},
            )
        with self.assertRaisesRegex(AssertionError, r"COMPACT_TARGETS assignment not found"):
            assert_makefile_forwarder_parity(
                self.SAMPLE_ROOT.replace("COMPACT_TARGETS", "OTHER_COMPACT"),
                self.SAMPLE_INTENTD,
                {},
            )

    def test_pending_transition_bridges_cross_repo_rollout_until_expiry(self):
        missing_check_changed = self.SAMPLE_INTENTD.replace(" check-changed", "")
        pending = {"check-changed": "2027-01-31"}
        # Before expiry: allowed while missing AND once both sides agree (so auto-bump stays green).
        assert_makefile_forwarder_parity(
            self.SAMPLE_ROOT, missing_check_changed, pending, today="2027-01-15"
        )
        assert_makefile_forwarder_parity(
            self.SAMPLE_ROOT, self.SAMPLE_INTENTD, pending, today="2027-01-31"
        )
        # After expiry: fails even when both Makefiles agree.
        with self.assertRaisesRegex(AssertionError, r"PENDING_TRANSITION entry 'check-changed' expired on 2027-01-31"):
            assert_makefile_forwarder_parity(
                self.SAMPLE_ROOT, self.SAMPLE_INTENTD, pending, today="2027-02-01"
            )
        # Unused target in neither Makefile fails immediately.
        with self.assertRaisesRegex(AssertionError, r"PENDING_TRANSITION entry 'nonexistent' appears in neither"):
            assert_makefile_forwarder_parity(
                self.SAMPLE_ROOT, self.SAMPLE_INTENTD, {"nonexistent": "2027-01-31"}, today="2027-01-15"
            )


@skip_unless_intentd("Makefile", "initialize intentd to verify Makefile forwarder parity")
class RealIntentdMakefileForwarderTests(unittest.TestCase):
    def test_intentd_makefile_forwards_every_root_rust_gate(self):
        assert_makefile_forwarder_parity(
            (ROOT / "Makefile").read_text(),
            (ROOT / "packages" / "intentd" / "Makefile").read_text(),
        )

    def test_check_changed_forwards_from_intentd_directory(self):
        intentd_makefile = (ROOT / "packages" / "intentd" / "Makefile").read_text()
        until = PENDING_TRANSITION.get("check-changed")
        if (
            "check-changed" not in extract_forwarded_targets(intentd_makefile)
            and until is not None
            and datetime.date.today().isoformat() <= until
        ):
            self.skipTest(
                "pinned packages/intentd predates intentd#4699 (tracked by PENDING_TRANSITION until "
                f"{until})"
            )
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(os.path.realpath(tmp))
            root = base / "mono"
            intentd = root / "packages" / "intentd"
            (root / "scripts").mkdir(parents=True)
            (intentd / "scripts").mkdir(parents=True)
            (intentd / "crates" / "sample-crate" / "src").mkdir(parents=True)

            shutil.copy(ROOT / "Makefile", root / "Makefile")
            shutil.copy(ROOT / "packages" / "intentd" / "Makefile", intentd / "Makefile")
            for name in (
                "check_changed.py",
                "gate_storage.py",
                "intentd_tree_preflight.py",
                "resumable_nextest.py",
                "shared_build_dir.py",
            ):
                shutil.copy(ROOT / "scripts" / name, root / "scripts" / name)
            shutil.copytree(
                ROOT / "scripts" / "_vendor",
                root / "scripts" / "_vendor",
                ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
            )
            (root / ".gitmodules").write_text(
                '[submodule "packages/intentd"]\n\tpath = packages/intentd\n'
                "\turl = https://github.com/intent-hq/intentd\n"
            )
            edges = intentd / "scripts" / "changed-tests.sh"
            edges.write_text("#!/usr/bin/env bash\nexit 0\n")
            edges.chmod(0o755)
            (intentd / "Cargo.toml").write_text('[workspace]\nmembers = ["crates/*"]\n')
            (intentd / "crates" / "sample-crate" / "Cargo.toml").write_text(
                '[package]\nname = "sample-crate"\n'
            )
            (intentd / "crates" / "sample-crate" / "src" / "lib.rs").write_text("pub fn v() {}\n")

            bin_dir = base / "bin"
            bin_dir.mkdir()
            cargo_log = base / "cargo.log"
            cargo = bin_dir / "cargo"
            cargo.write_text(f'#!/usr/bin/env bash\nprintf "%s\\n" "$*" >> "{cargo_log}"\n')
            cargo.chmod(0o755)

            env = fixture_env(**_GIT_ENV)

            def git(repo: Path, *args: str) -> None:
                subprocess.run(
                    ["git", "-C", str(repo), *args],
                    env=env,
                    text=True,
                    capture_output=True,
                    check=True,
                )

            git(intentd, "init", "-q", "-b", "main")
            git(intentd, "add", "-A")
            git(intentd, "commit", "-q", "-m", "base")
            git(intentd, "update-ref", "refs/remotes/origin/main", "HEAD")

            git(root, "init", "-q", "-b", "main")
            git(root, "-c", "advice.addEmbeddedRepo=false", "add", "-A")
            git(root, "commit", "-q", "-m", "pin")

            (intentd / "crates" / "sample-crate" / "src" / "lib.rs").write_text(
                "pub fn v() -> i32 { 1 }\n"
            )

            run = subprocess.run(
                [
                    "make",
                    "--no-print-directory",
                    "-C",
                    str(intentd),
                    "check-changed",
                    "DRY_RUN=1",
                    "BASE=origin/main",
                    f"CARGO_BIN_DIR={bin_dir}",
                    "RUSTUP_CARGO=",
                ],
                env=env,
                text=True,
                capture_output=True,
                timeout=60,
            )
            self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
            self.assertIn("[check-changed] changed crates: sample-crate", run.stdout)
            self.assertIn("cargo clippy --no-deps -p sample-crate", run.stdout)
            self.assertFalse(cargo_log.exists(), "DRY_RUN=1 must not invoke cargo")


if __name__ == "__main__":
    unittest.main()
