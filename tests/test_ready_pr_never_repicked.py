"""An issue whose ready pull request is open is never picked again (issue #1116).

On 16 December issue #1110 had its ready PR #1112 open, yet a fresh loop
picked it: another candidate shared a file with it, and the interference gate
routed the work to the "holder" because it had an open PR, as if that PR were
a draft to continue. The delivery then kept the branch's work aside and
restarted it from main. A ready PR now never makes its issue a holder to
advance, and a delivery stops before it restarts a branch a ready PR holds.
"""

from __future__ import annotations

import dataclasses
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from tests.test_board_loop import issue

from dev_org.adapters.gateway.github_sent_back import CONFLICT_MARK, sent_back_source
from dev_org.core.board.loop.board_loop import BoardLoop
from dev_org.core.delivery.steps.delivery.tests.test_delivery import (
    FakeBoard,
    FakeGateway,
    FakeGit,
)
from dev_org.core.merge.ci.ci_handback import CiHandback
from dev_org.core.merge.drafts.ready_pr_guard import (
    holds_ready_pr,
    ready_pr_at,
    ready_pr_on_branch,
    ready_withheld,
)
from dev_org.core.merge.gate.review_retry import CONFLICT_EVENT, Review, ReviewRetry, SentBack
from dev_org.core.observe.flow.flow.diagnosis import diagnose
from dev_org.model.board.board import BoardIssue, pick
from dev_org.model.board.board_holds import pr_claims
from dev_org.model.results.red_runs import RedRun

if TYPE_CHECKING:
    from collections.abc import Mapping


def _branch_issue(branch: str) -> str:
    return branch.removeprefix("devorg/").split("-", 1)[0] if branch.startswith("devorg/") else ""


#: PR #1112 as GitHub listed it: ready, on the delivery branch, closing #1110.
_READY_PR = {
    "number": 1112,
    "headRefName": "devorg/1110-a-fetch-that-loses-a-ref-lock",
    "body": "Fixes the fetch.\n\nCloses #1110",
    "isDraft": False,
    "labels": [],
}


def _board(holder_body: str) -> list[BoardIssue]:
    """Issue #1110 held by its ready PR, and a candidate sharing its file."""
    held, ready = pr_claims([_READY_PR], branch_issue=_branch_issue)
    shared = issue("1109", body="- src/dev_org/core/delivery/attempts/fetch_retry.py\n")
    holder = dataclasses.replace(
        issue("1110", body=holder_body), has_open_pr="1110" in held, has_ready_pr="1110" in ready
    )
    return [shared, holder]


def test_a_ready_pr_claims_its_issue_by_branch_and_body() -> None:
    """The board read marks the issue both held and held by a ready PR."""
    held, ready = pr_claims([_READY_PR], branch_issue=_branch_issue)
    assert held == {"1110"}
    assert ready == {"1110"}
    draft = {**_READY_PR, "isDraft": True}
    assert pr_claims([draft], branch_issue=_branch_issue)[1] == frozenset()


def test_a_ready_pr_holder_is_never_advanced() -> None:
    """The overlap gate reports the hold and never routes to a ready PR's issue."""
    board = _board("- src/dev_org/core/delivery/attempts/fetch_retry.py\n")
    skips: list[tuple[str, str]] = []
    chosen = pick(board, peers=board, on_skip=lambda i, why: skips.append((i.external_id, why)))
    assert chosen is None
    assert skips == [("1109", "its expected files are held by #1110, with no live path to advance")]


def test_a_fresh_loop_never_picks_the_ready_pr_issue_after_its_body_changes() -> None:
    """A loop just after a restart hand-off, with the body edited between looks."""
    shared = "- src/dev_org/core/delivery/attempts/fetch_retry.py\n"
    bodies = [shared, shared + "- tests/x.py\n"]
    started: list[str] = []

    def deliver(chosen: BoardIssue) -> None:
        started.append(chosen.external_id)

    for body in bodies:
        board = _board(body)
        loop = BoardLoop(fetch=lambda board=board: board, deliver=deliver, on_event=lambda *_: None)
        loop.run_once()
    assert "1110" not in started


