"""The board loop's selection rules, in their own module (issue #1915).

The rules that decide which issue the loop picks moved out of the loop's
main file. These tests import them from the new place and show the loop
still picks the same issue on a small board: one issue a live session
holds, one ready issue, and one whose dependency is still open.
"""

from __future__ import annotations

from dataclasses import replace
from types import SimpleNamespace

import pytest

from dev_org.core.board.loop.board_loop import BoardLoop
from dev_org.core.board.loop.board_loop import loop as loop_module
from dev_org.core.board.loop.board_loop.selection import IssueSelection, issue_number
from dev_org.core.delivery.steps.delivery import DeliveryRunner
from dev_org.core.delivery.steps.delivery.errors import DeliveryError
from dev_org.core.merge.ci.ci_handback import DONE_ELSEWHERE_EVENT
from dev_org.model.board.board import BoardIssue
from dev_org.model.board.board_holds import pr_claims
from dev_org.model.names.labels import PARTIAL_LABEL

SELECTION_RULES = (
    "_held",
    "_filter_held",
    "_keep_board",
    "_pickable",
    "_select_candidate",
    "_report_waiting_reasons",
    "_unpicked_reason",
    "_record_pick",
)


def _slice(number: str, *, path: str, depends: str = "nothing", **fields: object) -> BoardIssue:
    body = (
        "## Why\n\nNeeded.\n\n## Acceptance criteria\n\n- [ ] One.\n\n"
        f"## Expected files\n\n- {path}\n\n## Depends on\n\n- {depends}\n"
    )
    labels = frozenset({"ready", "type:delivery", "prio:2"})
    return BoardIssue(external_id=number, title=f"Issue {number}", labels=labels, body=body, **fields)  # type: ignore[arg-type]


def _board() -> list[BoardIssue]:
    held = _slice("1", path="src/a.py")
    ready = _slice("2", path="src/b.py")
    waiting = _slice("3", path="src/c.py", depends="#9", dependencies={"9": "open"})
    return [held, ready, waiting]


def _loop(events: list[tuple[str, dict[str, object]]], delivered: list[str]) -> BoardLoop:
    return BoardLoop(
        fetch=_board,
        deliver=lambda chosen: delivered.append(chosen.external_id),
        on_event=lambda kind, payload: events.append((kind, payload)),
        held_issues=lambda: {"1": "lane-x"},
    )


def test_the_selection_rules_live_in_their_own_module() -> None:
    for name in SELECTION_RULES:
        assert name in vars(IssueSelection), name
        assert name not in vars(BoardLoop), name
    assert issubclass(BoardLoop, IssueSelection)
    assert not hasattr(loop_module, "_issue_number")
    assert issue_number(BoardIssue(external_id="42", title="x")) == 42
    assert issue_number(BoardIssue(external_id="GH-42", title="x")) is None


def test_a_look_picks_the_ready_issue_past_a_held_one_and_a_waiting_one() -> None:
    events: list[tuple[str, dict[str, object]]] = []
    delivered: list[str] = []
    loop = _loop(events, delivered)

    chosen = loop.run_once()

    assert chosen is not None
    assert chosen.external_id == "2"
    assert delivered == ["2"]
    skipped = {
        str(payload["external_id"]): str(payload["reason"])
        for kind, payload in events
        if kind == "loop.skipped"
    }
    assert "lane-x" in skipped["1"]
    assert "3" in skipped
    assert "2" not in skipped
    picked = [payload for kind, payload in events if kind == "loop.picked"]
    assert [payload["external_id"] for payload in picked] == ["2"]
    assert picked[0]["attempt"] == 1
    assert picked[0]["previous_ended"] == "new"


