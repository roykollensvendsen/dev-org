"""The loop never picks an epic or an issue without ``ready`` (BOARD-R14, issue #5995).

Each test writes a folder board, one JSON file per issue, reads it the way
``--repo local:<dir>`` does, and runs one look of the board loop on it.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.adapters.gateway.local import LocalBoard
from dev_org.core.board.loop.board_loop import BoardLoop
from dev_org.service.board.stored_board_wiring import fetch_open_issues

if TYPE_CHECKING:
    from pathlib import Path

    from dev_org.model.board.board import BoardIssue

_BODY = (
    "## Why\n\nNeeded.\n\n## Acceptance criteria\n\n- [ ] One.\n\n"
    "## Expected files\n\n- src/file_{number}.py\n\n## Depends on\n\n- nothing\n"
)

#: The three issues of the board: a ready epic, a slice without ``ready``, a ready slice.
_ISSUES = {
    "1": ("A ready epic", ["ready", "type:epic", "prio:1"]),
    "2": ("An unready slice", ["type:delivery", "prio:1"]),
    "3": ("A ready slice", ["ready", "type:delivery", "prio:2"]),
}


def _folder_board(directory: Path, numbers: list[str]) -> str:
    """Write the named issues to a folder board and return the loop's ``--repo`` for it."""
    board = LocalBoard(directory)
    for number in numbers:
        title, labels = _ISSUES[number]
        fields: dict[str, object] = {
            "external_id": number,
            "internal_id": number,
            "title": title,
            "state": "Open",
            "labels": labels,
            "body": _BODY.format(number=number),
        }
        board.save_issue(number, fields)
    return f"local:{directory}"


def _one_look(repo: str) -> tuple[BoardIssue | None, list[str], dict[str, str]]:
    """Run one look; return the pick, the issues delivered, and why each skipped issue waits."""
    delivered: list[str] = []
    skipped: dict[str, str] = {}

    def on_event(event_type: str, payload: dict[str, object]) -> None:
        if event_type == "loop.skipped":
            skipped[str(payload["external_id"])] = str(payload["reason"])

    loop = BoardLoop(
        fetch=lambda: fetch_open_issues(repo),
        deliver=lambda chosen: delivered.append(chosen.external_id),
        on_event=on_event,
    )
    return loop.run_once(), delivered, skipped


def test_one_look_picks_only_the_ready_slice(tmp_path: Path) -> None:
    chosen, delivered, skipped = _one_look(_folder_board(tmp_path, ["1", "2", "3"]))

    assert chosen is not None
    assert chosen.external_id == "3"
    assert delivered == ["3"]
    assert skipped == {"1": "it is an epic, not a delivery", "2": "it is not labelled ready"}


def test_a_board_of_an_epic_and_an_unready_slice_picks_nothing_and_says_why(tmp_path: Path) -> None:
    chosen, delivered, skipped = _one_look(_folder_board(tmp_path, ["1", "2"]))

    assert chosen is None
    assert delivered == []
    assert skipped == {"1": "it is an epic, not a delivery", "2": "it is not labelled ready"}