class _ReadyPrGateway(FakeGateway):
    """A gateway double whose open pull requests include a ready one on ``branch``."""

    def __init__(self, *, branch: str, draft: bool) -> None:
        super().__init__(board=FakeBoard(title="Improve the docs"), git=FakeGit())
        self._prs = [{"number": "1112", "branch": branch, "draft": draft}]

    def list_open_prs(self) -> list[dict[str, object]]:
        return list(self._prs)


def test_the_guard_finds_only_a_ready_pr_on_the_branch() -> None:
    """A draft or another branch's PR does not stop the restart."""
    mine = "devorg/1-a"
    assert ready_pr_on_branch(_ReadyPrGateway(branch=mine, draft=False), branch=mine) == "1112"
    assert ready_pr_on_branch(_ReadyPrGateway(branch=mine, draft=True), branch=mine) is None
    assert ready_pr_on_branch(_ReadyPrGateway(branch="devorg/2-b", draft=False), branch=mine) is None
    assert ready_pr_on_branch(object(), branch=mine) is None


#: The head of PR #1187 (issue #282) on 18 December, which carried a conflict send-back.
_HEAD_1187 = "ed96b1edba7f5f1b849a8a732973b926979243d6"


class _ReadyPrWithConflict:
    """PR #1187 as GitHub showed it: open, with an unanswered conflict send-back."""

    def __init__(self, *, draft: bool) -> None:
        self.draft = draft

    def list_open_prs(self) -> list[dict[str, object]]:
        branch = "devorg/282-unique-decision-numbers"
        return [{"number": "1187", "branch": branch, "draft": self.draft, "head_sha": _HEAD_1187}]

    def pr_reviews(self, *, pr: str) -> list[dict[str, object]]:
        assert pr == "1187"
        return []

    def issue_comments(self, external_id: str) -> list[str]:
        assert external_id == "1187"
        return [f"{CONFLICT_MARK}{_HEAD_1187} -->\nThis PR conflicts with main."]


def _issue_282(*, ready: bool) -> BoardIssue:
    body = "- decisions/README.md\n"
    return dataclasses.replace(issue("282", body=body), has_open_pr=True, has_ready_pr=ready)


def _picks_over_fresh_loops(*, draft: bool, runs: int) -> list[str]:
    """One fresh loop per look, as the hub ran them at 01:03, 01:26 and 01:41."""
    started: list[str] = []
    github = _ReadyPrWithConflict(draft=draft)

    def deliver(chosen: BoardIssue) -> None:
        started.append(chosen.external_id)

    for _ in range(runs):
        loop = BoardLoop(
            fetch=lambda: [_issue_282(ready=not draft)], deliver=deliver, on_event=lambda *_: None
        )
        loop.review_retry = ReviewRetry(source=sent_back_source(lambda: github))
        loop.run_once()
    return started


def test_a_held_send_back_names_why_it_waits() -> None:
    """A change request on a ready PR waits for a person; a conflict never says so (issue #1673)."""
    assert "changes_requested" in ready_withheld("1633", "CHANGES_REQUESTED")
    assert "a person acts" not in ready_withheld("1633", "CONFLICT")


def test_a_draft_sent_back_for_a_conflict_is_still_picked_again() -> None:
    """The guard leaves the draft path alone: a draft is work the engine continues."""
    assert _picks_over_fresh_loops(draft=True, runs=1) == ["282"]


def test_a_release_remembered_from_before_the_pr_turned_ready_is_dropped() -> None:
    """A send-back answered while the PR was a draft no longer clears the issue's flags."""
    sent = SentBack(pr="1187", review=Review(state="CONFLICT", submitted_at=_HEAD_1187))
    answered: dict[str, object] = {"282": sent}
    assert holds_ready_pr(_issue_282(ready=True), answered)
    assert answered == {}
    assert not holds_ready_pr(_issue_282(ready=False), {"282": sent})


