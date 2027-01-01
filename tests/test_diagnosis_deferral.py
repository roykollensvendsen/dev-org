"""A diagnosis opens no PR for an issue a delivery holds (issue #4237), nor repeats one test's fix (#5470)."""

from __future__ import annotations

import ast
from datetime import UTC, datetime
from pathlib import Path

import dev_org
from dev_org.core.delivery.attempts import attempt_claim
from dev_org.core.delivery.failures.failure_diagnosis import DEFERRED, DIAGNOSED
from dev_org.entries.commands.diagnose.diagnosis_wiring import (
    delivery_holder,
    diagnosing_sink,
    diagnosis_for,
    fixing_pr,
)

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
    diagnosis = diagnosis_for(lambda name, payload: events.append((name, payload)), _Engine(board))
    diagnosis.delivering = delivery_holder(lambda: board, claims)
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
    diagnosis = diagnosis_for(lambda name, payload: events.append((name, payload)), engine)
    diagnosis.delivering = delivery_holder(lambda: _Board({"4220": 4222}), tmp_path)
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


def test_the_work_loop_builds_its_diagnosis_with_the_board_host() -> None:
    work = Path(dev_org.__file__).parent / "entries" / "commands" / "work" / "__init__.py"
    tree = ast.parse(work.read_text(encoding="utf-8"))
    calls = [node for node in ast.walk(tree) if isinstance(node, ast.Call)]
    (built,) = [call for call in calls if ast.unparse(call.func) == "diagnosis_wiring.diagnosis_for"]
    assert "board" in {kw.arg for kw in built.keywords}


def test_an_issue_no_delivery_holds_still_gets_its_fix(tmp_path: Path) -> None:
    board = _Board({})
    events = _run(board, tmp_path / "claims", tmp_path / "follow.jsonl")
    assert board.opened == ["devorg/diagnosis-4220-layer-diagram"]
    assert all(name != DEFERRED for name, _ in events)


#: The test both diagnoses of 28.12 fixed, PR #5462 first and PR #5468 again.
_SNAPSHOT_TEST = "tests/test_folder_snapshot.py::test_one_live_stamped_child_is_named_as_the_writer"

#: 28.12 at 13.20 UTC, after PR #5462 was opened for issue #5457.
_NOON = datetime(2026, 12, 28, 13, 20, tzinfo=UTC)


class _PrBoard(_Board):
    """A board with open and merged pull requests, each with its branch and body."""

    def __init__(self, open_prs: list[dict[str, object]], merged: tuple[dict[str, object], ...] = ()) -> None:
        super().__init__({})
        self.open_prs = open_prs
        self.merged = list(merged)

    def list_open_prs(self) -> list[dict[str, object]]:
        return self.open_prs

    def recently_merged_prs(self) -> list[dict[str, object]]:
        return self.merged


def _fix_5462(**extra: object) -> dict[str, object]:
    return {
        "number": "5462",
        "title": "fix: Name the writer of a snapshot from its live stamped child",
        "body": f"Fixes the red main of issue #5457: `{_SNAPSHOT_TEST}` failed.",
        "branch": "devorg/diagnosis-5457-stamped-child",
        **extra,
    }


def _same_test_held(issue: str, test: str) -> tuple[str, dict[str, object]]:
    return "flow.same_test_held", {"issue": issue, "test": test, "reason": f"`{test}` failed three times"}


def _diagnose(
    board: _PrBoard, tmp_path: Path, *failures: tuple[str, dict[str, object]]
) -> tuple[_Events, _Recorder]:
    engine = _Recorder()
    events: _Events = []
    diagnosis = diagnosis_for(
        lambda name, payload: events.append((name, payload)), engine, board=lambda: board
    )
    sink = diagnosing_sink(diagnosis, tmp_path / "follow.jsonl", run=lambda job: job())
    for failure in failures:
        sink(*failure)
    return events, engine


def test_a_second_diagnosis_of_a_test_an_open_diagnosis_pr_names_is_deferred(tmp_path: Path) -> None:
    events, engine = _diagnose(_PrBoard([_fix_5462()]), tmp_path, _same_test_held("GH-5463", _SNAPSHOT_TEST))
    assert engine.prompts == []
    deferred = next(payload for name, payload in events if name == DEFERRED)
    assert deferred["pr"] == "5462"
    assert deferred["tests"] == [_SNAPSHOT_TEST]


def test_a_diagnosis_of_another_test_still_starts(tmp_path: Path) -> None:
    other = "tests/test_git_runs.py::test_a_run_inside_a_test_gets_its_own_log"
    events, engine = _diagnose(_PrBoard([_fix_5462()]), tmp_path, _same_test_held("GH-5463", other))
    assert len(engine.prompts) == 1
    assert all(name != DEFERRED for name, _ in events)


def test_the_test_is_matched_by_its_name_in_the_failure_record_not_the_issue_title(tmp_path: Path) -> None:
    payload: dict[str, object] = {"issue": "5463", "error": "1 failed", "tests": [_SNAPSHOT_TEST]}
    red = ("delivery.ci_red", payload)
    events, engine = _diagnose(_PrBoard([_fix_5462()]), tmp_path, red)
    assert engine.prompts == []
    assert any(name == DEFERRED for name, _ in events)


def test_a_diagnosis_pr_merged_within_two_hours_still_defers_and_an_older_one_does_not() -> None:
    recent = _PrBoard([], (_fix_5462(merged_at="2026-12-28T12:07:00+00:00"),))
    old = _PrBoard([], (_fix_5462(merged_at="2026-12-28T10:07:00+00:00"),))
    assert fixing_pr(lambda: recent, now=lambda: _NOON)([_SNAPSHOT_TEST]) == "5462"
    assert fixing_pr(lambda: old, now=lambda: _NOON)([_SNAPSHOT_TEST]) == ""


def test_a_delivery_pr_naming_the_test_defers_nothing() -> None:
    board = _PrBoard([_fix_5462(branch="devorg/5457-stamped-child")])
    assert fixing_pr(lambda: board, now=lambda: _NOON)([_SNAPSHOT_TEST]) == ""


class _UnreadablePrs(_PrBoard):
    """A board host whose pull requests cannot be read."""

    def list_open_prs(self) -> list[dict[str, object]]:
        message = "GitHub cannot be reached"
        raise RuntimeError(message)


def test_an_unreadable_pr_list_still_lets_the_failure_be_diagnosed() -> None:
    assert fixing_pr(lambda: _UnreadablePrs([]), now=lambda: _NOON)([_SNAPSHOT_TEST]) == ""
