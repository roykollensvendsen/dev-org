"""A delivery whose new code nothing calls is never complete (issue #1738).

PR #1734 ticked all three criteria with unit tests of a new module, said in
its own intent that nothing called the code yet, and would have closed its
issue on merge. Both guards are shown here on that shape.
"""

from __future__ import annotations

import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).parent.parent / "scripts"))

import check_pr_body
from test_pr_body_refused import CHECKED, VERIFICATION
from test_unwired_by_imports import _DiffBoard, _tree
from test_unwired_followup import WIRED_REPORT

from dev_org.core.delivery.completion import deferred_wiring_faults
from dev_org.core.lifecycle import attempt_outcome

#: The shape of PR #1734: every box ticked, the intent says nothing calls it, and it closes.
SHAPE_1734 = """\
Status: complete. 3 of 3 criteria met, all checked. Local checks passed.

## Intent

A delivery can run on a second machine. Nothing calls this code yet; a later pull request will.

## What changed

- A new module that starts a remote delivery.

## Acceptance criteria

- [x] 1. A delivery runs on a second machine.
- [x] 2. Its result comes back.
- [x] 3. A failure is reported.

## The details

- Made by: claude-code, opus, session abc

Closes #1729"""


class _RemoteBoard(_DiffBoard):
    """The body writer on a branch that adds the remote-delivery module of PR #1734."""

    def deliver(self) -> str:
        """Run the unwired step and write the body of a complete delivery, as the runner does."""
        outcome = attempt_outcome(evidence=(CHECKED,))
        issue = {"body": "## Acceptance criteria\n\n- [ ] 1. A delivery runs on a second machine.\n"}
        self._wire_in = self._unwired(
            "GH-1729", "Remote delivery", WIRED_REPORT, outcome, ("deliver/x", issue)
        )
        return self._pr_body(
            external_id="GH-1729",
            branch="deliver/x",
            title="Remote delivery",
            report=WIRED_REPORT,
            verification=VERIFICATION,
            verified_head="abc1234",
            outcome=outcome,
            budget_s=600,
        )


def test_an_unimported_new_module_makes_the_status_partial(tmp_path: pathlib.Path) -> None:
    """AC1: a new module only tests import turns the status partial and the last line to Refs."""
    root = _tree(
        tmp_path,
        {
            "src/dev_org/core/remote_delivery.py": "def start() -> None: ...\n",
            "tests/test_remote_delivery.py": "from dev_org.core.remote_delivery import start\n",
        },
    )
    body = _RemoteBoard(
        root, ["src/dev_org/core/remote_delivery.py", "tests/test_remote_delivery.py"]
    ).deliver()

    first, last = body.splitlines()[0], body.splitlines()[-1]
    assert first.startswith("Status: partial.")
    assert "src/dev_org/core/remote_delivery.py" in first
    assert last == "Refs #1729"
    assert "Closes #" not in body
    assert "Nothing calls src/dev_org/core/remote_delivery.py yet" in body
    assert deferred_wiring_faults(body) == []


def test_a_body_that_defers_the_wiring_cannot_claim_complete() -> None:
    """AC2: the pr-body check refuses the shape of PR #1734 and quotes the sentence."""
    blocking, _ = check_pr_body.faults(SHAPE_1734)

    (fault,) = [line for line in blocking if "not connected yet" in line]
    assert "Nothing calls this code yet; a later pull request will." in fault

    honest = SHAPE_1734.replace("Status: complete. 3 of 3 criteria met, all checked.", "Status: partial.")
    assert deferred_wiring_faults(honest.replace("Closes #1729", "Refs #1729")) == []
    assert deferred_wiring_faults(SHAPE_1734.replace("- [x] 3.", "- [ ] 3.")) == []
    deferral = "Nothing calls this code yet; a later pull request will."
    wired = SHAPE_1734.replace(deferral, "The loop calls it.")
    assert deferred_wiring_faults(wired) == []
