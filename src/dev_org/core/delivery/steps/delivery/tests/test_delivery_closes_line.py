"""A delivered PR's last line closes its issue in GitHub's own form (issue #832).

Deliveries handed the id as ``GH-<n>`` once ended with ``Closes GH-410``,
which GitHub does not read, so issue #410 stayed open after two green merges
and the loop delivered it again. The runner may be handed the id as
``GH-<n>``, ``<n>`` or ``#<n>``; whichever form arrives, a finished
delivery's body ends with ``Closes #<n>``, and a draft carries no closing
line at all.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

import pytest

from dev_org.core.delivery.steps.delivery import DeliveryRunner
from dev_org.core.delivery.steps.delivery.tests.test_delivery import (
    BudgetReachedEngine,
    _make_runner,
    workspace,
)

if TYPE_CHECKING:
    import pathlib

__all__ = ["workspace"]  # the shared git working copy fixture

#: Any line GitHub could read as closing an issue, whatever form the id takes.
CLOSING_LINE = re.compile(r"^\s*(close[sd]?|fix(e[sd])?|resolve[sd]?)\b", re.IGNORECASE | re.MULTILINE)

ID_FORMS = ("GH-77", "77", "#77")


@pytest.mark.parametrize("external_id", ID_FORMS)
def test_a_finished_delivery_closes_its_issue_whatever_id_form_it_was_handed(
    workspace: pathlib.Path, external_id: str
) -> None:
    """Every id form ends the body with exactly ``Closes #77``."""
    runner, git = _make_runner(workspace)

    runner.deliver(external_id=external_id)

    body = git.bodies[next(iter(git.bodies))]
    assert body.rstrip().splitlines()[-1] == "Closes #77"
    assert "Closes GH-" not in body  # the form GitHub never reads


@pytest.mark.parametrize("external_id", ID_FORMS)
def test_a_draft_delivery_carries_no_closing_line_whatever_id_form_it_was_handed(
    workspace: pathlib.Path, external_id: str
) -> None:
    """A draft never closes its issue, in any form of the closing line."""
    runner, git = _make_runner(workspace)
    runner = DeliveryRunner(
        workspace=workspace,
        gateway=runner.gateway,
        engine=BudgetReachedEngine(),
        engine_budget_s=30,
    )

    result = runner.deliver(external_id=external_id)

    assert result["draft"] is True
    body = git.bodies[next(iter(git.bodies))]
    assert CLOSING_LINE.search(body) is None, body
    assert body.rstrip().splitlines()[-1] == "Part of #77, which stays open."