def test_an_issue_failed_twice_gives_way_to_ready_work_of_its_priority() -> None:
    delivered: list[str] = []
    board = [_slice("5", path="src/a.py"), _slice("6", path="src/b.py")]
    loop = BoardLoop(fetch=lambda: board, deliver=lambda chosen: delivered.append(chosen.external_id))
    vars(loop)["_failed_attempts"]["5"] = 2  # two failed attempts of issue 5 earlier this run

    chosen = loop.run_once()

    assert chosen is not None
    assert chosen.external_id == "6"


def test_a_down_engine_outranks_broken_checks_in_the_skip_reason(monkeypatch: pytest.MonkeyPatch) -> None:
    events: list[tuple[str, dict[str, object]]] = []
    delivered: list[str] = []
    loop = _loop(events, delivered)
    monkeypatch.setattr(loop, "_engine_blocking", lambda: "claude")
    monkeypatch.setattr(loop, "_checks_blocking", lambda: "tests/test_x.py::test_y")

    chosen = loop.run_once()

    assert chosen is None
    assert delivered == []
    assert not [payload for kind, payload in events if kind == "loop.picked"]
    skipped = [
        (str(payload["external_id"]), str(payload["reason"]))
        for kind, payload in events
        if kind == "loop.skipped" and payload["external_id"] != "1"
    ]
    engine_reason = "the model engine 'claude' is still down"
    assert skipped == [("2", engine_reason), ("3", engine_reason)]


def _kept_draft(*, draft: bool) -> dict[str, object]:
    return {"headRefName": "dev-org/2-b", "body": "", "isDraft": draft, "labels": [{"name": PARTIAL_LABEL}]}


def _board_with(pr: dict[str, object]) -> list[BoardIssue]:
    held, ready = pr_claims([pr], branch_issue=lambda branch: "2" if branch == "dev-org/2-b" else "")
    issue = _slice("2", path="src/b.py")
    return [replace(issue, has_open_pr="2" in held, has_ready_pr="2" in ready)]


def test_a_kept_draft_marked_ready_holds_its_issue_from_a_retry() -> None:
    kept = _board_with(_kept_draft(draft=True))
    assert not kept[0].has_open_pr  # a kept draft leaves its issue pickable (issue #942)
    events: list[tuple[str, dict[str, object]]] = []
    delivered: list[str] = []
    loop = BoardLoop(
        fetch=lambda: _board_with(_kept_draft(draft=False)),
        deliver=lambda chosen: delivered.append(chosen.external_id),
        on_event=lambda kind, payload: events.append((kind, payload)),
    )

    assert loop.run_once() is None
    assert delivered == []
    skipped = {str(p["external_id"]): str(p["reason"]) for kind, p in events if kind == "loop.skipped"}
    assert "it already has an open PR" in skipped["2"]


class _StopGateway:
    def __init__(self) -> None:
        self.git = self

    def read_issue(self, external_id: str) -> dict[str, object]:
        return {"external_id": external_id, "state": "open"}

    def pull_request_v1(self, _external_id: str) -> dict[str, object]:
        return {"number": 2462, "state": "merged"}


def test_a_retry_whose_pr_merged_after_the_pick_stops_in_its_first_step() -> None:
    emitted: list[dict[str, object]] = []
    ended: list[dict[str, object]] = []
    runner = SimpleNamespace(
        gateway=_StopGateway(),
        _emit=emitted.append,
        _branch_for=lambda _task, _issue: "dev-org/2-b",
        ready_author_of=None,
        operator_login=None,
        _ensure_clean_workspace=lambda *_a, **_k: pytest.fail("the workspace step ran"),
        _emit_delivery_ended=lambda external_id, **kw: ended.append({"issue": external_id, **kw}),
    )
    task = SimpleNamespace(id="t-2", external_id="2")
    attempt = SimpleNamespace(id="a-2")

    with pytest.raises(DeliveryError, match="PR #2462 has merged"):
        vars(DeliveryRunner)["_prepare_claimed"](runner, {}, task, attempt)

    assert [event["event_type"] for event in emitted] == [DONE_ELSEWHERE_EVENT]
    assert ended[0]["step"] == "prepare"
