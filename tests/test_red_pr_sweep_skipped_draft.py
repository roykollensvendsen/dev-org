"""A draft the caller skipped while checks ran is asked for again (issue #4574).

On 27 December the sweep asked to draft PR #5163 at 13.47 UTC, red for 4395
seconds. A rerun had started at 13.46, so the draft step, which drafts only a
PR red right now, left it ready. The sweep still wrote ``ci.red_drafted`` and
counted it drafted on head 7903d7e, so it never asked again. The rerun failed
at 13.55, GitHub's timeline shows no draft after 13.04, and the stall watch
named the PR red and ready (``red-ready-pr``) at 14.32, after 31 minutes.

PR #5080 went the same way that morning: the sweep wrote ``ci.red_drafted`` at
08.58 while the checks of its new head 432c909 ran, GitHub shows no draft
between 08.52 and 10.13, and the watch named it at 09.39.

PR #4518, the issue's own trace, is replayed here too, through the real
draft step: its new head reran from 00.58 until it failed at 01.10 on 26
December, and the watch named it at 01.56.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, cast

import pytest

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


@dataclass(frozen=True)
class _Case:
    """One pull request's trace: its head, when its checks ran, the sweep's skipped look, and the stall."""

    issue: str
    pr: str
    head: str
    running: tuple[datetime, datetime]
    first_look: datetime
    red_s: int
    stalled: datetime

    def red_since(self) -> datetime:
        return self.first_look - timedelta(seconds=self.red_s)

    def payload(self) -> dict[str, object]:
        return _red_payload(RedRun(pr=self.pr, check="checks (3.14)", run_id="1", head_sha=self.head))


#: PR #5163: a rerun asked at 13.46.16 ran until it failed again at 13.55.23.
PR_5163 = _Case(
    "4289",
    "5163",
    "7903d7e87871537467448c11adc0488eb20f99b8",
    (_at("13:46:16"), _at("13:55:23")),
    _at("13:47:14"),
    4395,
    _at("14:32:54"),
)
#: PR #5080: its new head was made ready at 08.52.15 and its checks ran until they failed at 09.07.05.
PR_5080 = _Case(
    "5008",
    "5080",
    "432c9093b02c31c387e654af26b00668fd4e1085",
    (_at("08:52:15"), _at("09:07:05")),
    _at("08:58:38"),
    6624,
    _at("09:39:23"),
)
#: PR #4518 on 26 December: red since 23.50.26, its new head reran from 00.58.12 until it failed at 01.10.43.
PR_4518 = _Case(
    "4486",
    "4518",
    "68f0b517f7d13f5363ceee5104321883848af7dc",
    (
        datetime.fromisoformat("2026-12-26T00:58:12+00:00"),
        datetime.fromisoformat("2026-12-26T01:10:43+00:00"),
    ),
    datetime.fromisoformat("2026-12-26T00:58:12+00:00"),
    4066,
    datetime.fromisoformat("2026-12-26T01:56:20+00:00"),
)
#: The merge step runs the sweep every two minutes.
_PASS = timedelta(minutes=2)


class _Github:
    """The pull request on GitHub: red on one head, its checks running for a while."""

    def __init__(self, case: _Case, clock: dict[str, datetime]) -> None:
        self.case = case
        self.clock = clock
        self.drafted: list[datetime] = []

    def list_open_prs(self) -> list[dict[str, object]]:
        return [{"number": self.case.pr, "branch": f"devorg/{self.case.issue}-x", "head_sha": self.case.head}]

    def checks_in_progress(self, *, pr: str) -> bool:
        del pr
        return self.case.running[0] <= self.clock["at"] < self.case.running[1]

    def failed_check_jobs(self, *, pr: str) -> list[dict[str, object]]:
        del pr
        return [{"name": "checks (3.14)", "head_sha": self.case.head, "run_id": "1"}]

    def mark_pr_draft(self, pr: str) -> None:
        del pr
        self.drafted.append(self.clock["at"])


def _replayed(case: _Case, tmp_path: Path) -> tuple[list[datetime], list[str]]:
    """Replay from the sweep's skipped look to the stall; answer GitHub's drafts and the sweep's events."""
    clock = {"at": case.first_look}
    register = WaitingDrafts(tmp_path / "w.json")
    register.note_red(f"{case.pr}@red_since", str(case.red_since().timestamp()))
    note = noting(lambda *_: None, register)
    note(RERUN_EVENT, case.payload())
    github = _Github(case, clock)
    emitted: list[str] = []

    def now() -> float:
        return clock["at"].timestamp()

    sweep = RedPrSweep(
        lambda: [(case.issue, case.pr)],  # the verdict the sweep read, as it named the PR red
        lambda event, _payload: emitted.append(event),
        register=register,
        clock=now,
        draft=still_red_drafted_on(lambda: cast("CiReader", github)),
    )
    failed = False
    while clock["at"] <= case.stalled:
        if not failed and clock["at"] >= case.running[1]:
            failed = True
            note(FAILED_AGAIN_EVENT, case.payload())
        sweep()
        clock["at"] += _PASS
    return github.drafted, emitted


@pytest.mark.parametrize("case", [PR_4518, PR_5163, PR_5080], ids=["pr-4518", "pr-5163", "pr-5080"])
def test_the_replayed_pr_is_drafted_on_github_before_red_ready_pr_names_it(
    case: _Case, tmp_path: Path
) -> None:
    """AC1: replaying the trace, the skipped draft is asked again and lands once the checks failed."""
    drafted, _emitted = _replayed(case, tmp_path)
    assert drafted, f"the sweep never drafted PR #{case.pr} on GitHub before the stall"
    assert case.running[1] <= drafted[0] < case.stalled


def test_a_skipped_draft_writes_no_drafted_event(tmp_path: Path) -> None:
    """The trace said ``ci.red_drafted`` for a draft that never happened; one event now, for the real one."""
    drafted, emitted = _replayed(PR_5163, tmp_path)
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
