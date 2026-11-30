"""Mark script tests that read the initialized packages/intentd checkout.

Without intentd they skip, so ``make test-scripts`` runs in a submodule-free
checkout. CI sets INTENT_REQUIRE_INTENTD=1 when it checks intentd out (the
python-tests "Select intentd test changes" step); then a missing file fails
instead. Before, these classes skipped on every PR and first ran in the merge
queue, which ejected intent#10293 (run 46137703055) for a stale clippy count.
scripts/test-ci-event-policy.py reads this module's users to check that step's
pathspec.
"""
from __future__ import annotations

import functools
import os
from pathlib import Path
import unittest

INTENTD = Path(__file__).resolve().parents[1] / "packages/intentd"
REQUIRE_ENV = "INTENT_REQUIRE_INTENTD"


def skip_unless_intentd(relative: str, reason: str, *, component: Path = INTENTD):
    """Like unittest.skipUnless(component/relative exists), but the test fails
    when REQUIRE_ENV is 1. Decorates a TestCase class or a test method."""
    path = component / relative
    if path.is_file():
        return lambda target: target
    if os.environ.get(REQUIRE_ENV) != "1":
        return unittest.skip(reason)
    message = f"{REQUIRE_ENV}=1 but {path} is missing ({reason})"

    def fail(*_args, **_kwargs):
        raise AssertionError(message)

    def decorate(target):
        # An inner skip (e.g. a version pin) must not hide the failure.
        if isinstance(target, type):
            target.setUpClass = classmethod(fail)
        else:
            target = functools.wraps(target)(fail)
        for attribute in ("__unittest_skip__", "__unittest_skip_why__"):
            if attribute in vars(target):
                delattr(target, attribute)
        return target

    return decorate
