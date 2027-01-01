"""Drafts proven by tests really wait on CI, across loop restarts (issue #1272).

Two drafts on 17 December qualified for the ready-on-CI path yet still read
``Status: checks failed``: their criteria said ``Claimed`` (a red local run
never says ``Checked``), and the waiting drafts lived only in the loop's
memory, which a graceful restart wiped.
"""

from __future__ import annotations

import ast
import pathlib
from typing import TYPE_CHECKING, Any

import pytest

from dev_org.adapters.agents.quality_python import complexity
from dev_org.core.board.issues import waiting_conflicts
from dev_org.core.board.loop.board_loop import BoardLoop
from dev_org.core.merge.drafts import draft_body, ready_on_ci, ready_on_ci_round
from dev_org.foundation.state import forms
from dev_org.model.board.lifecycle import OUTCOME_FAILED, OUTCOME_PARTIAL, AttemptOutcome, CriterionEvidence

if TYPE_CHECKING:
    from collections.abc import Callable

_UNRELATED = "tests/test_documented_commands.py::test_flaky"
_BODY = "Status: checks failed.\nNot ready: the local checks failed.\n\n## Criteria\n"


class FakeGitHub:
    """Answers CI's checks per head and records bodies and ready pull requests."""

    def __init__(self, checks: dict[str, dict[str, str]] | None = None) -> None:
        self.checks = checks or {}
        self.ready: list[str] = []
        self.bodies: dict[str, str] = {}

    def check_conclusions(self, *, sha: str) -> dict[str, str]:
        return self.checks.get(sha, {})

    def edit_pr_body(self, *, pr: str, body: str) -> None:
        self.bodies[pr] = body

    def remove_pr_labels(self, pr: str, labels: object) -> None:
        del pr, labels

    def mark_pr_ready(self, pr: str) -> None:
        self.ready.append(pr)


def _claimed_outcome() -> AttemptOutcome:
    """Every criterion claimed by a passing named test while the local checks failed."""
    evidence = (
        CriterionEvidence(n=1, text="works", evidence="Claimed: `test_works` passed; the checks did not."),
        CriterionEvidence(n=2, text="also", evidence="Claimed: `test_also` passed; the checks did not."),
    )
    return AttemptOutcome(kind=OUTCOME_FAILED, evidence=evidence, checks_failed=True)


def _keep_draft(
    github: FakeGitHub, *, pr: str, head: str, changed: list[str] | None = None
) -> dict[str, Any]:
    """The delivery's own draft step: the kept draft's reason, then its body written."""
    failed = {"command": "pytest", "passed": False, "tail": [f"FAILED {_UNRELATED} - boom"]}
    verification: dict[str, object] = {"results": [failed]}
    criteria = {"1": "tests/test_new.py::test_works", "2": "tests/test_new.py::test_also"}
    facts = draft_body.kept_facts(
        verification,
        _claimed_outcome(),
        criteria,
        changed if changed is not None else ["src/new.py", "tests/test_new.py"],
        (pr, head, "GH-1272"),
    )
    draft_body.refresh(github, pr=pr, body=_BODY, draft=True)
    return facts


_PROVEN = "Claimed: `test_works` passed; the checks did not."
_UNPROVEN = "Not checked: no test is named."
_OWN_TEST = "tests/test_new.py::test_works"