def test_issue_1550s_repick_with_ready_pr_1633_is_refused_on_a_fresh_loop_run() -> None:
    """Issue #1770: one conflict head on ready PR #1633 releases issue #1550 only once."""
    held = dataclasses.replace(issue("1550"), has_open_pr=True, has_ready_pr=True)
    sent = SentBack(pr="1633", review=Review(state="CONFLICT", submitted_at="abc123"), event=CONFLICT_EVENT)
    tried: set[tuple[str, str, str]] = set()
    picks: list[str] = []
    for _run in range(4):  # four fresh loop runs, as between 01.50 and 02.58 UTC on 19 December
        retry = ReviewRetry(source=lambda _issue: sent, conflicts_tried=tried)
        seen = retry.reopen([held], started=set(), running=[], emit=lambda *_: None)
        picks += [i.external_id for i in seen if not i.has_ready_pr]
    assert picks == ["1550"]
    pushed = SentBack(pr="1633", review=Review(state="CONFLICT", submitted_at="def456"), event=CONFLICT_EVENT)
    retry = ReviewRetry(source=lambda _issue: pushed, conflicts_tried=tried)
    assert not retry.reopen([held], started=set(), running=[], emit=lambda *_: None)[0].has_ready_pr


def _end_1550(at: str, **payload: object) -> dict[str, object]:
    """One ``delivery.ended`` of issue #1550 as the trace keeps it."""
    return {
        "event_type": "delivery.ended",
        "task_id": "t-GH-1550",
        "occurred_at": at,
        "payload": {"issue": "GH-1550", **payload},
    }


def _night_of_1550(*, closed: bool) -> list[dict[str, object]]:
    """Issue #1550 from PR #1633's opening on 18 December to the four picks on 19 December."""
    ready = {"step": "opened", "pr_opened": True, "draft": False, "pr": "1633"}
    records = [_end_1550("2026-12-18T16:37:34+00:00", **ready)]
    if closed:  # PR #1633 closed at 22.02 UTC; every later delivery ended without it
        records.append(_end_1550("2026-12-18T22:24:03+00:00", step="opened", pr_opened=True, draft=True))
        records.append(_end_1550("2026-12-19T02:37:02+00:00", step="opened", pr_opened=False))
    records.extend(
        {
            "event_type": "loop.picked",
            "task_id": "t-GH-1550",
            "occurred_at": f"2026-12-19T{at}+00:00",
            "payload": {"external_id": "1550"},
        }
        for at in ("02:50:45", "02:58:26", "03:49:49", "04:18:33")
    )
    return records


def _repicks(records: list[dict[str, object]]) -> list[object]:
    since = datetime(2026, 12, 19, 2, 37, 25, tzinfo=UTC)
    result = diagnose(records, since=since, until=since + timedelta(hours=2))
    return [f for f in result.findings if f.kind == "repicked-with-ready-pr"]


def test_issue_1550s_picks_after_pr_1633_closed_are_not_re_picks_of_a_ready_pr() -> None:
    """Issue #1783: an old ready end does not make a later pick a re-pick of a ready PR."""
    assert _repicks(_night_of_1550(closed=True)) == []
    still_ready = _repicks(_night_of_1550(closed=False))
    assert [f.issues for f in still_ready] == [(1550,)]  # type: ignore[attr-defined]


def test_only_the_latest_end_before_a_pick_says_its_pr_is_ready() -> None:
    """The guard reads the issue's last end before the pick, whatever order the trace gives."""
    opened = datetime(2026, 12, 18, 16, 37, tzinfo=UTC)
    failed = datetime(2026, 12, 19, 2, 37, tzinfo=UTC)
    pick = datetime(2026, 12, 19, 2, 50, tzinfo=UTC)
    ends = [(failed, "no-pr", None), (opened, "ready", "1633")]
    assert ready_pr_at(ends, pick) is None
    assert ready_pr_at(ends, failed) == "1633"
    assert ready_pr_at([], pick) is None


def test_the_loop_picks_issue_1550_only_once_pr_1633_is_no_longer_ready() -> None:
    """The board read decides: an open ready PR holds the issue, a closed one does not."""
    picked: list[str] = []
    for ready in (True, False):
        held = dataclasses.replace(issue("1550"), has_open_pr=ready, has_ready_pr=ready)
        loop = BoardLoop(
            fetch=lambda held=held: [held],
            deliver=lambda chosen: picked.append(chosen.external_id),
            on_event=lambda *_: None,
        )
        loop.run_once()
        assert picked == ([] if ready else ["1550"])


