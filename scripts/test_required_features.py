#!/usr/bin/env python3
"""Unit and contract tests for scripts/required_features.py."""

import importlib.util
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

spec = importlib.util.spec_from_file_location("required_features", HERE / "required_features.py")
rf = importlib.util.module_from_spec(spec)
sys.modules["required_features"] = rf
spec.loader.exec_module(rf)


def make_metadata(root: Path, packages: list[dict]) -> dict:
    return {
        "workspace_members": [pkg["id"] for pkg in packages],
        "packages": packages,
        "target_directory": str(root / "target"),
    }


def make_workspace(root: Path) -> dict:
    """Create a synthetic intentd-like layout with gated and ungated targets."""
    (root / "Cargo.toml").write_text("[workspace]\n")
    tests_dir = root / "crates/intentd/tests"
    (tests_dir / "common").mkdir(parents=True)
    (tests_dir / "collaboration_identity").mkdir(parents=True)
    (tests_dir / "common/mod.rs").write_text(
        "#[test]\nfn shared_common_helper_test() {}\n"
    )
    (tests_dir / "suite_e2e.rs").write_text(
        "mod common;\n#[tokio::test]\nasync fn plain_e2e_test() {}\n"
    )
    (tests_dir / "collaboration_identity/binding.rs").write_text(
        '#[tokio::test(flavor = "multi_thread", worker_threads = 2)]\n'
        "async fn binding_roundtrip() {\n"
        '    let _ = "#[test] fn fake_in_string() {}";\n'
        "    // #[test] fn fake_in_comment() {}\n"
        "}\n"
    )
    (tests_dir / "e2e_wss_gitlab_auth.rs").write_text(
        "#![cfg(unix)]\n"
        "mod common;\n"
        '#[path = "collaboration_identity/binding.rs"]\n'
        "mod collaboration_binding;\n"
        "/* nested /* #[test] fn fake_in_block_comment() {} */ */\n"
        "#[tokio::test]\n"
        "#[ignore = \"optional\"]\n"
        "async fn gitlab_env_token_is_bound_to_the_configured_host_over_wss() {}\n"
        "mod inline_suite {\n"
        "    #[test]\n"
        "    fn nested_inline_test() {}\n"
        "}\n"
        'include!("included_tests.rs");\n'
    )
    (tests_dir / "included_tests.rs").write_text(
        "#[test]\nfn from_include_macro() {}\n"
    )
    server_src = root / "crates/intentd-server/src"
    server_src.mkdir(parents=True)
    (server_src / "main.rs").write_text(
        "#[cfg(test)]\nmod tests {\n    #[test]\n    fn server_unit_test() {}\n}\n"
    )
    return make_metadata(root, [
        {
            "id": "intentd 0.0.0",
            "name": "intentd",
            "features": {"default": [], "repository-test-fixtures": []},
            "targets": [
                {
                    "name": "suite_e2e",
                    "kind": ["test"],
                    "src_path": str(tests_dir / "suite_e2e.rs"),
                    "test": True,
                },
                {
                    "name": "e2e_wss_gitlab_auth",
                    "kind": ["test"],
                    "src_path": str(tests_dir / "e2e_wss_gitlab_auth.rs"),
                    "required-features": ["repository-test-fixtures"],
                    "test": True,
                },
            ],
        },
        {
            "id": "intentd-server 0.0.0",
            "name": "intentd-server",
            "features": {"default": [], "postgres": []},
            "targets": [
                {
                    "name": "intentd-server",
                    "kind": ["bin"],
                    "src_path": str(server_src / "main.rs"),
                    "required-features": ["postgres"],
                    "test": True,
                },
            ],
        },
    ])


