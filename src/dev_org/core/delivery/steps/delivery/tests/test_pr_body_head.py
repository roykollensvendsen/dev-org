"""A pull request body opens with its state, its need and its written time (issue #6724).

GIT-R12 gives the three lines the operator reads first, often on a phone:
the state, what the pull request needs from the operator, and when the body
was written. Each is at most 80 characters, reads aloud (no commit
identifier, no path, no markdown), and a line that asks for something ends
with the exact command that answers it. These tests run the real delivery
for a complete delivery, a partial draft and a draft that waits on the
operator, and check the head of each body against those forms. A head that
breaks a form is refused with the line it breaks named.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, cast

import pytest

from dev_org.adapters.agents.protocol import DeliveryPartialError
from dev_org.core.delivery.steps.delivery import DeliveryRunner
from dev_org.core.delivery.steps.delivery.tests.test_delivery import (
    BudgetReachedEngine,
    CriteriaBoard,
    EvidenceEngine,
    FakeGateway,
    FakeGit,
    _junit,
    workspace,
)

if TYPE_CHECKING:
    import pathlib

    from dev_org.core.delivery.steps.delivery.ports import EngineAdapter

__all__ = ["workspace"]  # the shared git working copy fixture

_MONTH = "(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)"
_WHEN = (
    "before the checks here ran|after the checks here passed|after the checks here failed"
    "|after the local checks failed|after the operator approved"
    "|after a review asked for changes|after the operator stopped it"
)
#: The three lines of GIT-R12, in order: what each is called and the form it takes.
HEAD = (
    ("line 1, the state", re.compile(r"^Status: (?:complete|partial)\. .+\.$")),
    (
        "line 2, the need",
        re.compile(r"^Needs you: (?:nothing|not yet|an approval|a split|stopped|one more run)\b.*\.$"),
    ),
    (
        "line 3, the written time",
        re.compile(rf"^Written by dev-org on \d{{1,2}} {_MONTH} at \d\d:\d\d CES?T, (?:{_WHEN})\.$"),
    ),
)
#: What never stands in a line read aloud: markdown, a path, a commit identifier.
UNSPOKEN = re.compile(r"[`*_\[\]]|^#|\w/\w|\b[0-9a-f]{7,40}\b")
#: A need that asks for nothing; every other need ends with the command that answers it.
ASKS_NOTHING = ("Needs you: nothing.", "Needs you: not yet.")
ANSWER = re.compile(r": dev-org (?:approve|deliver) \d+\.$")
CRITERIA = "## Acceptance criteria\n- [ ] the evidence test passes\n"
EVIDENCE = {"1": "tests/test_evidence.py::test_evidence_passes"}


def _line_fault(name: str, form: re.Pattern[str], line: str) -> str | None:
    """What is wrong with one opening line, or None when it keeps its form."""
    if not line:
        return f"{name} is missing"
    moved = [other for other, pattern in HEAD if pattern is not form and pattern.match(line)]
    if moved:
        return f"{name} holds {moved[0].split(', ')[1]} instead: {line!r}"
    if not form.match(line) or len(line) > 80 or UNSPOKEN.search(line):
        return f"{name} is not in the form of GIT-R12: {line!r}"
    return None


def _need_fault(need: str) -> str | None:
    """A need that asks for something but does not end with the command that answers it."""
    if need.startswith(ASKS_NOTHING) or ANSWER.search(need):
        return None
    return f"line 2, the need asks without the command that answers it: {need!r}"


def head_faults(body: str) -> list[str]:
    """Every way the body's first three lines break GIT-R12, each naming its line."""
    lines = [*body.splitlines()[:3], "", "", ""][:3]
    faults = [_line_fault(name, form, line) for (name, form), line in zip(HEAD, lines, strict=True)]
    if faults[1] is None:
        faults.append(_need_fault(lines[1]))
    return [fault for fault in faults if fault]


class LateEvidenceEngine(EvidenceEngine):
    """An engine that checks every criterion, then runs out of time before it finishes."""

    def deliver_issue(self, task: object, attempt: object, mandate: str, budget: str, workspace: str) -> str:
        """Commit the evidence and its report, then end as a partial delivery."""
        head = super().deliver_issue(task, attempt, mandate, budget, workspace)
        raise DeliveryPartialError(
            head, reason="t-GH-77: the delivery ran out of time before the issue was complete"
        )


