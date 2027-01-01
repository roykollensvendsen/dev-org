"""``dev-org show`` counts an epic's children in the progress line's words (issue #6381).

BOARD-R34 writes ``1 of 10 done. 9 open, over the cap of 8.`` on the
epic's progress line, and BOX-R5 asks every surface to tell the same
story in the same words. These tests read an epic through the show path
(``show_object`` then ``human_view``) and compare it with the line.
"""

from __future__ import annotations

from datetime import UTC, datetime

from dev_org.core.board.issues.show import show_object
from dev_org.core.plan.spec import epic
from dev_org.entries.commands.status.show_render import human_view

_EPIC = 100
_WHEN = datetime(2026, 12, 31, 12, 0, tzinfo=UTC)


def _child(number: int, *, done: bool) -> dict[str, object]:
    """One child row as the board reads it."""
    return {
        "external_id": str(number),
        "title": f"Child {number}",
        "body": f"Part of epic #{_EPIC}\n",
        "state": "closed" if done else "open",
        "closed_as": "completed" if done else "",
    }


def _rows(done: int, still_open: int) -> list[dict[str, object]]:
    """An epic's children: ``done`` closed ones, then ``still_open`` open ones."""
    states = [True] * done + [False] * still_open
    return [_child(101 + index, done=state) for index, state in enumerate(states)]


def _shown(rows: list[dict[str, object]], *, cap: int | None = None) -> str:
    """What ``dev-org show <epic>`` prints, with the cap changed when asked."""
    obj = show_object({"title": "The epic", "labels": ["type:epic"]}, issue=_EPIC, rows=rows)
    if cap is not None:
        children = obj["children"]
        assert isinstance(children, dict)
        children["cap"] = cap
    return human_view(str(_EPIC), obj)


def _progress_line(rows: list[dict[str, object]], *, cap: int = epic.CAP) -> str:
    """The epic's progress line, without its bold marks."""
    children = epic.children_from(rows, epic=_EPIC)
    done, total, open_count = epic.counts(children)
    line = epic.render_progress_line(
        done, total, open_count=open_count, cap=cap, when=_WHEN, change="#101 is done."
    )
    return line.replace("**", "")


def test_show_names_an_epic_over_its_cap_as_the_progress_line_does() -> None:
    """Ten children, one done: show prints the progress line's own words."""
    rows = _rows(1, 9)
    words = "1 of 10 done. 9 open, over the cap of 8."
    assert words in _shown(rows)
    assert _progress_line(rows).startswith(words + " Last change")


def test_a_changed_cap_changes_show_and_the_progress_line_together() -> None:
    """With the cap at 5, six open children are over it on both surfaces."""
    rows = _rows(1, 6)
    words = "1 of 7 done. 6 open, over the cap of 5."
    assert words in _shown(rows, cap=5)
    assert _progress_line(rows, cap=5).startswith(words + " Last change")
    assert "over the cap" not in _shown(rows)


def test_an_epic_at_or_under_its_cap_shows_no_cap_words() -> None:
    """Eight open children (at the cap) or fewer: show prints only the count."""
    for still_open in (epic.CAP, 3):
        shown = _shown(_rows(1, still_open))
        assert f"children     1 of {still_open + 1} done.\n" in shown
        assert "cap" not in shown