def _night_of_1729(*, merged: bool) -> list[dict[str, object]]:
    """Issue #1729: PR #1740 ready at 00.09 UTC, merged at 00.18, the issue picked at 09.28."""
    records: list[dict[str, object]] = [
        {
            "event_type": "delivery.ended",
            "task_id": "t-GH-1729",
            "occurred_at": "2026-12-19T00:09:38+00:00",
            "payload": {
                "issue": "GH-1729",
                "step": "opened",
                "pr_opened": True,
                "draft": False,
                "pr": "1740",
            },
        },
        {
            "event_type": "loop.picked",
            "task_id": "t-GH-1729",
            "occurred_at": "2026-12-19T09:28:40.857655+00:00",
            "payload": {"external_id": "1729"},
        },
    ]
    if merged:
        records.append(
            {
                "event_type": "pr.merged",
                "task_id": "t-GH-1729",
                "occurred_at": "2026-12-19T00:18:25+00:00",
                "payload": {"pr": 1740, "merge_commit": "abc", "by": "dev-org"},
            }
        )
    return records


def test_issue_1729s_pick_after_pr_1740_merged_is_not_a_re_pick_of_a_ready_pr() -> None:
    """Issue #1841: a pull request merged before the pick no longer holds its reopened issue."""
    since = datetime(2026, 12, 19, 7, 45, 28, tzinfo=UTC)
    result = diagnose(_night_of_1729(merged=True), since=since, until=since + timedelta(hours=2))
    assert [f for f in result.findings if f.kind == "repicked-with-ready-pr"] == []
    unmerged = diagnose(_night_of_1729(merged=False), since=since, until=since + timedelta(hours=2))
    assert [f.issues for f in unmerged.findings if f.kind == "repicked-with-ready-pr"] == [(1729,)]


def test_a_pr_merged_after_the_pick_still_counts_as_ready_then() -> None:
    """Only a merge before the pick releases the issue; a later one does not rewrite the past."""
    opened = datetime(2026, 12, 19, 0, 9, tzinfo=UTC)
    pick = datetime(2026, 12, 19, 9, 28, tzinfo=UTC)
    ends = [(opened, "ready", "1740")]
    assert ready_pr_at(ends, pick, {"1740": datetime(2026, 12, 19, 0, 18, tzinfo=UTC)}) is None
    assert ready_pr_at(ends, pick, {"1740": datetime(2026, 12, 19, 10, 0, tzinfo=UTC)}) == "1740"
    assert ready_pr_at(ends, pick) == "1740"


#: Issue #3320's records on 23 December, as the trace holds them.
_OPENED_3341 = ("10:31:56", "delivery.ended", {"step": "opened", "pr_opened": True, "pr": "3341"})
_HANDED_BACK_3341 = ("10:43:34", "ci.handback", {"external_id": "3320", "pr": "3341"})
_PICKED_3320 = ("11:08:26", "loop.picked", {"external_id": "3320"})


def _repicks_of_3320(*events: tuple[str, str, Mapping[str, object]]) -> list[object]:
    """The ``picks`` evidence of each ready-PR finding in issue #3368's window."""
    records = [
        {
            "event_type": kind,
            "task_id": "t-GH-3320",
            "occurred_at": f"2026-12-23T{at}+00:00",
            "payload": payload,
        }
        for at, kind, payload in events
    ]
    until = datetime(2026, 12, 23, 11, 20, 17, tzinfo=UTC)
    result = diagnose(records, since=until - timedelta(hours=2), until=until)
    return [f.evidence["picks"] for f in result.findings if f.kind == "repicked-with-ready-pr"]


