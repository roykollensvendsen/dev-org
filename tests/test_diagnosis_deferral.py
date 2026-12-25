"""A diagnosis opens no PR for an issue that a delivery already holds (issue #4237)."""

from __future__ import annotations

import ast
from pathlib import Path

import dev_org
from dev_org.commands.diagnosis_wiring import delivery_holder, diagnosing_sink, diagnosis_for
from dev_org.core import attempt_claim
from dev_org.core.failure_diagnosis import DEFERRED, DIAGNOSED

_Events = list[tuple[str, dict[str, object]]]


class _Board:
    """A board holding open delivery PRs by issue, and the PRs a diagnosis opened on it."""

    def __init__(self, delivering: dict[str, int]) -> None:
        self.delivering = delivering
        self.opened: list[str] = []

    def open_pr_for_issue(self, external_id: str) -> dict[str, object] | None:
        number = self.delivering.get(external_id.removeprefix("GH-"))
        return None if number is None else {"number": number, "draft": False}


class _Engine:
    """A session that opens a PR on the board unless its prompt forbids one, else comments."""

    def __init__(self, board: _Board) -> None:
        self.board = board

    def diagnose(self, prompt: str) -> str:
        if "Do not open a pull request" in prompt:
            return 'DIAGNOSIS: {"result": "comment", "ref": "4220", "cause": "the same test twice"}'
        self.board.opened.append("devorg/diagnosis-4220-layer-diagram")
        return (
            'DIAGNOSIS: {"result": "pr", "ref": "4226", '
            '"branch": "devorg/diagnosis-4220-layer-diagram", "cause": "the same test twice"}'
        )


def _ci_red(issue: str = "4220") -> tuple[str, dict[str, object]]:
    return "delivery.ci_red", {"issue": issue, "error": "F811 redefinition of test_layers"}


def _run(board: _Board, claims: Path, trace: Path) -> _Events:
    events: _Events = []
    diagnosis = diagnosis_for(
        lambda name, payload: events.append((name, payload)),
        _Engine(board),
        delivering=delivery_holder(lambda: board, claims),
    )
    sink = diagnosing_sink(diagnosis, trace, run=lambda job: job())
    sink(*_ci_red())
    return events


def test_an_open_delivery_pr_keeps_the_diagnosis_from_opening_one(tmp_path: Path) -> None:
    board = _Board({"4220": 4222})
    events = _run(board, tmp_path / "claims", tmp_path / "follow.jsonl")
    assert board.opened == []
    diagnosed = next(payload for name, payload in events if name == DIAGNOSED)
    assert diagnosed["result"] == "comment"


def test_the_deferral_is_recorded_with_the_issue_and_the_pr(tmp_path: Path) -> None:
    events = _run(_Board({"4220": 4222}), tmp_path / "claims", tmp_path / "follow.jsonl")
    assert (DEFERRED, {"issue": "4220", "deferred_to": "PR #4222", "step": "delivery.ci_red"}) in events


def test_a_live_claim_defers_the_diagnosis_too(tmp_path: Path) -> None:
    claims = tmp_path / "claims"
    attempt_claim.take(claims, external_id="GH-4220", attempt_id="a-1")
    board = _Board({})
    events = _run(board, claims, tmp_path / "follow.jsonl")
    assert board.opened == []
    deferred = next(payload for name, payload in events if name == DEFERRED)
    assert deferred["deferred_to"] == "the live claim of attempt a-1"


class _Recorder:
    """A session that keeps the prompt it was given and answers with a comment."""

    def __init__(self) -> None:
        self.prompts: list[str] = []

    def diagnose(self, prompt: str) -> str:
        self.prompts.append(prompt)
        return 'DIAGNOSIS: {"result": "comment", "ref": "4220", "cause": "the same test twice"}'


def test_a_deferred_session_is_told_to_comment_on_the_issue_and_open_no_pr(tmp_path: Path) -> None:
    engine = _Recorder()
    events: _Events = []
    diagnosis = diagnosis_for(
        lambda name, payload: events.append((name, payload)),
        engine,
        delivering=delivery_holder(lambda: _Board({"4220": 4222}), tmp_path),
    )
    diagnosing_sink(diagnosis, tmp_path / "follow.jsonl", run=lambda job: job())(*_ci_red())
    (sent,) = engine.prompts
    assert "gh issue comment 4220" in sent
    assert "Do not open a pull request" in sent
    assert "PR #4222" in sent


class _UnreadableBoard:
    """A board host that cannot be reached."""

    def open_pr_for_issue(self, external_id: str) -> dict[str, object] | None:
        raise RuntimeError(external_id)


def test_an_unreadable_board_still_lets_the_failure_be_diagnosed(tmp_path: Path) -> None:
    holder = delivery_holder(_UnreadableBoard, tmp_path / "claims")
    assert holder("4220") == ""


def _delivering_lookups(tree: ast.Module) -> list[ast.Call]:
    calls = (node for node in ast.walk(tree) if isinstance(node, ast.Call))
    return [call for call in calls if ast.unparse(call.func) == "diagnosis_wiring.delivery_holder"]


def test_the_work_loop_builds_its_diagnosis_with_the_delivery_lookup() -> None:
    work = Path(dev_org.__file__).parent / "commands" / "work.py"
    tree = ast.parse(work.read_text(encoding="utf-8"))
    keywords = [kw for node in ast.walk(tree) if isinstance(node, ast.Call) for kw in node.keywords]
    delivering = [kw for kw in keywords if kw.arg == "delivering"]
    assert len(delivering) == 1
    assert len(_delivering_lookups(tree)) == 1


def test_an_issue_no_delivery_holds_still_gets_its_fix(tmp_path: Path) -> None:
    board = _Board({})
    events = _run(board, tmp_path / "claims", tmp_path / "follow.jsonl")
    assert board.opened == ["devorg/diagnosis-4220-layer-diagram"]
    assert all(name != DEFERRED for name, _ in events)
