"""A delivery whose new code nothing calls is never complete (issue #1738).

PR #1734, PR #1740 and PR #1795 each added a module that only its tests
imported, ticked every criterion on those tests, and said "Status: complete".
These tests write the body as the runner does over such a tree.
"""

from __future__ import annotations

import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[7] / "scripts"))

import check_pr_body
import pytest

from dev_org.core.delivery.steps.delivery.pr_body import PrFacts
from dev_org.core.delivery.steps.delivery.tests.test_pr_body_refused import CHECKED, VERIFICATION
from dev_org.core.delivery.steps.delivery.tests.test_unwired_by_imports import _DiffBoard, _tree
from dev_org.core.delivery.steps.delivery.tests.test_unwired_followup import WIRED_REPORT
from dev_org.model.board.lifecycle import attempt_outcome

#: The new module of each delivery, and the test that alone imported it.
SHAPES = {
    "PR #1734": ("src/dev_org/core/remote_host.py", "remote_host"),
    "PR #1740": ("src/dev_org/core/delivery/steps/delivery/second_machine.py", "delivery.second_machine"),
    "PR #1795": ("src/dev_org/foundation/state/host_claims.py", "dev_org.foundation.state.host_claims"),
}


class _Delivery(_DiffBoard):
    """A complete delivery of issue #1729 over a fake tree, written as the runner writes it."""

    def body(self) -> str:
        """Run the unwired step, then write the body."""
        outcome = attempt_outcome(evidence=(CHECKED,))
        where = ("deliver/x", {})
        self._wire_in = self._unwired("GH-1729", "Run on a second machine", WIRED_REPORT, outcome, where)
        return self._pr_body(
            PrFacts(
                external_id="GH-1729",
                branch="deliver/GH-1729",
                title="Run on a second machine",
                verification=VERIFICATION,
                verified_head="abc1234",
                outcome=outcome,
            ),
            report=WIRED_REPORT,
            budget_s=600,
        )


def _body(root: pathlib.Path, added: list[str]) -> str:
    """The body the runner writes for a complete delivery of issue #1729 that adds ``added``."""
    return _Delivery(root, added).body()


@pytest.mark.parametrize("shape", sorted(SHAPES))
def test_an_unimported_new_module_makes_the_status_partial(tmp_path: pathlib.Path, shape: str) -> None:
    """AC1/AC2: a new module only tests import reads ``partial`` and ``Refs``, never ``Closes``."""
    path, dotted = SHAPES[shape]
    module = dotted if dotted.startswith("dev_org.") else f"dev_org.core.{dotted}"
    test = f"tests/test_{path.rsplit('/', 1)[-1]}"
    root = _tree(tmp_path, {path: "def run() -> None: ...\n", test: f"from {module} import run\n"})

    body = _body(root, [path, test])

    assert body.startswith("Status: partial.")
    assert "Status: complete" not in body
    assert f"Refs #1729. The new source file {path}: nothing calls it" in body
    assert "Closes #" not in body
    assert check_pr_body.faults(body)[0] == []


def test_an_imported_new_module_stays_complete(tmp_path: pathlib.Path) -> None:
    """AC1: once a source module imports the new file, the delivery is complete and closes."""
    path = "src/dev_org/core/remote_host.py"
    root = _tree(
        tmp_path,
        {
            path: "def run() -> None: ...\n",
            "src/dev_org/cli.py": "from dev_org.core.remote_host import run\n",
        },
    )

    body = _body(root, [path])

    assert body.startswith("Status: complete.")
    assert body.endswith("Closes #1729")