def test_issue_3320s_pick_is_a_re_pick_only_without_the_red_ci_hand_back() -> None:
    """Issue #3368: the pick answered PR #3341's hand-back; the same pick without one is named."""
    assert _repicks_of_3320(_OPENED_3341, _HANDED_BACK_3341, _PICKED_3320) == []
    named = [["picked 2026-12-23T11:08:26+00:00 with PR #3341 ready"]]
    assert _repicks_of_3320(_OPENED_3341, _PICKED_3320) == named


def test_one_hand_back_allows_one_pick() -> None:
    """A second pick on the same hand-back is a re-pick, and so is one after a new ready end."""
    again = ("11:15:00", "loop.picked", {"external_id": "3320"})
    named = [["picked 2026-12-23T11:15:00+00:00 with PR #3341 ready"]]
    assert _repicks_of_3320(_OPENED_3341, _HANDED_BACK_3341, _PICKED_3320, again) == named
    fixed = ("11:12:00", *_OPENED_3341[1:])
    assert _repicks_of_3320(_OPENED_3341, _HANDED_BACK_3341, _PICKED_3320, fixed, again) == named


def _looks_at_3320(reds: list[RedRun | None]) -> list[int]:
    """How often the loop has picked issue #3320 after each look, given PR #3341's red run at it."""
    picked: list[str] = []
    counts: list[int] = []
    look: list[RedRun | None] = [None]
    held = dataclasses.replace(issue("3320"), has_open_pr=True, has_ready_pr=True)
    loop = BoardLoop(
        fetch=lambda: [held],
        deliver=lambda chosen: picked.append(chosen.external_id),
        on_event=lambda *_: None,
    )
    step = CiHandback(source=lambda _issue: look[0], give_up=lambda _red: None, rerun=lambda _red: None)
    loop.review_retry = ReviewRetry(source=step)
    for red in reds:
        look[0] = red
        loop.run_once()
        counts.append(len(picked))
    return counts


def test_the_loop_picks_ready_pr_3341s_issue_only_once_its_check_failed_twice() -> None:
    """A ready PR holds its issue while green or rerun; its second red run allows one pick."""
    first = RedRun(pr="3341", check="checks (3.14)", run_id="51310232238", head_sha="72fffec", attempt="1")
    second = dataclasses.replace(first, attempt="2")
    assert _looks_at_3320([None, None, None]) == [0, 0, 0]
    assert _looks_at_3320([None, first, second, second, None]) == [0, 0, 1, 1, 1]


#: Issue #3307's records from 23 to 24 December, as the trace holds them.
_HANDED_BACK_3390 = ("2026-12-23T18:21:36", "ci.handback", {"external_id": "3307", "pr": "3390"})
_PICKED_FOR_3390 = ("2026-12-23T18:22:10", "loop.picked", {"external_id": "3307"})
_OPENED_3390 = (
    "2026-12-23T18:33:24",
    "delivery.ended",
    {"issue": "GH-3307", "step": "opened", "pr_opened": True, "draft": False, "pr": "3390"},
)
_DROPPED_3390 = ("2026-12-24T06:50:08", "ci.handback_dropped", {"pr": "3390", "issue": "3307"})
_PICKED_3307 = ("2026-12-24T07:53:30", "loop.picked", {"external_id": "3307"})


def _repicks_of_3307(*events: tuple[str, str, Mapping[str, object]]) -> list[object]:
    """The ``picks`` evidence of each ready-PR finding in issue #3677's window."""
    records = [
        {"event_type": kind, "task_id": "t-GH-3307", "occurred_at": f"{at}+00:00", "payload": payload}
        for at, kind, payload in events
    ]
    since = datetime(2026, 12, 24, 7, 6, 24, tzinfo=UTC)
    result = diagnose(records, since=since, until=since + timedelta(hours=2))
    return [f.evidence["picks"] for f in result.findings if f.kind == "repicked-with-ready-pr"]


def test_issue_3307s_pick_after_pr_3390_closed_is_not_a_re_pick_of_a_ready_pr() -> None:
    """Issue #3677: PR #3390 closed before the pick, so the pick at 07.53 UTC was a fresh start."""
    night = (_HANDED_BACK_3390, _PICKED_FOR_3390, _OPENED_3390)
    assert _repicks_of_3307(*night, _DROPPED_3390, _PICKED_3307) == []
    named = [["picked 2026-12-24T07:53:30+00:00 with PR #3390 ready"]]
    assert _repicks_of_3307(*night, _PICKED_3307) == named