@pytest.mark.parametrize("kind", [OUTCOME_FAILED, OUTCOME_PARTIAL])
@pytest.mark.parametrize(
    ("evidence", "failing", "reason"),
    [
        pytest.param(_PROVEN, _UNRELATED, ready_on_ci.WAITING_ON_CI, id="only the checks failed"),
        pytest.param(_UNPROVEN, _UNRELATED, ready_on_ci_round.CHECKS_FAILED, id="no proof"),
        pytest.param(
            _PROVEN, _OWN_TEST, ready_on_ci_round.CHECKS_FAILED, id="failing test in a changed file"
        ),
    ],
)
def test_the_reason_and_what_is_remembered(kind: str, evidence: str, failing: str, reason: str) -> None:
    """Only a draft CI alone can judge waits; a failed attempt's draft is remembered for the retry too."""
    register = ready_on_ci_round.WAITING
    register.add(ready_on_ci.WaitingDraft(pr="1273", head="old", criteria={}, closing_line="Closes #1"))
    outcome = AttemptOutcome(
        kind=kind,
        evidence=(CriterionEvidence(n=1, text="works", evidence=evidence),),
        checks_failed=True,
    )
    found = ready_on_ci_round.draft_reason(
        outcome,
        criteria={"1": _OWN_TEST},
        failing_tests=[failing],
        changed=["src/new.py", "tests/test_new.py"],
        where=("1273", "abc", "GH-2716"),
    )
    assert found == reason
    remembered = ready_on_ci.WaitingDraft(
        pr="1273",
        head="abc",
        criteria={"1": _OWN_TEST if evidence == _PROVEN else "named in the report"},
        closing_line="Closes #2716",
        local_failures=(failing,),
    )
    kept = kind == OUTCOME_FAILED or reason == ready_on_ci.WAITING_ON_CI
    assert register.get("1273") == (remembered if kept else None)


def test_claimed_criteria_write_a_draft_waiting_on_ci() -> None:
    """AC1: every criterion claimed by a passing test makes the draft's status say waiting on CI."""
    github = FakeGitHub()
    facts = _keep_draft(github, pr="1270", head="abc")
    assert facts["draft_reason"] == ready_on_ci.WAITING_ON_CI
    assert github.bodies["1270"].startswith("Status: waiting on CI.")
    assert ready_on_ci_round.WAITING.get("1270") is not None


def test_a_workflow_change_still_says_checks_failed() -> None:
    """AC1: a change to CI's own workflow keeps the old status and is not remembered."""
    github = FakeGitHub()
    _keep_draft(github, pr="1271", head="abc", changed=[".github/workflows/ci.yml"])
    assert github.bodies["1271"].startswith("Status: checks failed.")
    assert ready_on_ci_round.WAITING.get("1271") is None


def test_waiting_draft_survives_a_loop_restart() -> None:
    """AC2: a register made after a restart still holds the draft, and green CI turns it ready."""
    github = FakeGitHub({"green": {"ci": "success"}})
    _keep_draft(github, pr="1270", head="green")
    assert forms.waiting_on_ci_path().is_file()

    restarted = ready_on_ci_round.WaitingDrafts()  # a fresh process reads the state folder
    events: list[tuple[str, dict[str, object]]] = []

    def record(kind: str, payload: dict[str, object]) -> None:
        events.append((kind, payload))

    loop = BoardLoop(
        fetch=list,
        deliver=lambda _issue: None,
        on_event=record,
        merge_pass=ready_on_ci_round.with_ready_on_ci(None, lambda: github, record, restarted),
    )
    loop.run(max_cycles=1, sleep=lambda _s: None)
    assert github.ready == ["1270"]
    ready = {"pr": "1270", "head": "green", "local_failures": [_UNRELATED]}
    assert (ready_on_ci.READY_EVENT, ready) in events
    assert restarted.all() == ()


def test_each_look_writes_one_waiting_event(tmp_path: pathlib.Path) -> None:
    """AC3: each waiting draft looked at writes one ``delivery.waiting_on_ci`` with its PR and head."""
    register = ready_on_ci_round.WaitingDrafts(tmp_path / "waiting.json")
    for pr, head in (("5", "running"), ("6", "none")):
        draft = ready_on_ci.WaitingDraft(pr=pr, head=head, criteria={"1": "t"}, closing_line="Closes #1")
        register.add(draft)
    github = FakeGitHub({"running": {"ci": "in_progress"}})
    events: list[tuple[str, dict[str, object]]] = []

    def record(kind: str, payload: dict[str, object]) -> None:
        events.append((kind, payload))

    ready_on_ci_round.look_round(github, record, register)
    ready_on_ci_round.look_round(github, record, register)
    looks = [payload for kind, payload in events if kind == ready_on_ci_round.LOOK_EVENT]
    assert looks == [{"pr": "5", "head": "running"}, {"pr": "6", "head": "none"}] * 2


