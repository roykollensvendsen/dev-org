"""A draft the caller skipped while a rerun ran is asked for again (issue #4574).

On 27 December the sweep asked to draft PR #5163 at 13.47 UTC, red for 4395
seconds. A rerun had started at 13.46, so the draft step, which drafts only a
PR red right now, left it ready. The sweep still wrote ``ci.red_drafted`` and
counted it drafted on head 7903d7e, so it never asked again. The rerun failed
at 13.55, GitHub's timeline shows no draft after 13.04, and the stall watch
named the PR red and ready (``red-ready-pr``) at 14.32, after 31 minutes.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import TYPE_CHECKING, cast

from dev_org.core.ci_handback import FAILED_AGAIN_EVENT, RERUN_EVENT, _red_payload
from dev_org.core.ready_on_ci_round import WaitingDrafts
from dev_org.core.red_pr_sweep import DRAFTED_EVENT, RedPrSweep, noting
from dev_org.core.red_runs import RedRun
from dev_org.gateway.github_ci_handback import still_red_drafted_on

if TYPE_CHECKING:
    from pathlib import Path

    from dev_org.gateway.github_ci_handback import CiReader


def _at(text: str) -> datetime:
    return datetime.fromisoformat(f"2026-12-27T{text}+00:00")


_HEAD = "7903d7e87871537467448c11adc0488eb20f99b8"
#: The trace's red-CI events for PR #5163 on its head, in order.
_EVENTS = [(_at("13:46:16"), RERUN_EVENT), (_at("13:55:23"), FAILED_AGAIN_EVENT)]
#: The rerun ran on GitHub from its ask until it failed again.
_RERUNNING = (_at("13:46:16"), _at("13:55:23"))
#: The sweep's first look in the replay, the moment it wrote ``ci.red_drafted`` (red_s 4395).
_FIRST_LOOK = _at("13:47:14")
_RED_SINCE = _FIRST_LOOK - timedelta(seconds=4395)
#: The stall the watch opened (``flow.stalled`` in the trace).
_STALLED = _at("14:32:54")
#: The merge step runs the sweep every two minutes.
_PASS = timedelta(minutes=2)


class _Github5163:
    """PR #5163 on GitHub: red on one head, its checks running while the rerun ran."""

    def __init__(self, clock: dict[str, datetime]) -> None:
        self.clock = clock
        self.drafted: list[datetime] = []

    def list_open_prs(self) -> list[dict[str, object]]:
        return [{"number": "5163", "branch": "devorg/4289-every-pull-request-has-a-copy", "head_sha": _HEAD}]

    def checks_in_progress(self, *, pr: str) -> bool:
        del pr
        return _RERUNNING[0] <= self.clock["at"] < _RERUNNING[1]

    def failed_check_jobs(self, *, pr: str) -> list[dict[str, object]]:
        del pr
        return [{"name": "checks (3.14)", "head_sha": _HEAD, "run_id": "52116480220"}]

    def mark_pr_draft(self, pr: str) -> None:
        del pr
        self.drafted.append(self.clock["at"])


def _replayed(tmp_path: Path) -> tuple[list[datetime], list[str]]:
    """Replay PR #5163 from the sweep's 13.47 look to the stall; answer GitHub's drafts and the events."""
    clock = {"at": _FIRST_LOOK}
    register = WaitingDrafts(tmp_path / "w.json")
    register.note_red("5163@red_since", str(_RED_SINCE.timestamp()))
    note = noting(lambda *_: None, register)
    note(RERUN_EVENT, _red_payload(RedRun(pr="5163", check="checks (3.14)", run_id="1", head_sha=_HEAD)))
    github = _Github5163(clock)
    emitted: list[str] = []

    def now() -> float:
        return clock["at"].timestamp()

    sweep = RedPrSweep(
        lambda: [("4289", "5163")],  # the verdict the sweep read, as it named the PR red at 13.47
        lambda event, _payload: emitted.append(event),
        register=register,
        clock=now,
        draft=still_red_drafted_on(lambda: cast("CiReader", github)),
    )
    events = [item for item in _EVENTS if item[0] > _FIRST_LOOK]
    while clock["at"] <= _STALLED:
        while events and events[0][0] <= clock["at"]:
            payload = _red_payload(RedRun(pr="5163", check="checks (3.14)", run_id="1", head_sha=_HEAD))
            note(events.pop(0)[1], payload)
        sweep()
        clock["at"] += _PASS
    return github.drafted, emitted


def test_the_replayed_pr_5163_is_drafted_on_github_before_red_ready_pr_names_it(tmp_path: Path) -> None:
    """AC1: replaying the trace, the skipped draft is asked again and lands once the rerun failed."""
    drafted, _emitted = _replayed(tmp_path)
    assert drafted, "the sweep never drafted PR #5163 on GitHub before the stall"
    assert _RERUNNING[1] <= drafted[0] < _STALLED


def test_a_skipped_draft_writes_no_drafted_event(tmp_path: Path) -> None:
    """The trace said ``ci.red_drafted`` for a draft that never happened; one event now, for the real one."""
    drafted, emitted = _replayed(tmp_path)
    assert emitted.count(DRAFTED_EVENT) == len(drafted) == 1


def test_a_draft_step_that_answers_nothing_counts_as_drafted(tmp_path: Path) -> None:
    """A caller written before issue #4574 answers nothing; its draft still counts, once."""
    asked: list[str] = []
    sweep = RedPrSweep(
        lambda: [("1", "7")],
        lambda *_: None,
        register=WaitingDrafts(tmp_path / "w.json"),
        clock=iter([0.0, 3600.0, 3720.0]).__next__,
        draft=asked.append,
    )
    sweep()
    sweep()
    sweep()
    assert asked == ["7"]
