"""The running loop the work command builds mends a red pull request at its limit (issue #4808).

The real command wires the loop; only the board, GitHub's answer and the delivery are stand-ins.
"""

from __future__ import annotations

import argparse
import json
import subprocess
from dataclasses import replace
from typing import TYPE_CHECKING

from dev_org.core.board.loop import loop_handover
from dev_org.core.board.loop.board_loop.open_pr_limit import MEND_HEADING
from dev_org.core.board.loop.limits import DEFAULT_OPEN_PR_LIMIT
from dev_org.entries.commands import work
from dev_org.entries.commands.merge import merge_step_wiring
from dev_org.model.board.board import BoardIssue
from dev_org.service import settings
from dev_org.service.hosts import board_wiring, gh_app_run

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    import pytest

    from dev_org.core.board.loop.board_loop import BoardLoop


def _slice(number: str, **fields: object) -> BoardIssue:
    body = (
        "## Why\n\nNeeded.\n\n## Acceptance criteria\n\n- [ ] One.\n\n"
        f"## Expected files\n\n- src/f{number}.py\n\n## Depends on\n\n- nothing\n"
    )
    labels = frozenset({"ready", "type:delivery", "prio:2"})
    return BoardIssue(external_id=number, title=f"Issue {number}", labels=labels, body=body, **fields)  # type: ignore[arg-type]


def _board() -> list[BoardIssue]:
    """A board at the open pull request limit, and one new issue that must wait."""
    count = DEFAULT_OPEN_PR_LIMIT
    holders = [_slice(str(100 + n), has_open_pr=True, has_ready_pr=True) for n in range(count)]
    return [*holders, _slice("1")]


def _board_of_an_epic() -> list[BoardIssue]:
    """One open pull request, complete and red, whose issue is a part of an open epic."""
    slice_ = _slice("103", has_open_pr=True, has_ready_pr=True)
    epic = BoardIssue(external_id="50", title="The epic", labels=frozenset({"type:epic"}), body="## Why\n")
    return [replace(slice_, body=f"Part of epic #50\n\n{slice_.body}"), epic]


def _github_prs(command: list[str], **_: object) -> subprocess.CompletedProcess[str]:
    """GitHub's open pull requests: the one closing issue 103 is red, the rest green."""
    rows = [
        {
            "number": 200 + n,
            "isDraft": False,
            "body": f"Closes #{100 + n}",
            "createdAt": f"2026-12-{n + 1:02d}T00:00:00Z",
            "mergeable": "MERGEABLE",
            "statusCheckRollup": [{"conclusion": "FAILURE" if n == 3 else "SUCCESS"}],
        }
        for n in range(DEFAULT_OPEN_PR_LIMIT)
    ]
    return subprocess.CompletedProcess(command, 0, stdout=json.dumps(rows), stderr="")


def _one_look(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, board: Callable[[], list[BoardIssue]]
) -> list[BoardIssue]:
    """The issues the work command's own loop delivers after one look at ``board``."""
    file = tmp_path / "config.toml"
    file.write_text('[limits]\nlook_every = "7m"\nrunning_at_once = 2\n', encoding="utf-8")
    monkeypatch.setattr(settings, "PROJECT_SETTINGS_FILE", file)
    monkeypatch.setattr(work, "disk_has_room", lambda: True)
    monkeypatch.setattr(board_wiring, "ensure_loop_labels", lambda _repo: None)
    monkeypatch.setattr(merge_step_wiring, "step_and_timer", lambda *_: (None, None))
    monkeypatch.setattr(loop_handover, "claim", lambda: None)
    monkeypatch.setattr(gh_app_run, "run_gh", _github_prs)
    delivered: list[BoardIssue] = []

    def one_look(_args: argparse.Namespace, loop: BoardLoop) -> int:
        # The board and the lane are stand-ins; the pick and the stuck reader are as wired.
        loop.fetch, loop.keep_board, loop.held_issues = board, None, dict
        loop.deliver = delivered.append
        loop.run_once()
        return 0

    monkeypatch.setattr(work, "_run_loop", one_look)
    given = {"repo": "owner/repo", "loop": True, "interval": 0, "max_concurrent": None}
    assert work.work(argparse.Namespace(**given, max_cycles=1, dry_run=False)) == 0
    return delivered


def test_the_work_loop_at_the_limit_takes_the_red_prs_issue_as_a_mend(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    delivered = _one_look(monkeypatch, tmp_path, _board)
    assert [issue.external_id for issue in delivered] == ["103"]
    assert delivered[0].continues_own_pr
    assert f"{MEND_HEADING}\n\nPR #203 is" in delivered[0].body


def test_the_work_loop_mends_a_complete_red_pr_whose_issue_is_part_of_an_epic(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """On 2 January the red PR #6949 sat for two hours: its epic was not in the pick's pool (issue #6967)."""
    delivered = _one_look(monkeypatch, tmp_path, _board_of_an_epic)
    assert [issue.external_id for issue in delivered] == ["103"]
    assert f"{MEND_HEADING}\n\nPR #203 is" in delivered[0].body
