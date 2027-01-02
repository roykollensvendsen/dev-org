"""What the board audit prints, and what its repair writes, step by step (issue #2767).

The audit looks for faults on the board, such as a pull request left open on a
closed issue, and can mend the safe ones. These tests hold its printed answer
word for word, and every board write and event of a repair.
"""

from __future__ import annotations

import argparse
import ast
import json
import pathlib
from dataclasses import replace
from typing import TYPE_CHECKING, NamedTuple

import pytest
from tests.test_audit import FakeRepairer, FakeSource, _issue

from dev_org.adapters.agents.quality_python import complexity
from dev_org.core.observe.watch import audit
from dev_org.core.observe.watch.audit import AuditFinding
from dev_org.entries.commands.audit import board_pass as command

if TYPE_CHECKING:
    from collections.abc import Collection

type Event = tuple[str, dict[str, object]]

PULL_REQUEST = AuditFinding(
    kind="dead_hold",
    issue="7",
    detail="open PR 71 serves closed issue #7",
    plan="close PR 71 and delete branch devorg/7-prices",
    data={"pr": "71", "branch": "devorg/7-prices"},
)
BRANCH = AuditFinding(
    kind="dead_hold",
    issue="8",
    detail="open branch devorg/8-basket serves closed issue #8",
    plan="delete branch devorg/8-basket",
    data={"pr": "", "branch": "devorg/8-basket"},
)
DELIVERED = AuditFinding(
    kind="delivered_open", issue="9", detail="issue #9 completed in the trace but still open"
)
WHOLE_BOARD = AuditFinding(kind="divergence", detail="the two views disagree")
SEVERAL = [PULL_REQUEST, BRANCH, DELIVERED, WHOLE_BOARD]

CLASSES = ["grammar", "dead_hold", "delivered_open", "stale_pick", "reopened_dep", "divergence"]

NOTHING_TEXT = """\
grammar        none
dead_hold      none
delivered_open none
stale_pick     none
reopened_dep   none
divergence     none
dev-org audit: no inconsistencies.
"""

ONE_TEXT = """\
grammar        none
dead_hold      none
delivered_open 1
  #9  issue #9 completed in the trace but still open
stale_pick     none
reopened_dep   none
divergence     none
dev-org audit: 1 inconsistency.
"""

SEVERAL_TEXT = """\
grammar        none
dead_hold      2
  #7  open PR 71 serves closed issue #7  [--repair: close PR 71 and delete branch devorg/7-prices]
  #8  open branch devorg/8-basket serves closed issue #8  [--repair: delete branch devorg/8-basket]
delivered_open 1
  #9  issue #9 completed in the trace but still open
stale_pick     none
reopened_dep   none
divergence     1
  board  the two views disagree
dev-org audit: 4 inconsistencies.
  audit event: audit.dead_hold.repaired
  audit event: audit.dead_hold.repaired
  audit event: audit.delivered_open.needs_decision
  audit event: audit.divergence.needs_decision
"""


def _facts(finding: AuditFinding) -> dict[str, object]:
    """The four facts of a finding, in the order both the report and an event give them."""
    return {
        "kind": finding.kind,
        "issue": finding.issue,
        "detail": finding.detail,
        "plan": finding.plan,
    }


def _short(finding: AuditFinding) -> dict[str, object]:
    """The three facts the report gives for a finding the repair returned."""
    return {"kind": finding.kind, "issue": finding.issue, "plan": finding.plan}


def _answer(
    findings: list[AuditFinding], repaired: list[AuditFinding], events: list[Event]
) -> dict[str, object]:
    """The whole JSON answer, with its keys in the order the command prints them."""
    return {
        "scanned_classes": CLASSES,
        "findings": [_facts(finding) for finding in findings],
        "repaired": [_short(finding) for finding in repaired],
        "events": [{"type": name, **payload} for name, payload in events],
    }


NOTHING_JSON = _answer([], [], [])
ONE_JSON = _answer([DELIVERED], [], [])
SEVERAL_JSON = _answer(
    SEVERAL,
    # As it stands, "repaired" holds what the repair left for a person.
    [DELIVERED, WHOLE_BOARD],
    [
        ("audit.dead_hold.repaired", _facts(PULL_REQUEST)),
        ("audit.dead_hold.repaired", _facts(BRANCH)),
        ("audit.delivered_open.needs_decision", _facts(DELIVERED)),
        ("audit.divergence.needs_decision", _facts(WHOLE_BOARD)),
    ],
)


class Printed(NamedTuple):
    """One run of the command: its flags, what was found, and the two printed answers."""

    findings: list[AuditFinding]
    flags: dict[str, bool]
    text: str
    answer: dict[str, object]