def test_a_pr_closed_by_any_of_the_loops_steps_is_no_longer_ready() -> None:
    """Each closing event the trace records releases the issue; one after the pick does not."""
    night = (_HANDED_BACK_3390, _PICKED_FOR_3390, _OPENED_3390)
    for kind in ("merge.superseded_closed", "merge.dead_draft_closed", "delivery.draft_closed"):
        closed = ("2026-12-24T06:46:11", kind, {"pr": "3390"})
        assert _repicks_of_3307(*night, closed, _PICKED_3307) == []
    late = ("2026-12-24T08:00:00", *_DROPPED_3390[1:])
    assert _repicks_of_3307(*night, _PICKED_3307, late) != []


def _look_at_3307(*, ready: bool, picked: list[str]) -> None:
    """One loop run over a board where issue #3307 is held by ready PR #3390, or no longer."""
    held = dataclasses.replace(issue("3307"), has_open_pr=ready, has_ready_pr=ready)
    BoardLoop(
        fetch=lambda: [held],
        deliver=lambda chosen: picked.append(chosen.external_id),
        on_event=lambda *_: None,
    ).run_once()


def test_the_loop_refuses_issue_3307_while_pr_3390_is_open_and_ready() -> None:
    """The board read holds issue #3307 while PR #3390 is ready; once it is closed, one pick follows."""
    picked: list[str] = []
    for ready in (True, True, False):
        _look_at_3307(ready=ready, picked=picked)
    assert picked == ["3307"]


#: PR #3931's red run on 25 December, already rerun once, as the loop read it at 02.06 UTC.
_RED_3931 = RedRun(pr="3931", check="checks (3.14)", run_id="51700980226", head_sha="592f1c4", attempt="2")


def _picks_of_3920(held: list[dict[str, str]]) -> list[str]:
    """The picks of issue #3920 over one look per ``held`` answer, with PR #3931 ready and red."""
    picked: list[str] = []
    answers = iter(held)
    board = dataclasses.replace(issue("3920"), has_open_pr=True, has_ready_pr=True)
    loop = BoardLoop(
        fetch=lambda: [board],
        deliver=lambda chosen: picked.append(chosen.external_id),
        on_event=lambda *_: None,
        held_issues=lambda: next(answers),
    )
    step = CiHandback(source=lambda _issue: _RED_3931, give_up=lambda _red: None, rerun=lambda _red: None)
    loop.review_retry = ReviewRetry(source=step)
    for _ in held:
        loop.run_once()
    return picked


def test_issue_3920s_repick_after_a_release_given_while_a_session_held_it_is_refused() -> None:
    """Issue #4067: the release given while the draining loop ran it no longer frees issue #3920."""
    draining = {"3920": "draining loop 3917795"}
    assert _picks_of_3920([draining, {}, {}]) == []
    assert _picks_of_3920([{}]) == ["3920"]


def test_issue_4315_with_ready_pr_4332_and_no_hand_back_is_never_picked() -> None:
    """Issue #4391: with PR #4332 ready and nothing handed back, no look picks issue #4315."""
    picked: list[str] = []
    board = dataclasses.replace(issue("4315"), has_open_pr=True, has_ready_pr=True)
    loop = BoardLoop(
        fetch=lambda: [board],
        deliver=lambda chosen: picked.append(chosen.external_id),
        on_event=lambda *_: None,
    )
    loop.review_retry = ReviewRetry(source=lambda _issue: None)
    for _ in range(3):
        loop.run_once()
    assert picked == []


