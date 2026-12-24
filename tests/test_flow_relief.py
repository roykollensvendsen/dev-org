"""The flow watch marks an idle spell's free top blocker ready (issue #3775)."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

import pytest

from dev_org.core.board import BoardIssue
from dev_org.core.flow.relief import RULE, SKIPPED, TopBlockerRelief
from dev_org.loop_wiring.flow_watch import top_blocker_relief

if TYPE_CHECKING:
    from pathlib import Path

WAITING = [f"GH-{number}" for number in range(3600, 3607)]

BODY = """## Why

Seven ready issues wait on this one, and a lane may take it once it is ready.

## Acceptance criteria

- [ ] 1. The first thing works and a test proves it.
- [ ] 2. The second thing works and a test proves it.

## Expected files

- src/dev_org/core/flow/relief.py

## Depends on

- #3300
"""


def _spell(blocker: str = "#3325") -> dict[str, object]:
    top = {"item": blocker, "count": len(WAITING), "issues": WAITING}
    return {"event_type": "flow.idle", "payload": {"waiting": WAITING, "top_blocker": top}}


def _blocker(**changes: object) -> BoardIssue:
    fields: dict[str, object] = {
        "external_id": "GH-3325",
        "title": "The blocker",
        "labels": frozenset({"type:delivery", "prio:2"}),
        "body": BODY,
        "dependencies": {"3300": "completed"},
    }
    fields.update(changes)
    return BoardIssue(**fields)  # type: ignore[arg-type]


class _Board:
    def __init__(self) -> None:
        self.added: list[tuple[str, str]] = []

    def add_issue_label(self, external_id: str, label: str) -> None:
        self.added.append((external_id, label))


def _relief(
    records: list[dict[str, object]], issue: BoardIssue, statuses: dict[str, str] | None = None
) -> tuple[TopBlockerRelief, list[str], list[tuple[str, dict[str, object]]]]:
    marked: list[str] = []
    events: list[tuple[str, dict[str, object]]] = []
    relief = TopBlockerRelief(
        read=lambda: records,
        issues=lambda: [issue],
        statuses=lambda: statuses or {},
        mark=marked.append,
        emit=lambda kind, payload: events.append((kind, payload)),
    )
    return relief, marked, events


def test_a_free_top_blocker_is_marked_ready_with_one_relieved_record() -> None:
    relief, marked, events = _relief([_spell()], _blocker())

    assert relief.step() == "#3325"

    assert marked == ["GH-3325"]
    assert [kind for kind, _ in events] == ["flow.relieved"]
    payload = events[0][1]
    assert (payload["rule"], payload["item"], payload["frees"]) == (RULE, "#3325", WAITING)


def test_a_blocker_with_an_open_dependency_is_left_alone() -> None:
    relief, marked, events = _relief([_spell()], _blocker(dependencies={"3300": "open"}))

    assert relief.step() is None
    assert marked == []
    assert events == [
        (SKIPPED, {"rule": "open_depends", "relief": RULE, "item": "#3325", "waiting": WAITING})
    ]


@pytest.mark.parametrize(
    ("issue", "statuses", "rule"),
    [
        (_blocker(labels=frozenset({"needs:human"})), {}, "needs_human"),
        (_blocker(body=BODY + "\nSee ADR-DEV-099.\n"), {"ADR-DEV-099": "Proposed"}, "decision_proposed"),
        (_blocker(body="## Why\n\nNo criteria here.\n"), {}, "slice_grammar"),
    ],
)
def test_a_held_top_blocker_is_skipped_naming_the_rule(
    issue: BoardIssue, statuses: dict[str, str], rule: str
) -> None:
    relief, marked, events = _relief([_spell()], issue, statuses)

    relief.step()
    relief.step()

    assert marked == []
    assert events == [(SKIPPED, {"rule": rule, "relief": RULE, "item": "#3325", "waiting": WAITING})]


def test_an_ended_spell_or_a_pull_request_is_not_relieved() -> None:
    ended, marked, _ = _relief([_spell(), {"event_type": "flow.idle_ended", "payload": {}}], _blocker())
    pull, pr_marked, _ = _relief([_spell("PR #3330")], _blocker())

    assert (ended.step(), pull.step()) == (None, None)
    assert marked == pr_marked == []


def test_a_replay_around_issue_3606_marks_3325_ready_once(tmp_path: Path) -> None:
    trace = tmp_path / "follow.jsonl"
    trace.write_text(json.dumps(_spell()) + "\n", encoding="utf-8")
    board = _Board()

    def emit(kind: str, payload: dict[str, object]) -> None:
        with trace.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps({"event_type": kind, "payload": payload}) + "\n")

    relief = top_blocker_relief(trace, lambda: [_blocker()], lambda: board, emit)
    relief.step()
    relief.step()

    relieved = [line for line in trace.read_text(encoding="utf-8").splitlines() if "flow.relieved" in line]
    assert board.added == [("GH-3325", "ready")]
    assert len(relieved) == 1
    assert json.loads(relieved[0])["payload"]["frees"] == WAITING