@pytest.mark.parametrize(
    "case",
    [
        pytest.param(Printed([], {}, NOTHING_TEXT, NOTHING_JSON), id="no-findings"),
        pytest.param(Printed([DELIVERED], {}, ONE_TEXT, ONE_JSON), id="one-finding"),
        pytest.param(Printed(SEVERAL, {"repair": True}, SEVERAL_TEXT, SEVERAL_JSON), id="several-repaired"),
    ],
)
def test_the_command_prints_exactly_this_report(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], case: Printed
) -> None:
    """The command's text and its JSON stay the same to the last character."""
    monkeypatch.setattr(command, "_source", lambda _repo: FakeSource())
    monkeypatch.setattr(command, "_repairer", lambda _repo: FakeRepairer())
    monkeypatch.setattr(audit, "audit", lambda _source: case.findings)
    printed = []
    for as_json in (False, True):
        assert command.audit(argparse.Namespace(repo="shop/shop", json=as_json, **case.flags)) == 0
        printed.append(capsys.readouterr().out)
    assert printed == [case.text, json.dumps(case.answer, ensure_ascii=False) + "\n"]


NO_DEPENDS = AuditFinding(
    kind="grammar",
    issue="5",
    detail="no dependencies section",
    plan="append an empty '## Depends on' list to issue #5",
)
NO_PLAN = AuditFinding(kind="grammar", issue="6", detail="no criteria")
NO_PLAN_COMMENT = (
    "dev-org audit: no criteria.\n\n"
    "This needs a decision (the audit does not guess). Please reconcile the board."
)


class _Board:
    """The board a repair writes to: every write in order, among the events."""

    def __init__(self) -> None:
        self.steps: list[tuple[object, ...]] = []

    def append_empty_depends(self, issue: str) -> None:
        self.steps.append(("append", issue))

    def close_hold(self, pr: str, branch: str) -> None:
        self.steps.append(("close", pr, branch))

    def comment(self, issue: str, body: str) -> None:
        self.steps.append(("comment", issue, body))

    def event(self, name: str, payload: dict[str, object]) -> None:
        self.steps.append((name, payload))


class Mended(NamedTuple):
    """One finding given to the repair, and all that must follow from it."""

    finding: AuditFinding
    steps: list[tuple[object, ...]]
    left: list[AuditFinding]
    live: Collection[str] = frozenset()
    held: Collection[str] = frozenset()


@pytest.mark.parametrize(
    "case",
    [
        pytest.param(
            Mended(
                NO_DEPENDS, [("audit.grammar.skipped_live", _facts(NO_DEPENDS))], [NO_DEPENDS], live={"5"}
            ),
            id="live",
        ),
        pytest.param(
            Mended(
                PULL_REQUEST,
                [("audit.dead_hold.skipped_owned", _facts(PULL_REQUEST))],
                [PULL_REQUEST],
                held={"7"},
            ),
            id="owner-held",
        ),
        pytest.param(
            Mended(
                NO_DEPENDS,
                [("audit.grammar.skipped_live", _facts(NO_DEPENDS))],
                [NO_DEPENDS],
                live={"5"},
                held={"5"},
            ),
            id="live-and-owner-held",
        ),
        pytest.param(
            Mended(NO_DEPENDS, [("append", "5"), ("audit.grammar.repaired", _facts(NO_DEPENDS))], []),
            id="mended-body",
        ),
        pytest.param(
            Mended(
                PULL_REQUEST,
                [("close", "71", "devorg/7-prices"), ("audit.dead_hold.repaired", _facts(PULL_REQUEST))],
                [],
            ),
            id="mended-hold",
        ),
        pytest.param(
            Mended(
                NO_PLAN,
                [("comment", "6", NO_PLAN_COMMENT), ("audit.grammar.needs_decision", _facts(NO_PLAN))],
                [NO_PLAN],
            ),
            id="undecided",
        ),
        pytest.param(
            Mended(WHOLE_BOARD, [("audit.divergence.needs_decision", _facts(WHOLE_BOARD))], [WHOLE_BOARD]),
            id="undecided-without-an-issue",
        ),
    ],
)
def test_the_repair_makes_exactly_these_writes_and_events(case: Mended) -> None:
    """A guarded finding writes nothing; a mended one leaves the list; the rest get a comment."""
    held = [replace(_issue(number), labels=frozenset({"needs:human"})) for number in case.held]
    board = _Board()
    left = audit.repair([case.finding], FakeSource(issues=held, live=case.live), board, on_event=board.event)
    assert (board.steps, left) == (case.steps, case.left)


def test_no_function_in_the_audit_passes_complexity_ten() -> None:
    """The report, the repair and every step split out of them stay simple."""
    scores: dict[str, int] = {}
    for module in (command, audit):
        tree = ast.parse(pathlib.Path(str(module.__file__)).read_text(encoding="utf-8"))
        found = [node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef)]
        scores |= {f"{module.__name__}.{node.name}": complexity(node) for node in found}
    assert {
        "dev_org.entries.commands.audit.board_pass._report",
        "dev_org.core.observe.watch.audit.repair",
    } <= set(scores)
    assert {name: score for name, score in scores.items() if score > 10} == {}
