"""A sent-back PR is reworked even when its issue carries ``needs:split`` (issue #3541).

On 23 December PR #3345 (issue #3303) and PR #3358 (issue #3181) were sent
back with changes requested, but both issues carried ``needs:split`` and
#3303 had lost ``ready``, so the pick skipped them for eleven hours.
"""

from __future__ import annotations

from dev_org.core.board.loop.board_loop import BoardLoop
from dev_org.core.merge.gate.review_retry import Review, ReviewRetry, SentBack
from dev_org.core.plan.groom import split_evidence
from dev_org.model.board.board import BoardIssue, pick, slice_reasons
from dev_org.model.slices.released_split import for_rework

_BODY = (
    "## Why\n\nNeeded.\n\n## Acceptance criteria\n\n- [ ] One.\n\n"
    "## Expected files\n\n- src/dev_org/model/slices/released_split.py\n\n"
    "## Depends on\n\n- nothing\n"
)
_STOP = "stop after the pick"


def _issue(*labels: str, open_pr: bool = True) -> BoardIssue:
    return BoardIssue(
        "3303",
        "A split issue",
        labels=frozenset({"type:delivery", "prio:2", *labels}),
        body=_BODY,
        has_open_pr=open_pr,
        ready_by_operator="ready" in labels,
    )


def _sent_back(_: BoardIssue) -> SentBack:
    review = Review(state="CHANGES_REQUESTED", submitted_at="2026-12-23T12:09:00Z", body="Fix it.")
    return SentBack(pr="3345", review=review)


def test_a_sent_back_pr_on_a_split_issue_is_picked_for_the_rework() -> None:
    """The loop hands the rework to the engine though the issue says ``needs:split``."""
    issue = _issue("ready", "needs:split")
    delivered: list[BoardIssue] = []

    def deliver(chosen: BoardIssue) -> object:
        delivered.append(chosen)
        raise RuntimeError(_STOP)

    loop = BoardLoop(fetch=lambda: [issue], deliver=deliver)
    loop.review_retry = ReviewRetry(source=_sent_back)
    loop.run_once()

    assert [chosen.external_id for chosen in delivered] == ["3303"]
    assert "Fix it." in delivered[0].body


def test_a_rework_goes_on_after_the_loop_took_ready_away() -> None:
    """A sent-back issue that lost ``ready`` to the loop is picked again for its rework."""
    retry = ReviewRetry(source=_sent_back)
    seen = retry.reopen([_issue("needs:split")], started=set(), running=(), emit=lambda *_: None)

    assert slice_reasons(seen[0], seen) == []
    assert pick(seen) == seen[0]


def test_a_split_still_holds_a_fresh_delivery_with_no_open_pr() -> None:
    """Without an open PR sent back, ``needs:split`` keeps the issue out of the pick."""
    retry = ReviewRetry(source=_sent_back)
    seen = retry.reopen(
        [_issue("ready", "needs:split", open_pr=False)], started=set(), running=(), emit=lambda *_: None
    )

    assert "it must be split first" in slice_reasons(seen[0], seen)
    assert pick(seen) is None


def test_the_split_ask_never_takes_ready_from_an_issue_with_an_open_pr() -> None:
    """The evidence split, which takes ``ready`` off, leaves an issue with an open PR alone."""
    calls: list[tuple[str, str]] = []

    class _Board:
        def issue_comments(self, _: str) -> list[str]:
            return []

        def add_issue_label(self, issue: str, label: str) -> None:
            calls.append((issue, f"+{label}"))

        def remove_issue_label(self, issue: str, label: str) -> None:
            calls.append((issue, f"-{label}"))

    endings = {"3303": [object(), object()]}
    flags = split_evidence.flag_split_on_evidence(_Board(), [_issue("ready")], endings=endings)  # type: ignore[arg-type,dict-item]

    assert flags == []
    assert calls == []


def test_a_ready_someone_else_set_keeps_its_doubt_in_the_rework() -> None:
    """The rework view restores only a missing ``ready``, never trust in another's (DEL-R39)."""
    other = BoardIssue("3303", "t", labels=frozenset({"ready", "needs:split"}), ready_by_operator=False)

    assert not for_rework(other).ready_by_operator
    assert "needs:split" not in for_rework(other).labels
