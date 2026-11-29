"""skip_unless_intentd: skip without the intentd checkout, fail when CI requires it."""
import io
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import intentd_checkout  # noqa: E402


class SkipUnlessIntentdTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="intentd checkout ")
        self.addCleanup(temporary.cleanup)
        self.component = Path(temporary.name) / "packages/intentd"
        (self.component / "scripts").mkdir(parents=True)

    def run_case(self, required, present, *, target="class"):
        if present:
            (self.component / "scripts/with-test-policy.sh").touch()
        with mock.patch.dict(os.environ):
            os.environ.pop(intentd_checkout.REQUIRE_ENV, None)
            if required is not None:
                os.environ[intentd_checkout.REQUIRE_ENV] = required
            decorate = intentd_checkout.skip_unless_intentd(
                "scripts/with-test-policy.sh", "initialize intentd", component=self.component)
        ran = []

        pin = unittest.skip("the pinned intentd predates intentd#1")
        if target == "class":
            @decorate
            class Case(unittest.TestCase):
                def test_reads_component(self):
                    ran.append(True)
        elif target == "pinned class":
            @decorate
            @pin
            class Case(unittest.TestCase):
                def test_reads_component(self):
                    ran.append(True)
        elif target == "pinned method":
            class Case(unittest.TestCase):
                @decorate
                @pin
                def test_reads_component(self):
                    ran.append(True)
        else:
            class Case(unittest.TestCase):
                @decorate
                def test_reads_component(self):
                    ran.append(True)
        result = unittest.TextTestRunner(stream=io.StringIO(), verbosity=0).run(
            unittest.defaultTestLoader.loadTestsFromTestCase(Case))
        return result, ran

    def test_present_component_runs_whatever_the_flag(self):
        for target in ("class", "method"):
            for required in (None, "", "0", "1"):
                with self.subTest(target=target, required=required):
                    result, ran = self.run_case(required, present=True, target=target)
                    self.assertTrue(result.wasSuccessful())
                    self.assertEqual((ran, result.skipped), ([True], []))

    def test_missing_component_skips_unless_required(self):
        for target in ("class", "method"):
            for required in (None, "", "0", "true"):
                with self.subTest(target=target, required=required):
                    result, ran = self.run_case(required, present=False, target=target)
                    self.assertTrue(result.wasSuccessful())
                    self.assertEqual(ran, [])
                    self.assertEqual([reason for _, reason in result.skipped], ["initialize intentd"])

    def test_missing_component_fails_when_ci_requires_it(self):
        # intent#10293: the class skipped on the PR and failed only in the queue.
        # intent#10325 review: an inner version-pin skip must not hide the failure.
        for target in ("class", "method", "pinned class", "pinned method"):
            with self.subTest(target=target):
                result, ran = self.run_case("1", present=False, target=target)
                self.assertFalse(result.wasSuccessful())
                self.assertEqual((ran, result.skipped), ([], []))
                problems = [text for _, text in result.errors + result.failures]
                self.assertEqual(len(problems), 1, problems)
                self.assertIn(str(self.component / "scripts/with-test-policy.sh"), problems[0])
                self.assertIn(f"{intentd_checkout.REQUIRE_ENV}=1", problems[0])

    def test_default_component_is_the_monorepo_submodule(self):
        self.assertEqual(intentd_checkout.INTENTD, Path(__file__).resolve().parents[1] / "packages/intentd")


if __name__ == "__main__":
    unittest.main()