class SourceScanningTests(unittest.TestCase):
    def test_scans_root_path_mod_inline_mod_include_and_skips_shared_common(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            meta = make_workspace(root)
            targets, skip_map = rf.gated_targets(meta)
            gitlab = next(t for t in targets if t.name == "e2e_wss_gitlab_auth")
            found = rf.target_tests(gitlab, skip_paths=skip_map.get("intentd", frozenset()))
            self.assertEqual(
                set(found),
                {
                    "gitlab_env_token_is_bound_to_the_configured_host_over_wss",
                    "collaboration_binding::binding_roundtrip",
                    "inline_suite::nested_inline_test",
                    "from_include_macro",
                },
            )
            self.assertNotIn("common::shared_common_helper_test", found)
            self.assertNotIn("fake_in_string", found)
            self.assertNotIn("fake_in_comment", found)
            self.assertNotIn("fake_in_block_comment", found)

    def test_escaped_char_literals_do_not_swallow_following_tests(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "tests/escaped_chars.rs"
            src.parent.mkdir(parents=True)
            src.write_text(
                "fn helper<'a>(_s: &'a str) -> [char; 4] {\n"
                "    ['\\\\', '\\'', '\\x7f', '\\u{1F600}']\n"
                "}\n"
                "#[tokio::test]\n"
                "async fn after_escaped_backslash_and_quote() {\n"
                "    let _ = ('\\\\', '\\'', b'\\\\', b'\\'');\n"
                "}\n"
                "#[test]\n"
                "fn second_test_after_escapes() {}\n"
            )
            target = rf.GatedTarget(
                package="demo",
                name="escaped_chars",
                kind="test",
                binary_id="demo::escaped_chars",
                src_path=src,
                required_features=("demo/gate",),
                raw_features=("gate",),
                default_features=frozenset(),
            )
            self.assertEqual(
                rf.target_tests(target),
                ("after_escaped_backslash_and_quote", "second_test_after_escapes"),
            )


class FiltersetMatchingTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.meta = make_workspace(self.root)

    def auto(self, filterset, enabled=None, include_postgres=False):
        with mock.patch.object(rf, "load_metadata", return_value=self.meta):
            return rf.auto_features_for_filterset(
                self.root, filterset, enabled, include_postgres=include_postgres
            )

    def hint(self, selection):
        with mock.patch.object(rf, "load_metadata", return_value=self.meta):
            return rf.missing_features_hint(self.root, selection)

    def test_specific_test_and_binary_filters_auto_enable_required_features(self):
        cases = (
            "test(gitlab_env_token_is_bound_to_the_configured_host_over_wss)",
            "test(=gitlab_env_token_is_bound_to_the_configured_host_over_wss)",
            "test(/gitlab_env_token.*over_wss$/)",
            "test(collaboration_binding::binding_roundtrip)",
            "test(inline_suite::nested_inline_test)",
            "test(from_include_macro)",
            "binary(e2e_wss_gitlab_auth)",
            "binary(=e2e_wss_gitlab_auth)",
            "binary(/gitlab_auth/)",
            "binary(#e2e_*_gitlab_*)",
            "binary_id(=intentd::e2e_wss_gitlab_auth)",
            "binary_id(=intentd::e2e_wss_gitlab_auth) & test(=macro_generated_name)",
            "package(intentd) & test(gitlab_env_token_is_bound_to_the_configured_host_over_wss)",
            "binary_id(=intentd::e2e_wss_gitlab_auth) and (test(gitlab_env_token_is_bound_to_the_configured_host_over_wss))",
            "test(unrelated) or (binary_id(=intentd::e2e_wss_gitlab_auth) and (test(gitlab_env_token_is_bound_to_the_configured_host_over_wss)))",
            "test(gitlab_env_token_is_bound_to_the_configured_host_over_wss) and not (test(other))",
            "test(gitlab_env_token_is_bound_to_the_configured_host_over_wss) and not(test(other))",
            "test(gitlab_env_token_is_bound_to_the_configured_host_over_wss) - test(other)",
            "binary_id(=intentd::e2e_wss_gitlab_auth) & test(shared_common_helper_test)",
        )
        for expr in cases:
            with self.subTest(expr=expr):
                feats, ids = self.auto(expr)
                self.assertEqual(feats, ["intentd/repository-test-fixtures"])
                self.assertEqual(ids, ["intentd::e2e_wss_gitlab_auth"])

    def test_broad_negated_unrelated_and_shared_common_filters_do_not_auto_enable(self):
        cases = (
            "all()",
            "default()",
            "none()",
            "package(intentd)",
            "kind(test)",
            "package(intentd) & kind(test)",
            "not test(unrelated)",
            "package(intent-store) & test(gitlab_env_token_is_bound_to_the_configured_host_over_wss)",
            "not binary(e2e_wss_gitlab_auth) & test(gitlab_env_token_is_bound_to_the_configured_host_over_wss)",
            "not (binary(e2e_wss_gitlab_auth)) and (test(gitlab_env_token_is_bound_to_the_configured_host_over_wss))",
            "test(shared_common_helper_test)",
            "test(does_not_exist_anywhere)",
            "invalid(((filter",
        )
        for expr in cases:
            with self.subTest(expr=expr):
                self.assertEqual(self.auto(expr), ([], []))

    def test_already_enabled_features_are_not_readded(self):
        expr = "test(gitlab_env_token_is_bound_to_the_configured_host_over_wss)"
        for enabled in ("intentd/repository-test-fixtures", "repository-test-fixtures",
                        "other/feat,intentd/repository-test-fixtures"):
            with self.subTest(enabled=enabled):
                self.assertEqual(self.auto(expr, enabled=enabled), ([], []))

    def test_postgres_required_features_only_auto_enable_when_opted_in_and_hint_otherwise(self):
        self.assertEqual(self.auto("test(server_unit_test)"), ([], []))
        self.assertEqual(self.auto("binary_id(=intentd-server::bin/intentd-server)"), ([], []))
        self.assertEqual(
            self.auto("test(server_unit_test)", include_postgres=True),
            (["intentd-server/postgres"], ["intentd-server::bin/intentd-server"]),
        )
        hint = self.hint(["--workspace", "-E", "package(intentd-server)"])
        self.assertIsNotNone(hint)
        self.assertIn("FEATURES=intentd-server/postgres", hint)
        self.assertIn("PG=1 FEATURES=intentd-server/postgres", hint)
        self.assertIn("intentd-server::bin/intentd-server", hint)
        self.assertIsNone(self.hint(["--workspace", "-E", "test(does_not_exist_anywhere)"]))
        self.assertIsNone(self.hint(["--workspace", "-E", "all()"]))

    def test_multiple_filterset_flags_are_unioned_like_nextest(self):
        hint = self.hint([
            "--workspace",
            "-E", "test(does_not_exist_anywhere)",
            "-E", "test(server_unit_test)",
        ])
        self.assertIsNotNone(hint)
        self.assertIn("PG=1 FEATURES=intentd-server/postgres", hint)
        hint_grouped = self.hint([
            "--workspace",
            "-E", "binary_id(=intentd-server::bin/intentd-server) and (test(server_unit_test))",
        ])
        self.assertIsNotNone(hint_grouped)
        self.assertIn("PG=1 FEATURES=intentd-server/postgres", hint_grouped)

    def test_plan_selection_hint_handles_package_and_test_flags(self):
        hint = self.hint(["-p", "intentd", "--test", "e2e_wss_gitlab_auth"])
        self.assertIsNotNone(hint)
        self.assertIn("FEATURES=intentd/repository-test-fixtures", hint)
        self.assertNotIn("PG=1", hint)
        self.assertIsNone(
            self.hint(["-p", "intentd", "--features", "repository-test-fixtures", "--test", "e2e_wss_gitlab_auth"])
        )

    def test_features_for_binaries_maps_binary_id_to_required_features(self):
        with mock.patch.object(rf, "load_metadata", return_value=self.meta):
            self.assertEqual(
                rf.features_for_binaries(
                    self.root,
                    [
                        ("intentd::e2e_wss_gitlab_auth", "gitlab_env_token_is_bound_to_the_configured_host_over_wss"),
                        ("intentd::suite_e2e", "plain_e2e_test"),
                        ("intentd-server::bin/intentd-server", "tests::server_unit_test"),
                    ],
                ),
                ["intentd/repository-test-fixtures", "intentd-server/postgres"],
            )

    def test_add_features_to_selection_merges_or_inserts(self):
        self.assertEqual(
            rf.add_features_to_selection(["--workspace", "-E", "test(a)"], ["intentd/repository-test-fixtures"]),
            ["--workspace", "--features", "intentd/repository-test-fixtures", "-E", "test(a)"],
        )
        self.assertEqual(
            rf.add_features_to_selection(
                ["--workspace", "--features", "a/b", "-E", "test(a)"],
                ["intentd/repository-test-fixtures", "a/b"],
            ),
            ["--workspace", "--features", "a/b,intentd/repository-test-fixtures", "-E", "test(a)"],
        )


@unittest.skipUnless(shutil.which("cargo"), "requires cargo on PATH")
class RealCargoMetadataTests(unittest.TestCase):
    def test_reads_required_features_from_real_cargo_metadata(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "Cargo.toml").write_text(
                '[package]\nname = "demo"\nversion = "0.0.0"\nedition = "2021"\n\n'
                "[features]\nfixture-gate = []\n\n"
                "[[test]]\nname = \"gated_e2e\"\nrequired-features = [\"fixture-gate\"]\n"
            )
            (root / "src").mkdir()
            (root / "src/lib.rs").write_text("")
            (root / "tests").mkdir()
            (root / "tests/gated_e2e.rs").write_text("#[test]\nfn only_with_gate() {}\n")
            feats, ids = rf.auto_features_for_filterset(root, "test(only_with_gate)")
            self.assertEqual(feats, ["demo/fixture-gate"])
            self.assertEqual(ids, ["demo::gated_e2e"])
            self.assertEqual(
                rf.features_for_binaries(root, [("demo::gated_e2e", "only_with_gate")]),
                ["demo/fixture-gate"],
            )


if __name__ == "__main__":
    unittest.main()