#: Issue #4315's records on 25 December: each delivery ended with PR #4332 ready,
#: and the red-PR sweep drafted it at 17.17 and 17.50 UTC, before the picks it led to.
_ENDED_4332: dict[str, object] = {"step": "opened", "pr_opened": True, "pr": "4332", "draft": False}
_EVENING_4315: list[tuple[str, str, Mapping[str, object]]] = [
    ("16:53:04", "delivery.ended", _ENDED_4332),
    ("17:17:09", "ci.red_drafted", {"pr": "4332", "red_s": 1841}),
    ("17:31:14", "loop.picked", {"external_id": "4315"}),
    ("17:43:35", "delivery.ended", _ENDED_4332),
    ("17:50:52", "ci.red_drafted", {"pr": "4332", "red_s": 1809}),
    ("18:00:33", "loop.picked", {"external_id": "4315"}),
]


def _repicks_of_4315(events: list[tuple[str, str, Mapping[str, object]]]) -> list[object]:
    """The ``picks`` evidence of each ready-PR finding in issue #4391's window."""
    until = datetime(2026, 12, 25, 18, 16, 3, tzinfo=UTC)
    records = [
        {"event_type": kind, "task_id": "t-GH-4315", "occurred_at": f"2026-12-25T{at}Z", "payload": p}
        for at, kind, p in events
    ]
    found = diagnose(records, since=until - timedelta(hours=2), until=until).findings
    return [f.evidence["picks"] for f in found if f.kind == "repicked-with-ready-pr"]


def test_issue_4315s_picks_after_pr_4332_was_drafted_are_not_re_picks() -> None:
    """Issue #4391: a pick after the sweep drafted PR #4332 mends it; without the drafts it is a re-pick."""
    assert _repicks_of_4315(_EVENING_4315) == []
    undrafted = [event for event in _EVENING_4315 if event[1] != "ci.red_drafted"]
    assert _repicks_of_4315(undrafted) == [
        [
            "picked 2026-12-25T17:31:14+00:00 with PR #4332 ready",
            "picked 2026-12-25T18:00:33+00:00 with PR #4332 ready",
        ]
    ]


#: The red-PR sweep's hand-back of drafted PR #4332, as a send-back the loop may answer.
_RED_4332 = SentBack(pr="4332", review=Review(state="CI_FAILED", submitted_at=""), event="ci.handback")


def _look_at_4315(*, ready: bool, picked: list[str]) -> None:
    """One fresh loop run seeing PR #4332 ready, or drafted and handed back by the sweep."""
    board = [dataclasses.replace(issue("4315"), has_open_pr=True, has_ready_pr=ready)]
    loop = BoardLoop(
        fetch=lambda: board,
        deliver=lambda chosen: picked.append(chosen.external_id),
        on_event=lambda *_: None,
    )
    sent = None if ready else _RED_4332
    loop.review_retry = ReviewRetry(source=lambda _issue: sent)
    loop.run_once()


def _loop_picks_4315(looks: list[bool]) -> list[str]:
    """The picks of issue #4315 over one look per entry, ``True`` meaning PR #4332 is ready."""
    picked: list[str] = []
    for ready in looks:
        _look_at_4315(ready=ready, picked=picked)
    return picked


def test_the_loop_picks_issue_4315_only_while_the_sweep_holds_pr_4332_as_a_draft() -> None:
    """Issue #4391: over the evening's looks, only the two after a draft pick; ready looks refuse."""
    # 16.55 ready, 17.20 drafted, 17.45 ready, 17.55 drafted, 18.05 ready again
    looks = [True, False, True, False, True]
    assert _loop_picks_4315(looks) == ["4315", "4315"]
    assert _loop_picks_4315([True] * 5) == []


def test_a_draft_before_the_latest_ready_end_leaves_the_pr_ready() -> None:
    """Issue #4391: PR #4332 drafted, then delivered ready again, is ready at the next pick."""
    drafted_at = datetime(2026, 12, 25, 17, 17, tzinfo=UTC)
    ended_at = datetime(2026, 12, 25, 17, 43, tzinfo=UTC)
    pick_at = datetime(2026, 12, 25, 17, 45, tzinfo=UTC)
    ends = [(ended_at, "ready", "4332")]
    assert ready_pr_at(ends, pick_at, drafted={"4332": [drafted_at]}) == "4332"
    assert ready_pr_at(ends, pick_at, drafted={"4332": [pick_at - timedelta(minutes=1)]}) is None


