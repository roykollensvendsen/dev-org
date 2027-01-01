"""A pull request made ready again on a new red head is drafted again (issue #4574).

The sweep drafted PR #4518 at 00.28 UTC on 26 December. Its engine pushed a
new head and made the PR ready; that head failed its one rerun at 01.10 and
stayed red. The sweep still counted the PR as drafted, so the stall watch
named it red and ready (``red-ready-pr``) at 01.56, after 36 minutes.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import TYPE_CHECKING

from dev_org.core.merge.ci.ci_handback import FAILED_AGAIN_EVENT, RERUN_EVENT, _red_payload
from dev_org.core.merge.ci.red_pr_sweep import RedPrSweep, noting
from dev_org.core.merge.drafts.ready_on_ci_round import WaitingDrafts
from dev_org.model.results.red_runs import RedRun

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path


def _at(text: str) -> datetime:
    return datetime.fromisoformat(f"2026-12-{text}+00:00")


_OLD, _NEW = "bfc8c2c89af48102beff03cc669f56a44b71e068", "68f0b517f7d13f5363ceee5104321883848af7dc"
#: The trace's red-CI events for PR #4518, each noting the head it was about.
_EVENTS = [
    (_at("25T23:38:25"), RERUN_EVENT, _OLD),
    (_at("25T23:50:26"), FAILED_AGAIN_EVENT, _OLD),
    (_at("26T00:20:16"), FAILED_AGAIN_EVENT, _OLD),
    (_at("26T00:58:12"), RERUN_EVENT, _NEW),
    (_at("26T01:10:43"), FAILED_AGAIN_EVENT, _NEW),
    (_at("26T01:40:43"), FAILED_AGAIN_EVENT, _NEW),
]
#: When PR #4518 was red with nothing running: the old head, then the new one until the next push.
_RED = [(_at("25T23:50:26"), _at("26T00:51:00")), (_at("26T01:10:43"), _at("26T02:33:39"))]
#: The stall the watch opened for the new head (``flow.stalled`` in the trace excerpt).
_STALLED = _at("26T01:56:20")
#: The merge step runs the sweep every two minutes.
_PASS = timedelta(minutes=2)


def _red(at: datetime) -> bool:
    return any(start <= at < end for start, end in _RED)


def _hand_made(head: str) -> dict[str, object]:
    """The few fields of a red-CI event the sweep reads."""
    return {"pr": "4518", "head_sha": head}


def _handed_back(head: str) -> dict[str, object]:
    """The red-CI event as the hand-back step really writes it for PR #4518's failed run."""
    return _red_payload(RedRun(pr="4518", check="checks (3.14)", run_id="1", head_sha=head))


def _replayed(
    register: WaitingDrafts, payload: Callable[[str], dict[str, object]] = _hand_made
) -> list[datetime]:
    """Replay the trace from the first red moment to the stall; answer when the sweep drafted the PR."""
    now = {"at": _at("25T23:50:26")}
    drafted: list[datetime] = []
    note = noting(lambda *_: None, register)

    def clock() -> float:
        return now["at"].timestamp()

    sweep = RedPrSweep(
        lambda: [("4486", "4518")] if _red(now["at"]) else [],
        lambda *_: None,
        register=register,
        clock=clock,
        draft=lambda _pr: drafted.append(now["at"]),
    )
    events = list(_EVENTS)
    while now["at"] <= _STALLED:
        while events and events[0][0] <= now["at"]:
            _when, event, head = events.pop(0)
            note(event, payload(head))
        sweep()
        now["at"] += _PASS
    return drafted


def test_the_replayed_pr_4518_is_drafted_again_on_its_new_head_before_the_stall(tmp_path: Path) -> None:
    """AC1: replaying the trace, PR #4518's new red head is drafted before ``red-ready-pr`` names it."""
    drafted = _replayed(WaitingDrafts(tmp_path / "w.json"))
    assert len(drafted) == 2
    assert drafted[0] < _at("26T00:51:00")
    assert _at("26T01:10:43") <= drafted[1] < _STALLED


def test_the_hand_back_events_of_pr_4518_relieve_red_ready_pr_before_the_stall(tmp_path: Path) -> None:
    """AC1: the hand-back step's own events name the head, so the replayed new red head is drafted again."""
    drafted = _replayed(WaitingDrafts(tmp_path / "w.json"), _handed_back)
    assert len(drafted) == 2
    assert _at("26T01:10:43") <= drafted[1] < _STALLED


def test_a_draft_kept_before_the_head_was_named_counts_for_the_kept_head(tmp_path: Path) -> None:
    """A register note written before issue #4574 names no head; the PR is not drafted again on that head."""
    register = WaitingDrafts(tmp_path / "w.json")
    register.note_red("7@red_since", "0.0 drafted")
    register.note_red("7@head", _OLD)
    drafted: list[str] = []
    sweep = RedPrSweep(
        lambda: [("1", "7")], lambda *_: None, register=register, clock=lambda: 3600.0, draft=drafted.append
    )
    sweep()
    assert drafted == []
