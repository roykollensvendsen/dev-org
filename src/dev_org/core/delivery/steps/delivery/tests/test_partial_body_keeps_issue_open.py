"""A partial draft's body ends with its Part of line and never closes its issue (issue #6254).

Issue #832 pinned the ``Closes #<n>`` line of a finished delivery for every
form of issue id. These tests pin the other half of GIT-R16: an unfinished
draft ends with ``Part of #<n>, which stays open.``, and no line of its body
holds a closing keyword before an issue number, even when the engine's own
words say "this fixes #77", because GitHub would close the issue on merge.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

import pytest

from dev_org.core.delivery.steps.delivery import DeliveryRunner
from dev_org.core.delivery.steps.delivery.open_issue_words import kept_open
from dev_org.core.delivery.steps.delivery.tests.test_delivery import (
    CriteriaBoard,
    EvidenceEngine,
    FakeGateway,
    FakeGit,
    _junit,
    workspace,
)

if TYPE_CHECKING:
    import pathlib

__all__ = ["workspace"]  # the shared git working copy fixture

#: A closing keyword followed by an issue number, anywhere on a line, as GitHub reads it.
CLOSES_AN_ISSUE = re.compile(r"\b(close[sd]?|fix(e[sd])?|resolve[sd]?)\b:?\s*#\d+", re.IGNORECASE)

ID_FORMS = ("GH-77", "77", "#77")

#: Engine words that would close the issue if a draft carried them as they stand.
CLOSING_WORDS = "This fixes #77 for the docs.\n\nResolves: #77 in part, and it closes #77 later."


class ClosingWordsEngine(EvidenceEngine):
    """An engine whose last message, carried into the body as its closing report, says it fixes the issue."""

    closing_message = CLOSING_WORDS

    def session_usage(self) -> None:
        """Report no usage."""


def _body(workspace: pathlib.Path, external_id: str, *, passed: bool) -> tuple[dict[str, object], str]:
    """Deliver once with the closing-words engine; the result and the pull request's body."""
    git = FakeGit()
    board = CriteriaBoard(body="## Acceptance criteria\n- [ ] the evidence test passes\n")
    runner = DeliveryRunner(
        workspace=workspace,
        gateway=FakeGateway(board=board, git=git),
        engine=ClosingWordsEngine(
            report={"1": "tests/test_evidence.py::test_evidence_passes"},
            junit=_junit("test_evidence_passes", passed=passed),
        ),
        engine_budget_s=30,
        verify_commands=("python -c 'pass'",),
    )
    result = runner.deliver(external_id=external_id)
    return result, git.bodies[str(result["branch"])]


@pytest.mark.parametrize("external_id", ID_FORMS)
def test_a_partial_draft_ends_with_part_of_and_holds_no_closing_keyword(
    workspace: pathlib.Path, external_id: str
) -> None:
    """Every id form ends a partial draft on ``Part of #77``, with no line that closes #77."""
    result, body = _body(workspace, external_id, passed=False)

    assert result["draft"] is True
    assert body.rstrip().splitlines()[-1] == "Part of #77, which stays open."
    assert [line for line in body.splitlines() if CLOSES_AN_ISSUE.search(line)] == []
    assert "This fixes issue #77 for the docs." in body  # the engine's sentence still names the issue


@pytest.mark.parametrize("external_id", ID_FORMS)
def test_a_complete_delivery_still_ends_with_its_closes_line(
    workspace: pathlib.Path, external_id: str
) -> None:
    """A finished delivery keeps its ``Closes #77`` last line and the engine's words as written."""
    result, body = _body(workspace, external_id, passed=True)

    assert result["complete"] is True
    assert body.rstrip().splitlines()[-1] == "Closes #77"
    assert "This fixes #77 for the docs." in body


def test_kept_open_rewrites_every_reference_form_github_reads() -> None:
    """A plain, a repository and a link reference each lose their closing keyword."""
    text = "Fixes #7. closed: owner/repo#8. Resolve https://github.com/o/r/issues/9. Fix the docs."

    assert kept_open(text) == (
        "Fixes issue #7. closed issue owner/repo#8. Resolve issue https://github.com/o/r/issues/9. Fix the docs."
    )
