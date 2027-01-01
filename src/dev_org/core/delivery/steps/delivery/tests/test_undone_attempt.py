"""An attempt that did nothing never closes its issue (issue #2818).

Each attempt runs through the runner's own ``deliver`` on a real git copy with
a remote. Only the board and the engine's work are stand-ins; one undone
attempt uses the scripted engine itself, as the practice project does.
"""

from __future__ import annotations

import json
import pathlib
from typing import TYPE_CHECKING

import pytest
from tests.test_stopped_note_posted import GUIDE, ISSUE, _Board, _Rig

from dev_org.adapters.agents.scripted_engine import ScriptedEngine
from dev_org.core.delivery.steps.delivery import DeliveryError
from dev_org.core.delivery.steps.delivery.engine_report import SCHEMA, EngineReport
from dev_org.core.delivery.steps.delivery.on_main import NO_CHANGE, reported_on_main
from dev_org.core.delivery.steps.delivery.tests.test_draft_closes_after_three import _git, _StepEngine
from dev_org.model.results import attempt_count

if TYPE_CHECKING:
    from collections.abc import Callable


class _ClosableBoard(_Board):
    """The board double, whose issue asks for nothing to be done and can be closed."""

    def read_issue(self, external_id: str) -> dict[str, object]:
        return super().read_issue(external_id) | {"body": "Improve the docs.\n\nScripted: fail-first\n"}

    def update_issue(self, external_id: str, fields: dict[str, object]) -> None:
        assert external_id == ISSUE
        self.state = str(fields["state"])


class _ReportingEngine:
    """An engine that commits nothing and leaves a report with these lines on what changed."""

    def __init__(self, *changed: str) -> None:
        self.changed = changed

    def deliver_issue(self, *, workspace: str, **_: object) -> str:
        where = pathlib.Path(workspace)
        (where / ".devorg").mkdir(exist_ok=True)
        report = {"schema": SCHEMA, "changed": list(self.changed)}
        (where / ".devorg" / "report.json").write_text(json.dumps(report))
        return _git(where, "rev-parse", "HEAD").strip()


class _OvertakenEngine(_StepEngine):
    """An engine whose commit lands on main by another way before its attempt ends."""

    def __init__(self, work: pathlib.Path, land: Callable[[pathlib.Path, str], None]) -> None:
        super().__init__()
        self.work = work
        self.land = land

    def deliver_issue(self, task: object, attempt: object, mandate: str, budget: str, workspace: str) -> str:
        head = super().deliver_issue(task, attempt, mandate, budget, workspace)
        self.land(self.work, head)
        _git(self.work, "push", "origin", "HEAD:main")
        return head


def _land_as_a_copy(work: pathlib.Path, head: str) -> None:
    """Put the commit's change on main under another id, as a squash or a rebase does."""
    (work / "docs" / "other.md").write_text("Other work.\n")
    _git(work, "add", ".")
    _git(work, "commit", "-m", "docs: Add other work")
    _git(work, "cherry-pick", head)


def _land_by_a_merge(work: pathlib.Path, head: str) -> None:
    """Put the commit itself on main through a merge commit."""
    _git(work, "merge", "--no-ff", "-m", "Merge the docs", head)


@pytest.fixture
def rig(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> _Rig:
    """A fresh issue on a board that lets the delivery close it."""
    made = _Rig(tmp_path, monkeypatch)
    made.board = _ClosableBoard()
    made.gateway = made.board
    return made


def _failures(rig: _Rig) -> int:
    """The failed attempts the ledger holds for the issue."""
    folder = attempt_count.ledger_dir(lambda *args: _git(rig.work, *args))
    return attempt_count.failed_since_success(folder, ISSUE)


@pytest.mark.parametrize(
    "engine",
    [ScriptedEngine(), _ReportingEngine("Nothing: I could not find a way to do it.")],
    ids=["no-report", "a-report-that-claims-nothing"],
)
def test_an_attempt_that_did_nothing_fails_and_leaves_the_issue_open(rig: _Rig, engine: object) -> None:
    """AC1: the attempt fails, is counted, and nothing is written on the issue."""
    with pytest.raises(DeliveryError, match="the engine changed nothing") as raised:
        rig.deliver(engine)

    assert raised.value.reason == NO_CHANGE
    assert rig.board.state == "open"
    assert rig.board.comments == []
    assert rig.board.prs == {}
    assert _failures(rig) == 1
    [ended] = [e["payload"] for e in rig.events if e["event_type"] == "delivery.ended"]
    assert isinstance(ended, dict)
    assert ended["step"] == "work"


@pytest.mark.parametrize("land", [_land_as_a_copy, _land_by_a_merge])
def test_an_issue_whose_own_commits_are_on_main_is_closed(
    rig: _Rig, land: Callable[[pathlib.Path, str], None]
) -> None:
    """AC2: the branch had work of its own, and main holds it now."""
    result = rig.deliver(_OvertakenEngine(rig.work, land))

    assert result["outcome"] == "already_on_main"
    assert rig.board.state == "closed"
    assert len(rig.board.comments) == 1


def test_an_issue_the_report_says_is_done_is_closed(rig: _Rig) -> None:
    """AC2: the engine found the work done and said so."""
    result = rig.deliver(_ReportingEngine("Nothing: the work is already on main."))

    assert result["outcome"] == "already_on_main"
    assert rig.board.state == "closed"


@pytest.mark.parametrize(
    ("report", "said"),
    [
        (None, False),
        (EngineReport(), False),
        (EngineReport(intent=("The move was already merged in main.",)), True),
        (EngineReport(changed=("The work is not already on main.",)), False),
        (EngineReport(changed=("This isn't yet already implemented.",)), False),
        (EngineReport(weak_points=("One helper is already implemented.",)), False),
    ],
)
def test_only_a_plain_claim_counts_as_saying_so(report: EngineReport | None, *, said: bool) -> None:
    assert reported_on_main(report) is said


def test_three_undone_attempts_leave_one_stopped_note(rig: _Rig) -> None:
    """AC3: three attempts that did nothing stop the issue, and the practice page names its case."""
    for _ in range(3):
        with pytest.raises(DeliveryError):
            rig.deliver(_ReportingEngine("Nothing: I could not find a way to do it."))

    assert rig.board.state == "open"
    assert len(rig.board.notes()) == 1
    assert rig.board.comments == rig.board.notes()
    assert rig.board.labels() == ["stopped"]
    guide = " ".join(GUIDE.read_text(encoding="utf-8").split())
    assert "reports the case as `merged`" not in guide
    assert "The `never-succeeds` case reaches that note after three attempts." in guide
