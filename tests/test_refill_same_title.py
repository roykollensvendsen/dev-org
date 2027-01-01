"""The refill drops a draft that repeats an open issue's title (issue #4082)."""

from __future__ import annotations

from dev_org.model.backlog.backlog_refill import Candidate, DraftMend, plan_mended
from dev_org.model.backlog.refill_titles import same_title, title_words
from dev_org.model.board.board import BoardIssue


def _body(epic: str, *files: str) -> str:
    listed = "\n".join(f"- {name}" for name in files)
    return (
        f"## Why\n\nStep 4 of epic #{epic}: x\n\n## Acceptance criteria\n\n- [ ] 1. It works.\n\n"
        f"## Expected files\n\n{listed}\n\n## Depends on\n\n- nothing\n"
    )


def _open(number: str, title: str, *files: str, epic: str = "3611") -> BoardIssue:
    """An open issue without ``type:delivery``, already being delivered, so the loop cannot pick it."""
    return BoardIssue(number, title, labels=frozenset({"in-progress"}), body=_body(epic, *files))


def _draft(title: str, *files: str, epic: str = "3611") -> Candidate:
    return Candidate(epic=epic, title=title, body=_body(epic, *files))


def _plan(open_issue: BoardIssue, draft: Candidate) -> tuple[list[str], list[str]]:
    plan = plan_mended([], [draft], lanes=1, mend=DraftMend(open_issues=(open_issue,)))
    return [c.title for c in plan.chosen], [why for _, why in plan.passed_over]


def test_a_draft_repeating_an_open_title_is_not_filed() -> None:
    standing = _open("GH-3956", "Needs you shows an idle spell that waits on the owner", "src/views/needs.py")
    draft = _draft("Needs you shows an idle spell only the owner can lift", "src/views/idle_spell.py")
    chosen, why = _plan(standing, draft)
    assert chosen == []
    assert why == ["open issue #3956 already says this"]
    assert title_words("The Owner's, idle spell!") == frozenset({"owner", "s", "idle", "spell"})


def test_a_different_relief_under_the_same_epic_is_still_filed() -> None:
    standing = _open("GH-3790", "The flow watch names the item blocking most issues", "src/flow/top.py")
    draft = _draft("The flow watch marks a blocking prerequisite ready", "src/flow/ready.py")
    assert _plan(standing, draft) == (["The flow watch marks a blocking prerequisite ready"], [])
    assert not same_title(draft.title, standing.title)


def test_the_same_title_under_another_epic_is_still_filed() -> None:
    standing = _open(
        "GH-3956", "Needs you shows an idle spell that waits on the owner", "src/a.py", epic="3322"
    )
    draft = _draft("Needs you shows an idle spell that waits on the owner", "src/b.py")
    assert _plan(standing, draft)[0] == [draft.title]


def test_a_title_of_only_stop_words_repeats_nothing() -> None:
    assert not same_title("the and of", "the and of")