def test_a_delivery_that_ends_ready_uses_up_a_release_given_while_it_ran() -> None:
    """The loop's own delivery of issue #3920 ends ready; a release from mid-run frees nothing after."""
    picked: list[str] = []
    board = [issue("3920")]
    loop = BoardLoop(fetch=lambda: board, deliver=lambda _chosen: None, on_event=lambda *_: None)
    loop.review_retry = ReviewRetry(source=lambda _issue: None)
    sent = SentBack(pr="3931", review=Review(state="CI_FAILED", submitted_at=""), event="ci.handback")

    def deliver(chosen: BoardIssue) -> dict[str, object]:
        picked.append(chosen.external_id)
        vars(loop)["_started"].discard(chosen.external_id)  # what a release beside the look leaves
        assert loop.review_retry is not None
        loop.review_retry.answered[chosen.external_id] = sent
        board[0] = dataclasses.replace(chosen, has_open_pr=True, has_ready_pr=True)
        return {"pr": "3931", "draft": False}

    loop.deliver = deliver
    for _ in range(3):
        loop.run_once()
    assert picked == ["3920"]


def test_a_lane_delivery_that_ends_ready_uses_up_a_release_given_while_it_ran() -> None:
    """The running loop's lanes, as on 25 December: issue #3920 is picked once over three cycles."""
    picked: list[str] = []
    board = [issue("3920")]
    loop = BoardLoop(fetch=lambda: list(board), deliver=lambda _chosen: None, on_event=lambda *_: None)
    loop.review_retry = ReviewRetry(source=lambda _issue: None)
    sent = SentBack(pr="3931", review=Review(state="CI_FAILED", submitted_at=""), event="ci.handback")

    def deliver(chosen: BoardIssue) -> dict[str, object]:
        picked.append(chosen.external_id)
        vars(loop)["_started"].discard(chosen.external_id)  # what a release beside the look leaves
        assert loop.review_retry is not None
        loop.review_retry.answered[chosen.external_id] = sent
        board[0] = dataclasses.replace(chosen, has_open_pr=True, has_ready_pr=True)
        return {"pr": "3931", "draft": False}

    def lanes_finish(_seconds: float) -> None:
        for thread in list(vars(loop)["_threads"].values()):
            thread.join(timeout=10)

    loop.deliver = deliver
    loop.run(max_cycles=3, sleep=lanes_finish, interval_s=0)
    lanes_finish(0)
    assert picked == ["3920"]


#: Issue #3786's records on 25 December: PR #4156 ended ready, merged at 09.42 UTC,
#: and the trace wrote the merge only after the 09.43 pick (issue #4172).
_OPENED_4156 = ("09:16:48", "delivery.ended", {"step": "opened", "pr_opened": True, "pr": "4156"})
_PICKED_3786 = ("09:43:07", "loop.picked", {"external_id": "3786"})
_CLOSED_3786 = (
    "09:43:57",
    "delivery.ended",
    {"reason": "no new PR for issue #GH-3786: the issue is closed; the work stays on its branch"},
)
_MERGED_4156 = ("09:44:57", "pr.merged", {"pr": 4156})


def test_issue_3786s_pick_after_pr_4156_merged_unrecorded_is_not_a_re_pick() -> None:
    """Issue #4172: a pick whose delivery found the PR merged is no re-pick of a ready PR."""
    until = datetime(2026, 12, 25, 10, 3, 10, tzinfo=UTC)

    def repicks(*events: tuple[str, str, Mapping[str, object]]) -> list[tuple[int, ...]]:
        records = [
            {"event_type": kind, "task_id": "t-GH-3786", "occurred_at": f"2026-12-25T{at}Z", "payload": p}
            for at, kind, p in events
        ]
        found = diagnose(records, since=until - timedelta(hours=2), until=until).findings
        return [f.issues for f in found if f.kind == "repicked-with-ready-pr"]

    assert repicks(_OPENED_4156, _PICKED_3786, _CLOSED_3786, _MERGED_4156) == []
    assert repicks(_OPENED_4156, _PICKED_3786) == [(3786,)]
