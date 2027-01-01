"""A closed or merged red draft no longer holds its issue (issue #1545).

On 18 December the supervisor closed the red draft PR #1496 of issue #1440,
and the loop still skipped the issue for hours with "it already has an open
PR", because the red-draft register kept it. These tests close a held draft
on a fake gateway and watch the issue become pickable again.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.adapters.gateway.github_ci_handback import open_prs_on
from dev_org.core.merge.ci.ci_handback import DROPPED_EVENT, dropping_closed_drafts, holding_red_drafts
from dev_org.core.merge.drafts.ready_on_ci_round import WaitingDrafts
from dev_org.model.board.board import BoardIssue, pick

if TYPE_CHECKING:
    import pathlib
    from collections.abc import Callable


class FakeGitHub:
    """The open pull requests, as the gateway lists them."""

    def __init__(self, open_prs: list[str]) -> None:
        self.open = list(open_prs)
        self.fail = False

    def list_open_prs(self) -> list[dict[str, object]]:
        if self.fail:
            msg = "GitHub is down"
            raise RuntimeError(msg)
        return [{"number": number, "branch": f"devorg/{number}-x"} for number in self.open]

    def close(self, number: str) -> None:
        self.open.remove(number)


def _issue() -> BoardIssue:
    return BoardIssue(
        external_id="GH-1440",
        title="a delivery",
        labels=frozenset({"ready", "type:delivery", "prio:2"}),
        body=(
            "## Why\n\nNeeded.\n\n## Acceptance criteria\n\n- [ ] 1. It works.\n\n"
            "## Expected files\n\n- src/x.py\n\n## Depends on\n\n- nothing\n"
        ),
    )


def _wired(
    github: FakeGitHub, tmp_path: pathlib.Path
) -> tuple[WaitingDrafts, list[tuple[str, dict[str, object]]], Callable[[], list[BoardIssue]]]:
    register = WaitingDrafts(tmp_path / "waiting.json")
    register.hold_for_handback("1440", "1496")
    events: list[tuple[str, dict[str, object]]] = []
    board = holding_red_drafts(
        lambda: [_issue()],
        dropping_closed_drafts(
            register.handback_held,
            open_prs_on(lambda: github),
            register.release_handback,
            lambda name, payload: events.append((name, payload)),
        ),
    )
    return register, events, board


def test_closed_draft_frees_its_issue_at_the_next_look(tmp_path: pathlib.Path) -> None:
    github = FakeGitHub(["1496"])
    register, _events, board = _wired(github, tmp_path)

    held = board()
    assert held[0].has_open_pr
    assert pick(held) is None

    github.close("1496")
    freed = board()

    assert not freed[0].has_open_pr
    assert pick(freed) == freed[0]
    assert register.handback_issues() == frozenset()


def test_dropping_an_entry_writes_one_event_naming_pr_issue_and_reason(tmp_path: pathlib.Path) -> None:
    github = FakeGitHub(["1496"])
    _register, events, board = _wired(github, tmp_path)
    board()
    assert events == []

    github.close("1496")
    board()
    board()

    assert len(events) == 1
    name, payload = events[0]
    assert name == DROPPED_EVENT
    assert payload["pr"] == "1496"
    assert payload["issue"] == "1440"
    assert "closed or merged" in str(payload["reason"])


def test_a_failed_read_keeps_every_entry(tmp_path: pathlib.Path) -> None:
    github = FakeGitHub([])
    register, events, board = _wired(github, tmp_path)
    github.fail = True

    issues = board()

    assert issues[0].has_open_pr
    assert register.handback_issues() == frozenset({"1440"})
    assert events == []
