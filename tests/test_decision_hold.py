"""Work under a decision record the owner has not accepted waits for the owner (issue #3493)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.model.backlog.backlog_refill import Candidate, DraftMend, plan_mended
from dev_org.model.backlog.decision_hold import read_statuses, to_hold, to_release
from dev_org.model.board.board import BoardIssue

if TYPE_CHECKING:
    from pathlib import Path

_BODY = (
    "## Why\n\nMoves code under ADR-DEV-043.\n\n## Acceptance criteria\n\n- [ ] 1. It works.\n\n"
    "## Expected files\n\n- src/dev_org/core/x.py\n\n## Depends on\n\n- nothing\n"
)


def _record(folder: Path, status: str) -> dict[str, str]:
    folder.mkdir(exist_ok=True)
    text = (
        f"# ADR-DEV-043: The core owns contracts\n\n## Status\n\n{status} on 2026-12-23.\n\n## Context\n\nx\n"
    )
    (folder / "ADR-DEV-043-core-owns-adapter-contracts.md").write_text(text, encoding="utf-8")
    return read_statuses(folder)


def _refill_files(statuses: dict[str, str]) -> list[str]:
    mend = DraftMend(decisions=tuple(statuses.items()))
    plan = plan_mended([], [Candidate(epic="100", title="Move it", body=_BODY)], lanes=1, mend=mend)
    assert all("ADR-DEV-043" in why for _, why in plan.passed_over)
    return [candidate.title for candidate in plan.chosen]


def test_refill_holds_a_draft_under_a_proposed_record_until_accepted(tmp_path: Path) -> None:
    assert _refill_files(_record(tmp_path / "decisions", "Proposed")) == []
    assert _refill_files(_record(tmp_path / "decisions", "Accepted")) == ["Move it"]


def test_draft_under_an_epic_naming_a_proposed_record_waits(tmp_path: Path) -> None:
    statuses = _record(tmp_path / "decisions", "Proposed")
    epic = BoardIssue("GH-100", "epic", labels=frozenset({"type:epic"}), body="Built under ADR-DEV-043.")
    plain = _BODY.replace("under ADR-DEV-043", "")
    mend = DraftMend(decisions=tuple(statuses.items()), open_issues=(epic,))
    plan = plan_mended([epic], [Candidate(epic="100", title="Move", body=plain)], lanes=1, mend=mend)
    assert plan.chosen == ()
    assert "waits for the owner to accept ADR-DEV-043" in plan.passed_over[0][1]


def test_ready_issue_is_held_then_released_once_the_record_is_accepted(tmp_path: Path) -> None:
    ready = BoardIssue("GH-1", "move", labels=frozenset({"ready"}), body=_BODY)
    held = [(issue.external_id, why) for issue, why in to_hold([ready], _record(tmp_path / "d", "Proposed"))]
    assert held == [("GH-1", "waits for the owner to accept ADR-DEV-043")]
    waiting = BoardIssue("GH-1", "move", labels=frozenset({"needs:human"}), body=_BODY)
    assert to_release([waiting], _record(tmp_path / "d", "Proposed")) == []
    assert to_release([waiting], _record(tmp_path / "d", "Accepted")) == [waiting]
