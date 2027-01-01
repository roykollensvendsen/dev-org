"""A red ready pull request is drafted past the limit even when merges keep restarting the loop (issue #4390).

On 25 December PR #4276 stayed red and ready for 55 minutes. Twelve merges
restarted the loop in that time, each under 11 minutes apart, and each
restart forgot when the sweep first saw the PR red, so the 30 minute limit
never passed.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import TYPE_CHECKING

from dev_org.core.merge.ci import red_pr_sweep
from dev_org.core.merge.ci.red_pr_sweep import RedPrSweep
from dev_org.core.merge.drafts.ready_on_ci_round import WaitingDrafts

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

#: The ``loop.merge`` records of issue #4390's evidence; each merge restarted the loop.
_MERGES = [
    "16:17:29", "16:21:06", "16:26:49", "16:28:37", "16:39:12", "16:50:14",
    "16:51:44", "17:01:11", "17:08:12", "17:12:41", "17:23:31", "17:24:52",
]  # fmt: skip
_SINCE = datetime.fromisoformat("2026-12-25T16:17:29+00:00")
#: The finding: PR #4276 red while ready for 55 minutes from the evidence's start.
_FOUND = _SINCE + timedelta(minutes=55)
#: The merge step runs the sweep every two minutes.
_PASS = timedelta(minutes=2)

_Events = list[tuple[str, dict[str, object]]]


def _restarts() -> list[datetime]:
    return [datetime.fromisoformat(f"2026-12-25T{at}+00:00") for at in _MERGES]


def _moments() -> list[datetime]:
    """Every two-minute pass and every restart from the PR's first red pass to the finding."""
    passes = [_SINCE + _PASS * step for step in range(int((_FOUND - _SINCE) / _PASS) + 1)]
    return sorted({*passes, *_restarts(), _FOUND})


def _replayed(register_for: Callable[[], WaitingDrafts]) -> tuple[list[str], _Events]:
    """PR #4276 red throughout; a fresh sweep at each merge, over the register ``register_for`` gives."""
    now = {"at": _SINCE}
    drafted: list[str] = []
    events: _Events = []

    def clock() -> float:
        return now["at"].timestamp()

    def sweep_now() -> RedPrSweep:
        return RedPrSweep(
            lambda: [("4250", "4276")],
            lambda event, payload: events.append((event, payload)),
            register=register_for(),
            clock=clock,
            draft=drafted.append,
        )

    sweep = sweep_now()
    for at in _moments():
        now["at"] = at
        if at in _restarts():
            sweep = sweep_now()
        sweep()
    return drafted, events


def test_the_replayed_merges_draft_pr_4276_once_past_the_limit(tmp_path: Path) -> None:
    """AC1/AC2: across the evidence's twelve restarts, PR #4276 is drafted once, 30 minutes after red."""
    drafted, events = _replayed(lambda: WaitingDrafts(tmp_path / "w.json"))
    assert drafted == ["4276"]
    assert [p for e, p in events if e == red_pr_sweep.DRAFTED_EVENT] == [{"pr": "4276", "red_s": 30 * 60}]


def test_without_the_kept_moment_the_restarts_never_draft(tmp_path: Path) -> None:
    """The replay can fail: a register lost on each restart never lets the limit pass, as on 25 December."""
    count = iter(range(len(_MERGES) + 1))
    drafted, _events = _replayed(lambda: WaitingDrafts(tmp_path / f"w{next(count)}.json"))
    assert drafted == []


def test_a_pull_request_green_again_starts_a_fresh_clock(tmp_path: Path) -> None:
    """A PR that went green is forgotten in the register, so its next red spell waits out the limit again."""
    register = WaitingDrafts(tmp_path / "w.json")
    now = {"at": 0.0}
    red = {"on": True}
    drafted: list[str] = []
    sweep = RedPrSweep(
        lambda: [("1", "7")] if red["on"] else [],
        lambda *_: None,
        register=register,
        clock=lambda: now["at"],
        every_s=60.0,
        draft=drafted.append,
    )
    sweep()
    now["at"], red["on"] = 600.0, False
    sweep()
    now["at"], red["on"] = 1200.0, True
    sweep()
    restarted = RedPrSweep(
        sweep.source, sweep.emit, register=register, clock=lambda: now["at"], draft=drafted.append
    )
    now["at"] = 1200.0 + 25 * 60
    restarted()
    assert drafted == []