def _engine(case: str) -> EngineAdapter:
    """The engine that ends a delivery as ``case`` describes."""
    if case == "waits-on-operator":
        return cast("EngineAdapter", BudgetReachedEngine())
    kind = LateEvidenceEngine if case == "partial-draft" else EvidenceEngine
    return cast("EngineAdapter", kind(report=EVIDENCE, junit=_junit("test_evidence_passes", passed=True)))


def _delivered(workspace: pathlib.Path, case: str) -> tuple[dict[str, object], str]:
    """Deliver issue 77 through the real runner; the result and its pull request's body."""
    git = FakeGit()
    runner = DeliveryRunner(
        workspace=workspace,
        gateway=FakeGateway(board=CriteriaBoard(body=CRITERIA), git=git),
        engine=_engine(case),
        engine_budget_s=30,
        verify_commands=("python -c 'pass'",),
    )
    result = runner.deliver(external_id="GH-77")
    return result, git.bodies[str(result["branch"])]


@pytest.mark.parametrize(
    ("case", "draft", "state", "need"),
    [
        ("complete", False, "Status: complete. 1 of 1", "Needs you: nothing."),
        ("partial-draft", True, "Status: partial. Out of time; 1 of 1", "Needs you: one more run."),
        ("waits-on-operator", True, "Status: partial. Out of time; 0 of 1", "Needs you: a split."),
    ],
)
def test_a_body_opens_with_its_state_need_and_written_time(
    workspace: pathlib.Path, case: str, *, draft: bool, state: str, need: str
) -> None:
    """Each ending's body opens with the state, the need and the written time, in the forms of GIT-R12."""
    result, body = _delivered(workspace, case)

    first = body.splitlines()[:4]
    assert result["draft"] is draft
    assert head_faults(body) == []
    assert (first[0].startswith(state), first[1].startswith(need), first[3]) == (True, True, "")


GOOD = (
    "Status: partial. Out of time; 1 of 2 criteria met, all checked.",
    "Needs you: a split. Read the proposal on #77, then: dev-org approve 77.",
    "Written by dev-org on 2 Dec at 09:11 CET, before the checks here ran.",
)


def _head(*lines: str) -> str:
    """A body that opens with ``lines`` and goes on to its intent."""
    return "\n".join([*lines, "", "## Intent", "", "The change fixes the thing."])


@pytest.mark.parametrize(
    ("lines", "named"),
    [
        ((GOOD[1], GOOD[2]), "line 1, the state holds the need instead"),
        ((GOOD[0], GOOD[2]), "line 2, the need holds the written time instead"),
        ((GOOD[0], GOOD[1]), "line 3, the written time is missing"),
        ((GOOD[1], GOOD[0], GOOD[2]), "line 1, the state holds the need instead"),
        ((GOOD[0], GOOD[2], GOOD[1]), "line 3, the written time holds the need instead"),
        (("Status: checks failed.", GOOD[1], GOOD[2]), "line 1, the state is not in the form"),
        ((GOOD[0], "Needs you: a look at it.", GOOD[2]), "line 2, the need is not in the form"),
        (
            (GOOD[0], "Needs you: a split. Read the proposal on #77.", GOOD[2]),
            "line 2, the need asks without",
        ),
        (
            (
                GOOD[0],
                GOOD[1],
                GOOD[2].replace("before the checks here ran", "after the local checks passed"),
            ),
            "line 3, the written time is not in the form",
        ),
        (
            (GOOD[0], GOOD[1], GOOD[2].replace("09:11", "09:11:42")),
            "line 3, the written time is not in the form",
        ),
        ((f"{GOOD[0][:-1]} at abc1234.", GOOD[1], GOOD[2]), "line 1, the state is not in the form"),
        ((GOOD[0], f"{GOOD[1][:-1]} {'now ' * 4}.", GOOD[2]), "line 2, the need is not in the form"),
    ],
    ids=[
        "state-missing",
        "need-missing",
        "written-missing",
        "state-and-need-swapped",
        "need-and-written-swapped",
        "state-other-form",
        "need-other-form",
        "need-without-command",
        "written-other-when",
        "written-with-seconds",
        "state-with-commit",
        "need-over-80",
    ],
)
def test_a_head_that_breaks_a_line_is_refused_naming_the_line(lines: tuple[str, ...], named: str) -> None:
    """A missing, moved or misshapen opening line is refused, and the fault names that line."""
    faults = head_faults(_head(*lines))

    assert head_faults(_head(*GOOD)) == []
    assert any(fault.startswith(named) for fault in faults), faults