def test_a_damaged_register_file_reads_as_empty(tmp_path: pathlib.Path) -> None:
    """A register file that cannot be read never stops the round."""
    path = tmp_path / "waiting.json"
    path.write_text("not json", encoding="utf-8")
    assert ready_on_ci_round.WaitingDrafts(path).all() == ()


def test_no_function_here_passes_complexity_ten() -> None:
    """Judging a draft and gathering its proof stay apart, each simple enough to read (issue #2716)."""
    tree = ast.parse(pathlib.Path(ready_on_ci_round.__file__).read_text(encoding="utf-8"))
    found = {node.name: complexity(node) for node in ast.walk(tree) if isinstance(node, ast.FunctionDef)}
    assert "draft_reason" in found
    assert {name: score for name, score in found.items() if score > 10} == {}


class ConflictingGitHub(FakeGitHub):
    """One waiting draft that conflicts with main, so GitHub runs no CI on its head."""

    def __init__(self, head: str) -> None:
        super().__init__()
        self.head = head
        self.asked: list[str] = []

    def pr_head(self, *, pr: str) -> dict[str, object]:
        self.asked.append(pr)
        return {"state": "open", "merged": False, "head": self.head, "body": "", "conflicts": True}


def _conflict_round(
    tmp_path: pathlib.Path, github: ConflictingGitHub
) -> tuple[Callable[[], object], list[str], list[tuple[str, dict[str, object]]]]:
    """The loop's step over a register in ``tmp_path``, with what it handed on and wrote."""
    handed: list[str] = []
    events: list[tuple[str, dict[str, object]]] = []
    register = ready_on_ci_round.WaitingDrafts(tmp_path / "waiting.json")

    def record(kind: str, payload: dict[str, object]) -> None:
        events.append((kind, payload))

    def hand_on(pr: str) -> str:
        handed.append(pr)
        return "its engine"

    sweep = waiting_conflicts.handing_on(lambda: None, lambda: github, record, hand_on, register)
    step = ready_on_ci_round.with_ready_on_ci(None, lambda: github, record, register, sweep=sweep)
    return step, handed, events


def _wait_on(tmp_path: pathlib.Path, head: str) -> None:
    draft = ready_on_ci.WaitingDraft(pr="2905", head=head, criteria={}, closing_line="Closes #2897")
    ready_on_ci_round.WaitingDrafts(tmp_path / "waiting.json").add(draft)


def test_a_conflicting_draft_is_handed_on_once_and_not_looked_at_again(tmp_path: pathlib.Path) -> None:
    """The first round hands it on; no later round asks about the same head, even after a restart."""
    github = ConflictingGitHub("abc")
    _wait_on(tmp_path, "abc")
    step, handed, events = _conflict_round(tmp_path, github)
    step()
    assert handed == ["2905"]
    assert github.asked == ["2905"]
    step()
    _wait_on(tmp_path, "abc")  # the same head registered again
    restarted, handed_later, later = _conflict_round(tmp_path, github)
    restarted()
    assert (handed, handed_later, github.asked) == (["2905"], [], ["2905"])
    assert ready_on_ci_round.LOOK_EVENT not in [kind for kind, _ in events + later]


def test_the_conflict_is_written_once_per_head(tmp_path: pathlib.Path) -> None:
    """One event names the draft and its conflict; a new head in conflict gets its own."""
    github = ConflictingGitHub("abc")
    step, _, events = _conflict_round(tmp_path, github)
    for head in ("abc", "abc", "def"):
        github.head = head
        _wait_on(tmp_path, head)
        step()
    assert events == [
        (waiting_conflicts.CONFLICT_EVENT, {"pr": "2905", "head": head, "step": "its engine"})
        for head in ("abc", "def")
    ]
