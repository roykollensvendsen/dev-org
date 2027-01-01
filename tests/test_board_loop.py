"""Board loop: pick a clear eligible issue and deliver it, one at a time.

Issue #104's loop (src/dev_org/core/board_loop.py) periodically fetches the
open issues, chooses one clear eligible delivery, and runs it through the
delivery runner — never two starts for the same issue, and auditable through
events. Those guarantees are proven here with a double fetch/select/deliver,
so the rhythm and the safety are verified without any external dependency.
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import pathlib
import subprocess
import tempfile
import threading
import time
import tomllib
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

import pytest
from tests.loop_lanes import then, wait_for_lanes

from dev_org import cli
from dev_org.adapters.gateway.local import LocalBoard
from dev_org.core.board.loop.board_loop import (
    CHECKS_BROKEN_AFTER,
    CHECKS_BROKEN_RECOVERY_S,
    ENGINE_RECOVERY_S,
    ENGINE_UNHEALTHY_AFTER,
    BoardLoop,
    CheckoutStaleError,
    CheckoutStatus,
)
from dev_org.core.merge.steps.merge import MergePolicy, MergeService
from dev_org.core.observe.log.log import FileLogStore, LoopLog
from dev_org.entries.commands import ready_check as ready_check_module
from dev_org.entries.commands.work import workspace_round
from dev_org.model.board.board import (
    BoardIssue,
    dependency_states,
    eligible,
    open_dependencies,
    pick,
    select,
    slice_reasons,
)
from dev_org.model.board.board_states import BoardUnreadableError, BoardWriteError
from dev_org.service.board import stuck_pr_wiring
from dev_org.service.hosts import board_wiring, hub_facts
from dev_org.service.loop import checkout_staleness, loop_control, service
from dev_org.service.loop.loop_wiring import merge_pass

if TYPE_CHECKING:
    from collections.abc import Callable


def issue(number: str, **kwargs: object) -> BoardIssue:
    """A board issue with the given fields, defaults for the rest.

    The labels and body of a slice are always present (one type, one
    priority, ``ready``, and a BOARD-R4 body with expected files), so a
    run-of-the-mill delivery is a slice; a test pinning another gate (an
    epic, an open PR) still reaches that gate.
    """
    labels = set(kwargs.get("labels", ()))  # type: ignore[arg-type]
    labels.add("ready")
    if not any(label.startswith("type:") for label in labels):
        labels.add("type:delivery")
    if not any(label.startswith("prio:") for label in labels):
        labels.add("prio:2")
    body = str(kwargs.get("body", "- src/x.py\n"))
    depends = kwargs.get("depends", ())
    if "## Why" not in body:
        files = [line[2:] for line in body.splitlines() if line.startswith("- ")] or ["src/x.py"]
        depends_lines = "\n".join(f"- #{number}" for number in depends) or "- nothing"  # type: ignore[union-attr]
        body = (
            "## Why\n\nNeeded.\n\n## Acceptance criteria\n\n- [ ] One.\n- [ ] Two.\n\n"
            "## Expected files\n\n"
            + "\n".join(f"- {path}" for path in files)
            + f"\n\n## Depends on\n\n{depends_lines}\n"
        )
    return BoardIssue(
        external_id=number,
        title=f"issue {number}",
        labels=frozenset(labels),
        has_open_pr=bool(kwargs.get("has_open_pr", False)),
        has_branch=bool(kwargs.get("has_branch", False)),
        body=body,
        dependencies=kwargs.get("dependencies", {}),  # type: ignore[arg-type]
    )


class Recorded:
    """A deliver double that records which issues it started and the events."""

    def __init__(self) -> None:
        """Start with no deliveries and no events."""
        self.started: list[str] = []
        self.events: list[tuple[str, dict[str, object]]] = []

    def deliver(self, chosen: BoardIssue) -> str:
        """Record the delivery and return a fake PR number."""
        self.started.append(chosen.external_id)
        return f"PR-{chosen.external_id}"

    def on_event(self, event_type: str, payload: dict[str, object]) -> None:
        """Record one loop event."""
        self.events.append((event_type, payload))


def make_loop(issues: list[BoardIssue]) -> tuple[BoardLoop, Recorded, list[float]]:
    """A loop over a fixed board, with recorded deliveries, events, and sleeps."""
    recorded = Recorded()
    sleeps: list[float] = []
    loop = BoardLoop(
        fetch=lambda: list(issues),
        deliver=recorded.deliver,
        on_event=recorded.on_event,
    )
    return loop, recorded, sleeps


def run_with(loop: BoardLoop, sleeps: list[float], *, max_cycles: int) -> int:
    """Run the loop with an injected recording sleep and return deliveries."""
    return loop.run(max_cycles=max_cycles, sleep=then(sleeps.append), interval_s=60)


def test_the_loop_picks_and_delivers_the_one_clear_issue():
    loop, recorded, sleeps = make_loop([issue("1", labels=("type:delivery",))])

    deliveries = run_with(loop, sleeps, max_cycles=1)

    assert deliveries == 1
    assert recorded.started == ["1"]


def test_the_loop_runs_its_merge_pass_once_per_cycle():
    """t-GH-462 AC1: the loop's merge pass is one of its own steps per round.

    The loop runs a merge pass every cycle — before it picks new work — so it
    merges its own green deliveries (rebasing a BEHIND one, one PR at a time)
    without a separate night-watch process. Each cycle runs the pass exactly
    once; the events name the pass for the audit trail.
    """
    merges: list[object] = []
    recorded = Recorded()
    loop = BoardLoop(
        fetch=lambda: [issue("1")],
        deliver=recorded.deliver,
        on_event=recorded.on_event,
        merge_pass=lambda: merges.append("ran") or "ok",
        blockage_check=lambda: True,
    )

    run_with(loop, [], max_cycles=2)

    assert len(merges) == 2  # once per cycle
    types = [event_type for event_type, _ in recorded.events]
    assert types.count("loop.merge") == 2
    assert types.count("loop.blockage") == 2


def test_the_loop_runs_no_merge_pass_when_none_is_wired():
    """The merge pass is an optional contract: a loop without it works as before.

    ``merge_pass`` being None means the loop does no merging at all — nothing
    runs and no merge events are emitted — so embedders that do not drive a
    promotion surface keep the old behaviour (ADR-DEV-012, an optional hook).
    """
    loop, recorded, sleeps = make_loop([issue("1")])

    deliveries = run_with(loop, sleeps, max_cycles=1)

    assert deliveries == 1
    assert not any(event_type == "loop.merge" for event_type, _ in recorded.events)


def test_a_raising_merge_pass_never_stops_the_loop():
    """t-GH-462 AC4: a failed merge pass is journaled, the cycle carries on.

    Merging is a promotion step, never a reason the loop cannot pick or
    deliver: a pass that raises is recorded as ``loop.merge_failed`` and the
    selection still runs, so a gh hiccup does not silently stop the night.
    """
    recorded = Recorded()
    loop = BoardLoop(
        fetch=lambda: [issue("1")],
        deliver=recorded.deliver,
        on_event=recorded.on_event,
        merge_pass=lambda: (_ for _ in ()).throw(RuntimeError("gh is unreachable")),
    )

    deliveries = run_with(loop, [], max_cycles=1)

    assert deliveries == 1
    assert recorded.started == ["1"]
    assert any(event_type == "loop.merge_failed" for event_type, _ in recorded.events)


class _StaleDraftGateway:
    """A release-capable gateway double for the stale-draft loop regression."""

    def __init__(self) -> None:
        self.released: list[str] = []
        self.tag = "partial/829/20261209T120000Z"

    def list_open_prs(self):
        return []

    def release_partial_pr(self, *, pr: str, branch: str, head_sha: str, issue: str) -> str:
        del branch, head_sha, issue  # the double records only which draft it released
        self.released.append(pr)
        return self.tag


def test_the_loop_drives_release_of_a_stale_partial_within_its_merge_step() -> None:
    """t-GH-829 AC1: the loop's merge step releases a stale partial and it surfaces.

    The loop runs a real merge pass each cycle, so a stale partial draft is
    released (tag, close, branch removal) through that step and the outcome
    rides the ``loop.merge`` event the report reads. A second cycle does not
    release it again: the durable state carries the release across the loop's
    own restarts, so the effect is exactly once.
    """
    now = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)
    gateway = _StaleDraftGateway()
    service = MergeService(
        gateway=gateway,  # type: ignore[arg-type]
        policy=MergePolicy(require_branch_protection=False, stale_draft_bound_s=60 * 60),
        shadow_rounds=0,
        now=lambda: now,
    )
    snapshot = {
        "number": "118",
        "branch": "devorg-t-GH-829-fix",
        "draft": True,
        "partial": True,
        "head_sha": "abc123",
        "updated_at": (now - timedelta(hours=2)).isoformat(),
    }
    recorded = Recorded()
    loop = BoardLoop(
        fetch=list,
        deliver=recorded.deliver,
        on_event=recorded.on_event,
        merge_pass=lambda: service.run_once([snapshot]).reason,
    )

    run_with(loop, [], max_cycles=2)

    assert gateway.released == ["118"]  # released once, never twice
    merge_events = [
        payload.get("pass")
        for event_type, payload in recorded.events
        if event_type == "loop.merge" and "released" in str(payload.get("pass", ""))
    ]
    assert merge_events, "the released stale draft must surface on a loop.merge event"
    assert "829" in merge_events[0]


def test_the_loop_notices_a_blockage_each_round():
    """t-GH-462 AC3: the blockage check still runs every round in the loop.

    The loop writes the operator's BLOCKED notice itself, so grinding, disk,
    and aborted branches surface as a BLOCKED notice even without the night
    watch. Each cycle reports whether a blockage is active; a true one is
    named on the ``loop.blockage`` event.
    """
    recorded = Recorded()
    blocked_sat = {"active": False}
    loop = BoardLoop(
        fetch=lambda: [issue("1")],
        deliver=recorded.deliver,
        on_event=recorded.on_event,
        blockage_check=lambda: blocked_sat["active"],
    )

    run_with(loop, [], max_cycles=1)
    blocked_sat["active"] = True
    run_with(loop, [], max_cycles=1)

    events = [payload for event_type, payload in recorded.events if event_type == "loop.blockage"]
    assert events[0] == {"blocked": False}
    assert events[1] == {"blocked": True}


def test_a_newly_unblocked_high_priority_issue_wins_the_next_cycle():
    """A blocked high band never hides other work; once it clears it wins.

    Cycle 1: the prio:1 issue waits on #9, which is still open, so the
    work-conserving choice is #2 (prio:3, the lower number). Cycle 2: #9 is
    closed as completed, the prio:1 issue is a slice, and the fresh choice
    takes it over #2.
    """
    boards = iter(
        [
            [
                issue(
                    "1",
                    labels=("prio:1",),
                    depends=("9",),
                    dependencies={"9": "open"},
                    body="- src/a.py\n",
                ),
                issue("2", labels=("prio:3",), body="- src/b.py\n"),
            ],
            [
                issue("1", labels=("prio:1",), body="- src/a.py\n"),
                issue("2", labels=("prio:3",), body="- src/b.py\n"),
            ],
        ]
    )

    def fetch() -> list[BoardIssue]:
        return list(next(boards))

    started: list[str] = []
    loop = BoardLoop(
        fetch=fetch,
        deliver=lambda chosen: started.append(chosen.external_id),
    )

    run_with(loop, [], max_cycles=2)

    assert started == ["2", "1"]  # fill the hole while blocked, then the high band


def test_the_loop_leaves_an_ineligible_issue_for_later():
    """An epic or an issue with an open PR has no clear next action: not started."""
    loop, recorded, sleeps = make_loop([issue("1", labels=("type:epic",)), issue("2", has_open_pr=True)])

    deliveries = run_with(loop, sleeps, max_cycles=1)

    assert deliveries == 0
    assert recorded.started == []


def test_the_loop_never_picks_an_issue_without_the_ready_label():
    """A prio:1 issue without ``ready`` is left for later; only ready issues start.

    Regression for the 2026-12-05 night, when a stale checkout's selection
    picked non-ready prio:1 issues and started engine sessions. The
    select-level gate is BOARD-R14; this locks it at the loop level.
    """
    unready = BoardIssue(
        external_id="1",
        title="issue 1",
        labels=frozenset({"type:delivery", "prio:1"}),
        body="## Expected files\n- src/x.py\n",
    )
    ready = issue("2", labels=("type:delivery", "prio:2"))
    loop, recorded, sleeps = make_loop([unready, ready])

    deliveries = run_with(loop, sleeps, max_cycles=1)

    assert deliveries == 1
    assert recorded.started == ["2"]


def test_the_loop_never_starts_a_second_owner_for_the_same_issue():
    """An issue already started this run is not picked again (A05, in-process)."""
    loop, recorded, sleeps = make_loop([issue("7", labels=("type:delivery",))])

    # Two passes over the same single-issue board: the second must not re-run it.
    run_with(loop, sleeps, max_cycles=2)

    assert recorded.started == ["7"]  # delivered exactly once


def test_a_crash_or_restart_does_not_restart_an_issue_with_a_branch_or_pr():
    """The board is the durable lease: a branch or PR marks the issue owned.

    A restart fetches a fresh board where the issue now shows the branch (or
    PR) the interrupted run left behind; the loop must not pick it again.
    """
    before, recorded_a, sleeps_a = make_loop([issue("8", labels=("type:delivery",))])
    assert run_with(before, sleeps_a, max_cycles=1) == 1

    # The board is re-fetched after the crash; the issue now has a branch.
    after_restart, recorded_b, sleeps_b = make_loop([issue("8", labels=("type:delivery",), has_branch=True)])

    run_with(after_restart, sleeps_b, max_cycles=1)

    assert recorded_a.started == ["8"]
    assert recorded_b.started == []  # no second owner on restart


def test_the_loop_records_choices_and_results_as_events():
    # #3 owns its file through an open PR; #4 works a disjoint file, so it is
    # a genuine free pick (t-GH-574: an overlapping candidate is held, so the
    # two must not share a file for #4 to be the clean-choice audit case).
    loop, recorded, sleeps = make_loop(
        [
            issue(
                "3", labels=("type:delivery",), body="## Expected files\n- src/owned.py\n", has_open_pr=True
            ),
            issue("4", labels=("type:delivery",), body="## Expected files\n- src/free.py\n"),
        ]
    )

    run_with(loop, sleeps, max_cycles=1)

    kinds = [kind for kind, _ in recorded.events]
    assert "loop.picked" in kinds  # the choice is visible (A28)
    assert "loop.delivered" in kinds  # the result is visible (A28)
    # The owned issue was not picked, so it is still on the open board.
    picked = [p["external_id"] for k, p in recorded.events if k == "loop.picked"]
    assert picked == ["4"]


def test_the_loop_runs_the_post_delivery_step_with_the_deliverys_result():
    """A post-delivery hook runs right after a delivery, with its result (t-GH-439).

    The caller wires the post-PR lifecycle (taking a draft out of draft when
    the record and checks are complete, finalizing a merged issue) through
    this one hook, so the loop drives it without seeing a board or gateway;
    its return rides on the ``loop.delivered`` event. A loop without the hook
    keeps the old surface.
    """
    seen: list[object] = []

    def after_delivery(result: object) -> object:
        seen.append(result)
        return {"finalized": True}

    loop, recorded, sleeps = make_loop([issue("4", labels=("type:delivery",))])
    loop.post_delivery = after_delivery

    run_with(loop, sleeps, max_cycles=1)

    assert seen == ["PR-4"]  # the hook saw the delivery's own result
    delivered = [payload for kind, payload in recorded.events if kind == "loop.delivered"]
    assert delivered
    assert delivered[0]["post"] == {"finalized": True}


def test_the_loop_writes_an_event_when_nothing_is_eligible():
    loop, recorded, sleeps = make_loop([issue("5", labels=("type:epic",))])

    run_with(loop, sleeps, max_cycles=1)

    assert any(kind == "loop.no_eligible" for kind, _ in recorded.events)
    assert recorded.started == []


def test_the_loop_sleeps_between_periodic_rounds():
    """The periodic re-fetch waits the interval between cycles."""
    loop, recorded, sleeps = make_loop([issue("6", labels=("type:delivery",))])

    run_with(loop, sleeps, max_cycles=3)

    assert recorded.started == ["6"]  # one clear issue: delivered once, then skipped
    assert len(sleeps) == 2  # waited after the first two of three cycles


def test_the_ordering_tick_runs_through_the_sleep_at_its_cadence():
    """The tmux ordering step runs through a long interval sleep (TMUX-R23).

    ``TMUX-R22`` needs a `delivery.started` window within 2 s and a
    `cleanup.done` window gone within 5 s, so the ordering tick must run at
    least every 5 seconds even while the loop waits up to 60 seconds between
    selection cycles (issue #412). With no tick wired the sleep is a plain one
    step, so a loop that drives no view paces exactly as before.
    """
    recorded = Recorded()
    observed = Recorded()
    slept: list[float] = []
    ticks = {"n": 0}

    def tick() -> None:
        ticks["n"] += 1
        observed.on_event("tick", {})

    loop = BoardLoop(
        fetch=list,  # nothing to deliver, so no lane frees and ends the pause early (issue #2542)
        deliver=recorded.deliver,
        on_event=observed.on_event,
        tmux_tick=tick,
    )

    loop.run(max_cycles=2, sleep=then(slept.append), interval_s=60, tick_interval_s=5)

    # Two cycles sleep once, 60 s each; the tick runs at each 5 s mark. The
    # first tick of each round also fires at the cycle's top, so the cadence is
    # at least every 5 seconds, never faster than the tick interval.
    assert slept[0] == 5
    assert sum(slept) == 60
    assert ticks["n"] >= 12  # 60 s / 5 s, both the top-of-cycle and the sleep steps


class _NoWatch:
    """A flow watch that does nothing, for a test about the loop's own deliveries."""

    def step(self) -> bool:
        return False


def test_the_ordering_tick_swallows_a_failure():
    """A raising tmux tick is never a loop failure (TMUX-R28)."""
    loop, _, _ = make_loop([issue("1", labels=("type:delivery",))])

    def raising() -> None:
        raise RuntimeError("tmux is gone")  # noqa: TRY003, EM101 - a probe; the loop swallows it

    loop.tmux_tick = raising

    # The loop still completes a run; the tick raised but did not stop it.
    assert loop.run(max_cycles=1, sleep=wait_for_lanes, interval_s=60, tick_interval_s=5) == 1


def test_work_with_loop_flag_delivers_across_cycles(monkeypatch) -> None:
    """dev-org work --loop runs the periodic BoardLoop, not one pass (issue #212).

    The CLI's `work` command historically called only `run_once()` (one pass
    per process invocation), so a continuous dev-org had to be driven by a
    shell loop outside the program. With `--loop` the same BoardLoop keeps
    re-fetching and delivering until `--max-cycles` is reached; `--interval 0`
    is allowed so tests run without real waiting. This proves the flag wiring:
    two cycles deliver two issues, and the in-process guard stops a repeat.
    """
    # The board changes between cycles: a second eligible issue appears, so
    # the loop has something new to deliver (the in-process _started guard
    # stops a repeat of the same issue regardless of the board).
    first_board = [issue("1", labels=("type:delivery",), body="## Expected files\n- src/x.py\n")]
    second_board = [
        issue("1", labels=("type:delivery",), body="## Expected files\n- src/x.py\n"),
        issue("2", labels=("type:delivery",), body="## Expected files\n- src/y.py\n"),
    ]
    boards = iter([first_board, second_board])

    def fake_fetch(*_args: object, **_kwargs: object) -> list[BoardIssue]:
        return list(next(boards))

    delivered: list[str] = []

    def fake_deliver(*args: object, **kwargs: object) -> int:
        del args, kwargs
        delivered.append("delivered")
        return 0

    monkeypatch.setattr(board_wiring, "fetch_open_issues", fake_fetch)
    # The command's label probe and delivered-reader reach the real board, so
    # a test replaces them with stand-ins (issue #4809).
    monkeypatch.setattr(board_wiring, "ensure_loop_labels", lambda _repo: None)
    monkeypatch.setattr(stuck_pr_wiring, "open_prs", lambda _repo: [])  # each look reads them (issue #6297)
    monkeypatch.setattr(board_wiring, "delivered_reader", lambda _repo: lambda _numbers: frozenset())
    # The merge timer's workspace sweep asks GitHub which issues are still
    # open; the test's own board names them (issue #4809).
    monkeypatch.setattr(workspace_round, "open_issues", lambda _repo: {"1", "2"})
    monkeypatch.setattr(cli, "_run_delivery", fake_deliver)
    # The refuse-at-start guard must not probe the operator's live checkout in
    # a test (DEL-R38): an up-to-date checkout runs normally (t-GH-441).
    monkeypatch.setattr(checkout_staleness, "checkout_staleness", lambda: None)
    # The loop's own merge, blockage and split passes read the board too when
    # GitHub credentials are present. On the operator's machine they are, so
    # those passes used up the two made-up boards and the test failed there
    # while it passed in CI. They are not what this test is about.
    monkeypatch.setattr(merge_pass, "loop_merge_pass", lambda _repo, **_: lambda: "")
    monkeypatch.setattr(merge_pass, "loop_blockage_check", lambda _repo: lambda: False)
    monkeypatch.setattr(merge_pass, "loop_propose_splits", lambda _repo, _fetch: lambda: "")
    # The daily sum of stops reads the board's open issues too (issue #4500).
    monkeypatch.setattr(
        "dev_org.entries.commands.work.daily_losses_watch", lambda *_args, **_kwargs: _NoWatch()
    )

    args = argparse.Namespace(
        repo="owner/repo",
        loop=True,
        interval=0.0,
        max_cycles=2,
        dry_run=False,
    )
    code = cli.work(args)

    assert code == 0
    # Two cycles: cycle 1 delivers issue 1; cycle 2 delivers the new issue 2
    # (issue 1 is not re-started, the in-process guard from test_board_loop).
    assert delivered == ["delivered", "delivered"]


def test_work_without_loop_flag_delivers_exactly_once(monkeypatch) -> None:
    """dev-org work without --loop keeps the historical one-pass behaviour."""
    issued = [issue("1", labels=("type:delivery",), body="## Expected files\n- src/x.py\n")]
    monkeypatch.setattr(board_wiring, "fetch_open_issues", lambda *_a, **_k: list(issued))
    # The command's label probe and delivered-reader reach the real board, so
    # a test replaces them with stand-ins (issue #4809).
    monkeypatch.setattr(board_wiring, "ensure_loop_labels", lambda _repo: None)
    monkeypatch.setattr(stuck_pr_wiring, "open_prs", lambda _repo: [])  # each look reads them (issue #6297)
    monkeypatch.setattr(board_wiring, "delivered_reader", lambda _repo: lambda _numbers: frozenset())
    calls: list[str] = []

    def fake_deliver(*args: object, **kwargs: object) -> int:
        del args, kwargs
        calls.append("x")
        return 0

    monkeypatch.setattr(cli, "_run_delivery", fake_deliver)
    args = argparse.Namespace(repo="owner/repo", loop=False, interval=60.0, max_cycles=None, dry_run=False)

    code = cli.work(args)

    assert code == 0
    assert calls == ["x"]  # one pass, not a periodic loop


def test_work_dry_run_shows_the_chosen_issue_without_delivering(monkeypatch, capsys) -> None:
    """Work --dry-run runs the loop's selection and names the next issue.

    A dry run must show what would be picked before the loop starts, so the
    operator can check the intended order (HANDOVER §1, issue #254). It
    must never open a PR. The dry run shares the loop's ``pick`` grammar, so
    the issue it names is exactly one the loop would deliver.
    """
    issued = [
        issue(
            "9",
            labels=("type:delivery",),
            body="## Why\n\nNeeded.\n\n## Acceptance criteria\n\n- [ ] One.\n- [ ] Two.\n\n"
            "## Expected files\n\n- src/x.py\n\n## Depends on\n\n- nothing\n",
        )
    ]
    monkeypatch.setattr(board_wiring, "fetch_open_issues", lambda *_a, **_k: list(issued))
    calls: list[str] = []

    def fake_deliver(*args: object, **kwargs: object) -> int:
        del args, kwargs
        calls.append("x")
        return 0

    monkeypatch.setattr(cli, "_run_delivery", fake_deliver)
    # DEL-R34: the dry run makes the hub checks too; this hub holds everything.
    monkeypatch.setattr(hub_facts, "refused_attempt", lambda *_a, **_k: None)
    args = argparse.Namespace(repo="owner/repo", loop=False, interval=60.0, max_cycles=None, dry_run=True)

    code = cli.work(args)

    assert code == 0
    assert calls == []  # nothing was delivered
    out = capsys.readouterr().out
    assert "would deliver #9 [issue 9]" in out
    assert "no PR opened" in out


def test_work_dry_run_refuses_a_body_the_loop_would_refuse(monkeypatch, capsys) -> None:
    """The dry run shares the loop's grammar, so a broken body is refused.

    Regression for the 2026-12-09 divergence: the dry run (and ready-check)
    used the weaker ``select``/``wait_reasons`` gates, which never ran the
    slice grammar of BOARD-R6 — so a prio:1 issue whose body had no
    ``## Why``, no checkbox criteria and no ``## Depends on`` was named
    ``would deliver`` while the loop's ``pick`` refused it. The dry run now
    runs ``pick`` and keeps the disagreeing body's grammar reason, so the two
    cannot drift apart.
    """
    broken = [
        BoardIssue(
            external_id="1",
            title="broken body",
            labels=frozenset({"type:delivery", "prio:1", "ready"}),
            body="## Expected files\n- src/x.py\n",
        )
    ]
    monkeypatch.setattr(board_wiring, "fetch_open_issues", lambda *_a, **_k: list(broken))
    args = argparse.Namespace(repo="owner/repo", loop=False, interval=60.0, max_cycles=None, dry_run=True)

    code = service._work_dry_run(args.repo)  # noqa: SLF001 - the dry-run helper under test

    assert code == 0
    out = capsys.readouterr().out
    assert "would deliver #1" not in out
    assert "no clear eligible issue" in out
    # The grammar reason the loop would give stays in the dry-run output.
    assert "does not say why" in out
    assert "no acceptance criteria" in out
    assert "no Depends on list" in out


def test_ready_check_reports_the_same_verdict_as_the_loop(monkeypatch, capsys) -> None:
    """ready-check reports ``is not ready`` for a body the loop would refuse.

    Regression for the 2026-12-09 night: ready-check judged readiness with
    ``wait_reasons``, which never ran the slice grammar, so it called the
    whole prio:1/prio:2 chain ``is ready`` while the loop's ``pick`` refused
    every one of them because their bodies did not follow BOARD-R6. The
    ready-check verdict now comes from the same ``slice_reasons`` the loop
    runs, so a fresh view and the loop agree on what is eligible.
    """
    broken = BoardIssue(
        external_id="527",
        title="grammar-broken",
        labels=frozenset({"type:delivery", "prio:1", "ready"}),
        body="## Expected files\n- src/x.py\n",
    )
    monkeypatch.setattr(ready_check_module, "_read_one_issue", lambda _repo, _number: broken)
    monkeypatch.setattr(ready_check_module, "_read_peers", lambda _repo, _number: [])

    args = argparse.Namespace(issue="527", repo="owner/repo", json=False)
    code = ready_check_module.ready_check(args)

    assert code == 1  # not ready
    out = capsys.readouterr().out
    assert "is not ready" in out
    assert "does not say why" in out
    assert "no acceptance criteria" in out
    assert "no Depends on list" in out
    # And the loop's pick agrees: it refuses the same body.
    assert pick([broken]) is None
    assert "does not say why" in " ".join(slice_reasons(broken, [broken]))


def test_dependency_states_says_waiting_when_the_loop_is_waiting() -> None:
    """An open ``## Depends on`` holds ready-check exactly when it holds the loop.

    Resolution of 2026-12-09's second half: ready-check once resolved only
    the legacy ``Blocked by`` line, so a body whose ``## Depends on`` named an
    issue still on the board read ``is ready`` while the loop's ``pick``
    waited for it. ``dependency_states`` is the one rule both sides use, so
    the resolved states agree.
    """
    body = "## Depends on\n\n- #527\n"
    open_numbers = {"527"}
    states = dependency_states(body, open_numbers=open_numbers)
    assert states == {"527": "open"}

    waiting = BoardIssue(
        external_id="528",
        title="waits on the other half",
        labels=frozenset({"type:delivery", "prio:1", "ready"}),
        body=(
            "## Why\n\nNeeded.\n\n## Acceptance criteria\n\n- [ ] One.\n- [ ] Two.\n\n"
            "## Expected files\n\n- src/x.py\n\n## Depends on\n\n- #527\n"
        ),
        dependencies=states,
    )
    # The loop's pick refuses it, and ready-check's slice_reasons says why.
    reasons = slice_reasons(waiting, [waiting])
    assert "waits for #527 to merge" in " ".join(reasons)
    assert pick([waiting]) is None

    # A closed dependency is no longer a reason: the loop moves on, and so
    # does a fresh view.
    done = dependency_states(body, open_numbers=set(), closed={"527": "completed"})
    assert done == {"527": "completed"}
    completed = dataclasses.replace(waiting, dependencies=done)
    assert slice_reasons(completed, [completed]) == []


def test_ready_check_resolves_depends_on_for_the_target_issue() -> None:
    """ready-check feeds the loop's resolved ``## Depends on`` to slice_reasons.

    The target BoardIssue ready-check builds for ``slice_reasons`` carries the
    same resolved dependency states the loop's own fetch builds, so a body the
    loop waits on is reported ``is not ready`` by ready-check too (2026-12-09:
    only ``Blocked by`` was resolved, and ready-check called it ready).
    """
    open_numbers = {"527"}
    body = (
        "## Why\n\nNeeded.\n\n## Acceptance criteria\n\n- [ ] One.\n- [ ] Two.\n\n"
        "## Expected files\n\n- src/x.py\n\n## Depends on\n\n- #527\n"
    )
    states = dependency_states(body, open_numbers=open_numbers)
    issue = BoardIssue(
        external_id="528",
        title="waits",
        labels=frozenset({"type:delivery", "prio:1", "ready"}),
        body=body,
        dependencies=states,
    )
    missing = slice_reasons(issue, [issue])
    assert "waits for #527 to merge" in " ".join(missing)


def test_fetch_open_issues_reads_more_than_thirty(monkeypatch) -> None:
    """Gh issue list uses --limit 500, so the oldest issues stay visible.

    gh defaults to the 30 newest open issues; with more than 30 open issues
    (the handover's backlog), the highest-priority ones created first would be
    invisible to the loop (HANDOVER §0.3, issue #254).
    """
    seen: list[str] = []

    def fake_gh():
        return "gh"

    def fake_run(cmd, **kwargs):
        del kwargs
        seen.append(" ".join(cmd))
        stdout = json.dumps([{"number": 9, "title": "t", "labels": []}])
        return type("R", (), {"returncode": 0, "stdout": stdout, "stderr": ""})()

    monkeypatch.setattr(cli, "_gh", fake_gh)
    monkeypatch.setattr(subprocess, "run", fake_run)

    issues = cli._fetch_open_issues("owner/repo")  # noqa: SLF001 - direct helper test
    assert len(issues) == 1
    issue_list = next((cmd for cmd in seen if "issue" in cmd and "--json" in cmd), "")
    assert "--limit" in issue_list
    assert "500" in issue_list


def test_fetch_open_issues_never_reads_a_prose_blocked_by_line(monkeypatch) -> None:
    """Only ``## Depends on`` is an edge; a "Blocked by" line is read nowhere.

    The reader resolves each ``## Depends on`` number against the set of open
    issues it just read: a dependency that is still open holds its dependent,
    one that has been delivered does not. A ``Blocked by #N`` line elsewhere
    in the body produces no dependency, so the issue carries none (t-GH-665).
    """
    open_payload = [
        {"number": 4, "title": "dep", "labels": [], "body": ""},
        {
            "number": 7,
            "title": "dependent",
            "labels": [],
            "body": "## Why\n\nNeeded.\n\n## Acceptance criteria\n\n- [ ] One.\n- [ ] Two.\n\n"
            "## Expected files\n\n- src/a.py\n\n## Depends on\n\n- #4\n\n#81 mentioned here in prose.",
        },
    ]
    calls: list[str] = []

    def fake_gh():
        return "gh"

    def fake_run(cmd, **kwargs):
        del kwargs
        calls.append(" ".join(cmd))
        if "issue" in cmd and "list" in cmd:
            stdout = json.dumps(open_payload)
        elif "pr" in cmd and "list" in cmd:
            stdout = "[]"
        else:
            stdout = "[]"
        return type("R", (), {"returncode": 0, "stdout": stdout, "stderr": ""})()

    monkeypatch.setattr(cli, "_gh", fake_gh)
    monkeypatch.setattr(subprocess, "run", fake_run)

    issues = cli._fetch_open_issues("owner/repo")  # noqa: SLF001 - direct helper test
    by_number = {issue.external_id: issue for issue in issues}
    # #4 is on the open board, so it stands in ## Depends on and holds #7;
    # #81 appears only in prose and is no edge at all.
    assert open_dependencies(by_number["7"]) == frozenset({"4"})
    assert open_dependencies(by_number["4"]) == frozenset()


def test_a_delivered_dependency_no_longer_blocks_its_dependent() -> None:
    """A dependency that is no longer open releases its dependent.

    The selection answers for the board view the reader produces: once the
    dependency's issue is off the open board, the dependent has no open
    dependency and the issue is eligible.
    """
    ready = BoardIssue(
        external_id="7",
        title="dependent",
        labels=frozenset({"ready", "type:delivery"}),
        body="## Expected files\n- src/a.py",
        dependencies={},  # #4 and #81 are no longer open
    )
    assert eligible(ready) is None


def test_a_stop_requested_before_start_prevents_any_delivery():
    """A graceful stop received before a cycle starts no delivery (issue #225).

    A stop that arrives at the top of the loop is honored before any delivery:
    nothing is started, and the loop never runs a partial cycle.
    """
    loop, recorded, sleeps = make_loop([issue("1", labels=("type:delivery",))])
    loop.request_stop()

    deliveries = run_with(loop, sleeps, max_cycles=5)

    assert deliveries == 0
    assert recorded.started == []
    assert sleeps == []  # no cycle and no wait


def test_a_stop_during_a_delivery_finishes_it_then_stops():
    """A delivery in flight is allowed to finish; the loop stops before the next.

    The graceful-stop contract (issue #225): a stop that arrives while a
    delivery is running is recorded as a stop request, never as a termination
    of that delivery. The running delivery finishes and the loop stops between
    cycles instead of starting another.
    """
    loop, _, sleeps = make_loop(
        [issue("1", labels=("type:delivery",)), issue("2", labels=("type:delivery",))]
    )
    started: list[str] = []

    def deliver(chosen: BoardIssue) -> str:
        started.append(chosen.external_id)
        loop.request_stop()  # the stop lands during the delivery
        return f"PR-{chosen.external_id}"

    loop.deliver = deliver
    deliveries = run_with(loop, sleeps, max_cycles=3)

    assert started == ["1"]  # issue 1 finished; issue 2 was never begun
    assert deliveries == 1
    assert sleeps == []  # it stopped at the boundary, before waiting again


def test_the_cross_process_stop_surface_is_honored_at_a_boundary():
    """The stop_requested callable (the loop-wide `dev-org interrupt`) is honored.

    A separate process asks the running loop to stop by making its
    ``stop_requested`` callable return true (the durable marker the command
    writes). The loop stops between cycles: the in-flight delivery finishes and
    no later delivery starts.
    """
    recorded = Recorded()

    def stop_requested() -> str | None:
        # pending at the boundary after the first pick
        return "dev-org interrupt" if recorded.started else None

    loop = BoardLoop(
        fetch=lambda: [issue("1", labels=("type:delivery",))],
        deliver=recorded.deliver,
        on_event=recorded.on_event,
        stop_requested=stop_requested,
    )
    sleeps: list[float] = []

    deliveries = loop.run(max_cycles=4, sleep=then(sleeps.append), interval_s=60)

    assert deliveries == 1
    assert recorded.started == ["1"]
    assert sleeps == []  # it stopped at the boundary, before waiting again
    assert any(kind == "loop.stopping" for kind, _ in recorded.events)


def test_a_restart_after_a_graceful_stop_resumes_without_double_starting():
    """A restarted loop resumes stopped work via the durable lease, never twice.

    The regression scenario from issue #225: a delivery is started, a graceful
    stop is requested, and the delivery finishes (never lost). A restarted loop
    then re-fetches a board where the finished delivery left its branch/PR:
    the durable lease marks the issue owned, so the restart does not double-start
    the same attempt.
    """
    # First process: start a delivery and request a graceful stop mid-run.
    first_loop, first, first_sleeps = make_loop([issue("12", labels=("type:delivery",))])

    def stop_after_delivery(chosen: BoardIssue) -> str:
        delivered = first.deliver(chosen)
        first_loop.request_stop()
        return delivered

    first_loop.deliver = stop_after_delivery
    assert run_with(first_loop, first_sleeps, max_cycles=3) == 1
    assert first.started == ["12"]  # the delivery finished; nothing was lost

    # "Restart": a fresh loop over a board where the finished issue now has a
    # branch (its durable lease). It must not start a second owner.
    second_loop, second, second_sleeps = make_loop([issue("12", labels=("type:delivery",), has_branch=True)])
    assert run_with(second_loop, second_sleeps, max_cycles=2) == 0
    assert second.started == []


def test_interrupt_writes_a_marker_the_loop_stops_on_and_then_consumes(monkeypatch, tmp_path) -> None:
    """The loop-wide surface resolves a real delivery and then releases it.

    ``dev-org interrupt`` writes a durable marker; a loop wired to
    ``_loop_stop_marker`` stops at the next boundary; ``work --loop`` consumes
    the marker so the request stops the loop once (issue #225).
    """
    monkeypatch.setattr(loop_control, "STOP_MARKER", tmp_path / "loop-stop")

    # 1. dev-org interrupt writes the request.
    assert cli.interrupt(argparse.Namespace()) == 0
    assert (tmp_path / "loop-stop").exists()

    # 2. A running loop wired to the same marker honors it before any delivery.
    recorded = Recorded()
    loop = BoardLoop(
        fetch=lambda: [issue("13", labels=("type:delivery",))],
        deliver=recorded.deliver,
        on_event=recorded.on_event,
        stop_requested=loop_control._loop_stop_marker(),  # noqa: SLF001 - the loop-wide marker surface
    )
    assert loop.run(max_cycles=3, sleep=wait_for_lanes, interval_s=60) == 0
    assert recorded.started == []
    # The marker names its author, so the stopping event says who asked: written
    # while a test runs, the author is the test, not the command (LOG-R26).
    stopping = [payload for kind, payload in recorded.events if kind == "loop.stopping"]
    assert stopping == [{"deliveries": 0, "cycles": 0, "requested_by": "test"}]

    # 3. work --loop consumes the marker so a fresh start is not stopped.
    loop_control._consume_stop_marker()  # noqa: SLF001 - the loop-wide marker surface
    assert not (tmp_path / "loop-stop").exists()


def test_a_waited_issue_ages_one_round_per_selection():
    """The loop ages a waiting issue and passes its age to the selection.

    Each selection round the loop records issues it has not seen before and
    hands the selection an ``age`` map that grows with every round an issue
    stays unchosen. This test captures the map at each call, proving the
    bookkeeping reaches the selection — the mechanics behind AC5's
    anti-starvation behaviour (which ``test_select_lets_a_long_waiting_*``
    proves at the decision level).
    """
    board = [
        BoardIssue(
            external_id="1",
            title="fixed",
            labels=frozenset({"ready", "type:delivery", "prio:9"}),
            body="## Expected files\n- src/a.py\n",
        ),
        BoardIssue(
            external_id="2",
            title="other",
            labels=frozenset({"ready", "type:delivery", "prio:3"}),
            body="## Expected files\n- src/b.py\n",
        ),
    ]
    seen_ages: list[dict[str, int]] = []

    def capturing_select(candidates, *, running_files=(), age=None, on_skip=None, peers=None):
        del candidates, running_files, on_skip, peers
        seen_ages.append(age or {})

    loop = BoardLoop(
        fetch=lambda: [BoardIssue(**vars(issue)) for issue in board],
        deliver=lambda _chosen: None,
        select_fn=capturing_select,
    )

    run_with(loop, [], max_cycles=3)

    round1, round2, round3 = seen_ages
    assert round1["1"] == 0
    assert round2["1"] == 1
    assert round3["1"] == 2


def test_local_board_drives_the_selection_end_to_end():
    """A synthetic local board drives selection without a live board (A87).

    `--repo local:<dir>` reads the file-based board adapter: issues live as
    JSON files, the loop selects among them exactly as it would on GitHub,
    and nothing touches the network. This is the documented end-to-end proof
    the synthetic-board acceptance case A87 demands.
    """
    with tempfile.TemporaryDirectory() as directory:
        board = LocalBoard(directory)
        board.save_issue(
            "61",
            {
                "external_id": "61",
                "internal_id": "61",
                "title": "high, blocked",
                "state": "Open",
                "labels": ["ready", "type:delivery", "prio:1"],
                "body": (
                    "## Why\n\nNeeded.\n\n## Acceptance criteria\n\n- [ ] One.\n- [ ] Two.\n\n"
                    "## Expected files\n\n- src/a.py\n\n## Depends on\n\n- #62\n"
                ),
            },
        )
        board.save_issue(
            "62",
            {
                "external_id": "62",
                "internal_id": "62",
                "title": "the dependency",
                "state": "Open",
                "labels": ["ready", "type:delivery", "prio:4"],
                "body": "## Expected files\n- src/b.py\n",
            },
        )
        board.save_issue(
            "63",
            {
                "external_id": "63",
                "internal_id": "63",
                "title": "unrelated lower band",
                "state": "Open",
                "labels": ["ready", "type:delivery", "prio:3"],
                "body": "## Expected files\n- src/c.py\n",
            },
        )

        issues = cli._fetch_open_issues(f"local:{directory}")  # noqa: SLF001
        by_number = {issue.external_id: issue for issue in issues}

        # The local path resolves "## Depends on" against its own open set and
        # carries the body, so the readiness gate and inheritance work: #62
        # inherits prio:1 and wins over the unrelated prio:3.
        assert open_dependencies(by_number["61"]) == frozenset({"62"})
        assert select(issues).external_id == "62"


def test_the_loop_skips_an_issue_a_live_session_holds():
    """A held issue is never started; the skip names its session (issue #406).

    The Dec 7 night: a session dispatched for an issue restarted
    mid-suite, the issue stayed open, and a fresh loop would have started
    a second owner and run its own implementation of the same issue onto
    the same branch. The loop's held-issue gate takes the caller's answer
    to "which open issues does a live delivery session hold" and skips
    each one with a reason naming its session, so no second owner starts;
    a free issue is still picked.
    """
    recorded = Recorded()
    sleeps: list[float] = []

    def held() -> dict[str, str]:
        return {"1": "ses-abc123"}

    loop = BoardLoop(
        fetch=lambda: [
            issue("1", labels=("prio:1",), body="- src/one.py\n"),
            issue("2", labels=("prio:2",), body="- src/two.py\n"),
        ],
        deliver=recorded.deliver,
        on_event=recorded.on_event,
        held_issues=held,
    )

    deliveries = run_with(loop, sleeps, max_cycles=1)

    assert deliveries == 1
    assert recorded.started == ["2"]  # the free issue won; the held one never started
    skipped = [e for e in recorded.events if e[0] == "loop.skipped"]
    held_skip = next(e for _, e in skipped if e["external_id"] == "1")
    assert "ses-abc123" in str(held_skip["reason"])  # the reason names the session


def test_the_loop_picks_an_issue_no_live_session_holds():
    """With no live session recorded for the issue, it is picked.

    The held-issue gate is only a hold: an issue no live session holds is
    chosen exactly as before (issue #406 AC2). A caller that records no live
    sessions keeps handing the gate an empty answer and nothing changes.
    """
    recorded = Recorded()
    sleeps: list[float] = []

    loop = BoardLoop(
        fetch=lambda: [issue("7", labels=("type:delivery",))],
        deliver=recorded.deliver,
        on_event=recorded.on_event,
        held_issues=dict,  # no live session holds any issue
    )

    deliveries = run_with(loop, sleeps, max_cycles=1)

    assert deliveries == 1
    assert recorded.started == ["7"]


def test_an_unreadable_held_issue_source_picks_nothing():
    """When the held-issue source cannot be read, the loop picks nothing.

    The collision the gate prevents (issue #406) costs more than a quiet
    cycle: if the loop cannot tell which issues a live session holds, the
    safe answer is not to start a second owner. So an unreadable source
    yields no pick and a ``loop.held_unknown`` event, in the same fail-closed
    spirit as an unreadable board (BOARD-R39).
    """
    recorded = Recorded()

    def broken() -> dict[str, str]:
        msg = "the session store is locked"
        raise OSError(msg)

    loop = BoardLoop(
        fetch=lambda: [issue("1", labels=("type:delivery",))],
        deliver=recorded.deliver,
        on_event=recorded.on_event,
        held_issues=broken,
    )

    deliveries = loop.run(max_cycles=1, sleep=wait_for_lanes, interval_s=60)

    assert deliveries == 0
    assert recorded.started == []
    assert any(kind == "loop.held_unknown" for kind, _ in recorded.events)


def test_the_loop_reports_interference_skips_as_events():
    """AC2: an interference skip appears in the loop's event stream (flow).

    A candidate whose expected files overlap a delivery already in flight
    is left for a later cycle, and the loop emits a ``loop.skipped`` event
    naming the issue and the reason — so the skip is visible in the flow,
    not silently dropped. ``_running_files`` is seeded here as the live
    account of an in-flight delivery (its loop started it and has not yet
    returned), exactly how the gate is meant to see concurrent work; it is
    not a stand-in for an accumulated backlog.
    """
    in_flight = issue("1", labels=("prio:1",), body="## Expected files\n- src/board.py\n")
    overlapping = issue("2", labels=("prio:1",), body="## Expected files\n- src/board.py\n")
    unrelated = issue("3", labels=("prio:1",), body="## Expected files\n- src/unrelated.py\n")
    boards = iter(
        [
            # Cycle 1: issue 1 is already in flight (its loop started it and
            # has not returned), so the gate sees its file. Issue 2 overlaps
            # it and must be left; issue 3 is free and wins.
            [in_flight, overlapping, unrelated],
        ]
    )
    recorded = Recorded()
    sleeps: list[float] = []

    def fetch() -> list[BoardIssue]:
        return list(next(boards))

    loop = BoardLoop(fetch=fetch, deliver=recorded.deliver, on_event=recorded.on_event)
    # The live account of a delivery started this run but not yet returned.
    loop._running_files = [frozenset({"src/board.py"})]  # noqa: SLF001 - seed in-flight state
    loop._running_issues = [1]  # noqa: SLF001 - seed in-flight state

    deliveries = run_with(loop, sleeps, max_cycles=1)

    assert deliveries == 1
    assert recorded.started == ["3"]  # the overlapping issue was left behind
    skipped = [e for e in recorded.events if e[0] == "loop.skipped"]
    assert any(p["external_id"] == "2" for _, p in skipped)
    assert any("overlap" in p["reason"] for _, p in skipped)


def test_a_held_top_candidate_advances_the_holder_s_draft_never_a_conflict():
    """t-GH-574 AC1/AC3: a held candidate advances the holder, never starts.

    Dec 2026 storm: seven partial drafts held ``delivery.py`` while the loop
    still picked new mechanism issues onto it, so 15 of 16 open PRs were
    DIRTY. The one-way gate was only a report then; ``pick`` ignored other
    issues' open PRs. Now the top candidate's file is held by #2's open PR (a
    draft the preserve-and-continue flow continues, t-GH-459), so the loop
    must advance #2's draft and must NOT start #1 — even though a free,
    unrelated #3 sits lower-priority behind it. The held #1 is reported with
    its holder.
    """
    holder = issue("2", labels=("prio:2",), body="## Expected files\n- src/board.py\n", has_open_pr=True)
    top = issue("1", labels=("prio:1",), body="## Expected files\n- src/board.py\n")
    unrelated = issue("3", labels=("prio:2",), body="## Expected files\n- src/unrelated.py\n")
    recorded = Recorded()
    sleeps: list[float] = []

    loop = BoardLoop(
        fetch=lambda: [holder, top, unrelated],
        deliver=recorded.deliver,
        on_event=recorded.on_event,
        max_concurrent=1,  # one lane, so one start per cycle (t-GH-1070)
    )

    deliveries = run_with(loop, sleeps, max_cycles=1)

    assert deliveries == 1
    assert recorded.started == ["2"]  # the holder's draft advanced, not #1
    skipped = [p for kind, p in recorded.events if kind == "loop.skipped"]
    held_skip = next(p for p in skipped if p["external_id"] == "1")
    assert "#2" in str(held_skip["reason"])  # the holder and its PR are named
    assert "open PR" in str(held_skip["reason"])


def test_a_hold_with_no_live_path_is_a_reported_blockage_not_an_idle():
    """t-GH-574 AC2: a dead hold is reported as a blockage, not waited on.

    A holder with only a bare branch has no PR a loop can push toward merge,
    so advancing it is impossible; that hold must not silently freeze the
    loop (or silently start the conflicting candidate). The top candidate #5
    is reported as blocked with no live path, and the next free candidate #6
    is picked instead — the loop idles on nothing that a live holder could
    resolve.
    """
    branch_holder = issue(
        "4", labels=("prio:2",), body="## Expected files\n- src/service.py\n", has_branch=True
    )
    top = issue("5", labels=("prio:1",), body="## Expected files\n- src/service.py\n")
    unrelated = issue("6", labels=("prio:2",), body="## Expected files\n- src/other.py\n")
    recorded = Recorded()
    sleeps: list[float] = []

    loop = BoardLoop(
        fetch=lambda: [branch_holder, top, unrelated],
        deliver=recorded.deliver,
        on_event=recorded.on_event,
    )

    deliveries = run_with(loop, sleeps, max_cycles=1)

    assert deliveries == 1
    assert recorded.started == ["6"]  # #5 blocked; #6 is the free pick
    skipped = [p for kind, p in recorded.events if kind == "loop.skipped"]
    blocked = next(p for p in skipped if p["external_id"] == "5")
    assert "no live path" in str(blocked["reason"])


def test_a_waiting_peer_without_a_claim_never_blocks_the_top_pick():
    """t-GH-574 AC3: the one-way gate stays unchanged for a waiting peer.

    A peer that merely declares the same file but holds nothing (no PR, no
    branch) must not block the pick — the whole point of ADR-DEV-038's one-way
    gate (post-mortem #540). #7 waits and takes nothing, so #8 (prio:1) is
    picked normally and no skip is reported for it.
    """
    waiting = issue("7", labels=("prio:2",), body="## Expected files\n- src/delivery.py\n")
    top = issue("8", labels=("prio:1",), body="## Expected files\n- src/delivery.py\n")
    recorded = Recorded()
    sleeps: list[float] = []

    loop = BoardLoop(
        fetch=lambda: [waiting, top],
        deliver=recorded.deliver,
        on_event=recorded.on_event,
        max_concurrent=1,  # one lane, so one start per cycle (t-GH-1070)
    )

    deliveries = run_with(loop, sleeps, max_cycles=1)

    assert deliveries == 1
    assert recorded.started == ["8"]  # the waiting peer took nothing, so #8 starts
    skipped = [p for kind, p in recorded.events if kind == "loop.skipped"]
    assert all(p["external_id"] != "8" for p in skipped)


def test_pick_advances_the_holding_issue_and_reports_the_blockage():
    """t-GH-574 at the selection level: the holder is advanced, never the held.

    ``pick`` returns the holding issue's open PR (the draft it can continue)
    instead of the candidate whose file it holds, and reports the held
    candidate; a bare-branch holder is reported as a blockage with no live
    path and the walk continues. When no ``peers`` are given the issues are
    the peers, so a caller that passes only the candidate pool keeps the old
    behaviour.
    """
    draft_holder = issue(
        "41", labels=("prio:2",), body="## Expected files\n- src/pick.py\n", has_open_pr=True
    )
    held_candidate = issue("40", labels=("prio:1",), body="## Expected files\n- src/pick.py\n")
    skips: list[tuple[str, str]] = []

    chosen = pick(
        [held_candidate, draft_holder],
        peers=[held_candidate, draft_holder],
        on_skip=lambda i, r: skips.append((i.external_id, r)),
    )
    assert chosen is not None
    assert chosen.external_id == "41"  # the holder's draft advances
    assert skips[0][0] == "40"
    assert "#41" in skips[0][1]

    # A bare branch has no PR to push to merge: a blockage, not a continuation.
    branch_holder = issue(
        "43", labels=("prio:2",), body="## Expected files\n- src/branch.py\n", has_branch=True
    )
    blocked = issue("42", labels=("prio:1",), body="## Expected files\n- src/branch.py\n")
    skips2: list[tuple[str, str]] = []
    chosen = pick(
        [blocked, branch_holder],
        peers=[blocked, branch_holder],
        on_skip=lambda i, r: skips2.append((i.external_id, r)),
    )
    assert chosen is None  # nothing live to advance
    assert skips2[0][0] == "42"
    assert "no live path" in skips2[0][1]

    # No peers: the candidate pool itself is the peer set (backward compatible).
    solo = issue("44", labels=("prio:1",), body="## Expected files\n- src/solo.py\n")
    assert pick([solo]) is not None


def test_a_finished_delivery_releases_its_files_for_the_next_cycle():
    """A completed delivery stops holding the interference gate (#335).

    Dec 2026 regression: the loop's ``_running_files`` and ``_running_issues``
    were only ever appended, never released, so a long-running continuous loop
    accumulated every issue it had ever delivered. Because the runner is
    synchronous (deliver() returns once the PR is open or the attempt fails),
    a finished delivery is no longer in flight — yet its declared files kept
    blocking any overlapping candidate forever, driving the loop into
    ``loop.no_eligible`` on a board that had plenty of ready work (the 06-07
    night sat idle while old deliveries still "ran"). This locks the fix: the
    delivered issue is dropped from the running set as soon as its deliver
    returns, so an overlapping peer is eligible again on the next cycle.
    """
    first = issue("1", labels=("prio:1",), body="## Expected files\n- src/shared.py\n")
    overlapping = issue("2", labels=("prio:1",), body="## Expected files\n- src/shared.py\n")
    boards = iter(
        [
            [first],
            # Cycle 2: #1 is still the same issue, #2 overlaps its file.
            [issue("1", labels=("prio:1",), body="## Expected files\n- src/shared.py\n"), overlapping],
        ]
    )
    recorded = Recorded()
    sleeps: list[float] = []

    def fetch() -> list[BoardIssue]:
        return list(next(boards))

    loop = BoardLoop(fetch=fetch, deliver=recorded.deliver, on_event=recorded.on_event)

    deliveries = run_with(loop, sleeps, max_cycles=2)

    # Cycle 1 delivered #1; #2 overlaps it. With the bug (#1 still counted as
    # running) #2 is skipped and deliveries stays 1. With the fix the first
    # delivery releases its file, so #2 is eligible on cycle 2.
    assert deliveries == 2
    assert recorded.started == ["1", "2"]
    idle = [e for e in recorded.events if e[0] == "loop.no_eligible"]
    assert not idle  # a ready overlapping peer is not starved by a finished delivery


def test_an_edit_after_an_attempt_has_ended_writes_no_issue_edited_line(tmp_path):
    """An edit once the attempt has ended changes no attempt, so no line is written (BOARD-R42)."""
    log = LoopLog(FileLogStore(tmp_path), "example/shop")
    first = issue("13", body="- shop/a.py\n")
    edited = dataclasses.replace(
        first,
        body=first.body.replace("shop/a.py", "shop/b.py"),
        labels=frozenset({"type:delivery", "prio:2"}),  # the operator took ready off
    )
    boards = iter([[first], [edited]])
    loop = BoardLoop(fetch=lambda: list(next(boards)), deliver=lambda _issue: None, log=log)

    loop.run(max_cycles=2, sleep=wait_for_lanes, interval_s=60)

    lines = [record for record in log.store.read_all() if record.event_type == "issue.edited"]
    assert lines == []


def test_the_board_is_kept_at_every_look():
    """BOARD-R21: the keeper runs once per look, with the open issues."""
    looks: list[list[str]] = []
    loop = BoardLoop(
        fetch=lambda: [issue("1")],
        deliver=lambda _issue: None,
        keep_board=lambda issues: looks.append([item.external_id for item in issues]),
    )

    loop.run(max_cycles=2, sleep=wait_for_lanes, interval_s=60)

    assert looks == [["1"], ["1"]]


def test_an_unreadable_board_makes_the_loop_pick_nothing():
    """BOARD-R39: never pick from a copy it remembers."""
    recorded = Recorded()

    def unreadable(_issues: list[BoardIssue]) -> None:
        msg = "github cannot be read"
        raise BoardUnreadableError(msg)

    loop = BoardLoop(
        fetch=lambda: [issue("1")],
        deliver=recorded.deliver,
        on_event=recorded.on_event,
        keep_board=unreadable,
    )

    deliveries = loop.run(max_cycles=1, sleep=wait_for_lanes, interval_s=60)

    assert deliveries == 0
    assert recorded.started == []
    assert [e[0] for e in recorded.events] == ["board.unreadable"]


def test_a_failed_board_write_does_not_stop_a_delivery():
    """BOARD-R39: when only a write fails, deliveries go on."""
    recorded = Recorded()

    def failing(_issues: list[BoardIssue]) -> None:
        msg = "the stamp did not reach github"
        raise BoardWriteError(msg)

    loop = BoardLoop(
        fetch=lambda: [issue("1")],
        deliver=recorded.deliver,
        on_event=recorded.on_event,
        keep_board=failing,
    )

    deliveries = loop.run(max_cycles=1, sleep=wait_for_lanes, interval_s=60)

    assert deliveries == 1
    assert recorded.started == ["1"]
    assert "board.write_failed" in [e[0] for e in recorded.events]


# t-GH-623: a closed engine connection is a journaled delivery failure,
# never a silent loop exit
# ---------------------------------------------------------------------------


def _failing_deliver(events: list[tuple[str, dict[str, object]]]):
    """A deliver that raises a closed-connection error at deliver time."""

    def deliver(chosen: BoardIssue) -> str:
        events.append(("called", {"external_id": chosen.external_id}))
        msg = "Connection closed"
        raise ConnectionError(msg)

    return deliver


def test_a_closed_engine_connection_is_journaled_and_keeps_the_loop_running():
    """AC1/AC2: a dropped engine channel is a loop.failed, never a loop exit.

    The 2026-12-10 capture run ended with ``ConnectionError: Connection
    closed`` and the loop exited, leaving its unjournaled session ghosts to
    block the restart. Here a delivery whose connection closes mid-work must
    leave the periodic loop alive and journal one ``loop.failed`` per lane
    naming the connection error — the failure is journaled, never a termination
    and never a false success.
    """
    events: list[tuple[str, dict[str, object]]] = []
    # Two non-overlapping issues: the first's connection closes mid-work, the
    # second is free to start on the freed lane afterwards.
    board = [
        issue("1", labels=("prio:1",), body="## Expected files\n- src/a.py\n"),
        issue("2", labels=("prio:2",), body="## Expected files\n- src/b.py\n"),
    ]
    loop = BoardLoop(
        fetch=lambda: list(board),
        deliver=_failing_deliver(events),
        on_event=lambda kind, payload: events.append((kind, payload)),
    )

    deliveries = loop.run(max_cycles=2, sleep=wait_for_lanes, interval_s=0)

    # The loop did not exit: both cycles moved (each started a lane, whose
    # connection then closed). A ConnectionError from a lane is a journaled
    # failure, not a termination.
    assert deliveries == 2
    failed = [p for k, p in events if k == "loop.failed"]
    assert failed, "the closed engine connections must be journaled"
    assert len(failed) == 2
    assert {p["external_id"] for p in failed} == {"1", "2"}
    assert all("Connection closed" in str(p["error"]) for p in failed)
    assert not [k for k, _ in events if k == "loop.delivered"]  # never a false success


def test_run_once_journals_a_closed_engine_connection_and_does_not_propagate():
    """AC2: the single-pass cycle never propagates a delivery ConnectionError.

    The periodic lane worker already journaled and swallowed a failed
    delivery; the synchronous ``run_once`` cycle used by the one-pass
    ``work``/``start`` entries instead re-raised it, so a capture run driven
    pass by pass over a dropped engine connection would propagate the
    exception and exit. It must journal ``loop.failed`` and return, exactly
    like a lane — the delivery was attempted, so the issue is returned, and
    its files are released for a later try.
    """
    events: list[tuple[str, dict[str, object]]] = []
    loop = BoardLoop(
        fetch=lambda: [issue("1", labels=("type:delivery",))],
        deliver=_failing_deliver(events),
        on_event=lambda kind, payload: events.append((kind, payload)),
    )

    chosen = loop.run_once()  # must not raise

    assert chosen is not None
    assert chosen.external_id == "1"
    kinds = [k for k, _ in events]
    assert "loop.picked" in kinds
    assert "loop.failed" in kinds
    failed = [p for k, p in events if k == "loop.failed"]
    assert "Connection closed" in str(failed[0]["error"])
    assert not [k for k, _ in events if k == "loop.delivered"]  # never a false success
    # The failed delivery released its files: it is no longer in flight.
    assert loop._running_files == []  # noqa: SLF001 - the released gate, proved directly


# t-GH-752: the loop retries an issue after a transient failure
# ---------------------------------------------------------------------------


class _ReasonedDeliveryError(RuntimeError):
    """A delivery failure naming its reason and optionally its engine.

    The loop learns why a delivery failed from the exception it caught: a
    failure carries a ``reason`` code such as ``engine_closed``, and the
    loop's own transient set decides which of those a retry may pass. A
    failure that names an ``engine`` also feeds the unhealthy-engine stop
    (t-GH-754), and a failure that names a ``failed_test`` feeds the
    checks-broken pause when its reason is ``local_checks_failed`` (t-GH-846).
    This stands in for a real delivery whose failure names one of the codes on
    the engine that ran.
    """

    def __init__(self, reason: str, *, engine: str | None = None, failed_test: str | None = None) -> None:
        """Bind the reason code, the engine name, and possibly the failing test."""
        super().__init__(reason)
        self.reason = reason
        if engine is not None:
            self.engine = engine
        if failed_test is not None:
            self.failed_test = failed_test


def _fails_once_then_delivers(*, reason: str, calls: dict[str, object]):
    """A deliver that fails once with ``reason``, then delivers.

    ``calls`` counts the attempts and names each picked external id, so a
    test can tell the held looks from the retry and the parking apart.
    """

    def deliver(chosen: BoardIssue) -> str:
        calls["n"] = int(calls.get("n") or 0) + 1
        calls.setdefault("ids", []).append(chosen.external_id)
        if calls["n"] == 1:
            raise _ReasonedDeliveryError(reason)
        return f"PR-{chosen.external_id}"

    return deliver


def _always_fails(*, reason: str) -> Callable[[BoardIssue], str]:
    """A deliver that always raises the same reason-carrying failure."""

    def deliver(_chosen: BoardIssue) -> str:
        raise _ReasonedDeliveryError(reason)

    return deliver


def _always_fails_bare() -> Callable[[BoardIssue], str]:
    """A deliver that always raises a failure naming no reason.

    A bare (unreasoned) failure is not one a retry would pass, so the loop
    leaves it parked in ``_started`` with no ``loop.parked`` event: the
    at-once park event is reserved for the named deterministic reasons
    (t-GH-753), and a refusal or unexplained error keeps the old silent
    behaviour.
    """

    def deliver(_chosen: BoardIssue) -> str:
        message = "engine failed"
        raise RuntimeError(message)

    return deliver


def _mixed_failures(*, calls: dict[str, object]) -> Callable[[BoardIssue], str]:
    """A deliver: 753 always fails deterministically, 754 fails once transiently then delivers.

    ``calls`` counts the attempts per issue, so a test can tell the transient
    issue's second pick (its retry) from the deterministic issue's at-once
    park.
    """

    def deliver(chosen: BoardIssue) -> str:
        key = chosen.external_id
        calls[key] = int(calls.get(key) or 0) + 1
        if key == "753":
            error = "verify_failed"
            raise _ReasonedDeliveryError(error)
        if calls[key] == 1:
            error = "engine_closed"
            raise _ReasonedDeliveryError(error)
        return f"PR-{key}"

    return deliver


def test_a_transient_failure_is_picked_again_after_three_looks():
    """AC1/AC3: a transient failure earns a retry, only after 3 looks.

    The 2026-12-12 night: an issue that had failed once was never re-picked
    in the same run, so the loop sat on ``loop.no_eligible`` for hours. Here
    the first pick fails with ``engine_closed`` (a transient reason) and the
    second passes. The retry must not start before 3 looks have passed — a
    3-cycle run picks the issue once and no more — and must start afterwards:
    a 4th cycle picks it again and delivers, with no ``loop.parked``.
    """
    calls: dict[str, object] = {}
    held_events = Recorded()
    held = BoardLoop(
        fetch=lambda: [issue("752", labels=("type:delivery",))],
        deliver=_fails_once_then_delivers(reason="engine_closed", calls=calls),
        on_event=held_events.on_event,
    )

    assert held.run(max_cycles=3, sleep=wait_for_lanes, interval_s=60) == 1
    assert calls["n"] == 1  # held through the three looks: not retried early
    assert not [kind for kind, _ in held_events.events if kind == "loop.parked"]

    calls = {}
    retried_events = Recorded()
    retried = BoardLoop(
        fetch=lambda: [issue("752", labels=("type:delivery",))],
        deliver=_fails_once_then_delivers(reason="engine_closed", calls=calls),
        on_event=retried_events.on_event,
    )

    assert retried.run(max_cycles=4, sleep=wait_for_lanes, interval_s=60) == 2
    assert calls["ids"] == ["752", "752"]  # picked again once the hold passed
    picked = [payload for kind, payload in retried_events.events if kind == "loop.picked"]
    assert [payload["external_id"] for payload in picked] == ["752", "752"]
    kinds = [kind for kind, _ in retried_events.events]
    assert kinds.count("loop.failed") == 1
    assert kinds.count("loop.delivered") == 1  # the retry delivered
    assert not any(kind == "loop.parked" for kind in kinds)


@pytest.mark.parametrize("reason", ["timeout", "no_change"])
def test_the_other_transient_reasons_are_retried_too(reason: str):
    """AC1: ``timeout`` and ``no_change`` earn their one retry as well.

    The transient set is ``engine_closed``, ``timeout`` and ``no_change``;
    ``engine_closed`` is proven above, so here each of the other two names a
    retry that delivers on the second pick.
    """
    calls: dict[str, object] = {}
    events = Recorded()
    loop = BoardLoop(
        fetch=lambda: [issue("752", labels=("type:delivery",))],
        deliver=_fails_once_then_delivers(reason=reason, calls=calls),
        on_event=events.on_event,
    )

    assert loop.run(max_cycles=4, sleep=wait_for_lanes, interval_s=60) == 2
    assert calls["ids"] == ["752", "752"]
    kinds = [kind for kind, _ in events.events]
    assert kinds.count("loop.failed") == 1
    assert not any(kind == "loop.parked" for kind in kinds)


def test_a_retry_logs_which_attempt_follows_and_how_many_failed():
    """DEL-R14: before the retry the log reads ``attempt 2 follows, 1 of 3 failed``."""
    events = Recorded()
    loop = BoardLoop(
        fetch=lambda: [issue("419", labels=("type:delivery",))],
        deliver=_fails_once_then_delivers(reason="no_change", calls={"ids": []}),
        on_event=events.on_event,
    )

    loop.run(max_cycles=4, sleep=wait_for_lanes, interval_s=60)

    retries = [payload for kind, payload in events.events if kind == "loop.retry"]
    assert retries == [{"external_id": "419", "line": "attempt 2 follows, 1 of 3 failed"}]


def test_an_issue_is_parked_for_the_run_after_its_second_failure():
    """AC2/AC3: after 2 failed attempts the issue is parked for that run.

    A transient failure gets exactly one retry (after 3 looks); a second
    failed attempt parks the issue for the run: ``loop.parked`` names the
    attempt count and the failure reasons, the issue is not picked again in
    the same run, and a fresh run may try it again.
    """
    events = Recorded()
    loop = BoardLoop(
        fetch=lambda: [issue("753", labels=("type:delivery",))],
        deliver=_always_fails(reason="no_change"),
        on_event=events.on_event,
    )

    deliveries = loop.run(max_cycles=12, sleep=wait_for_lanes, interval_s=60)

    picked = [payload["external_id"] for kind, payload in events.events if kind == "loop.picked"]
    assert picked == ["753", "753"]  # attempt 1, its one retry, then parked
    assert deliveries == 2
    failed = [payload for kind, payload in events.events if kind == "loop.failed"]
    assert len(failed) == 2
    parked = [payload for kind, payload in events.events if kind == "loop.parked"]
    assert len(parked) == 1
    assert parked[0]["external_id"] == "753"
    assert parked[0]["attempts"] == 2
    assert parked[0]["reasons"] == ["no_change", "no_change"]
    assert not [kind for kind, _ in events.events if kind == "loop.delivered"]

    # A fresh run may try the parked issue again: this run's state does not
    # survive it, and the board still shows the issue eligible.
    fresh = Recorded()
    again = BoardLoop(
        fetch=lambda: [issue("753", labels=("type:delivery",))],
        deliver=_always_fails(reason="no_change"),
        on_event=fresh.on_event,
    )
    assert again.run(max_cycles=1, sleep=wait_for_lanes, interval_s=60) == 1
    fresh_picked = [payload for kind, payload in fresh.events if kind == "loop.picked"]
    assert fresh_picked[0]["external_id"] == "753"


def test_a_permanent_failure_is_never_retried_in_the_run():
    """Only the transient reasons are retried; anything else stays parked.

    A failure that names no transient reason (a refusal, an unexplained
    error) is not one a retry would pass, so the issue is never picked again
    in this run: one pick, one ``loop.failed``, and the loop idles on it
    instead of spending another 30 minutes on the same failure. And because
    it names no deterministic reason either, it parks silently: no
    ``loop.parked`` event, which the at-once park rule reserves for the three
    named reasons (t-GH-753).
    """
    events = Recorded()
    loop = BoardLoop(
        fetch=lambda: [issue("754", labels=("type:delivery",))],
        deliver=_always_fails_bare(),
        on_event=events.on_event,
    )

    deliveries = loop.run(max_cycles=5, sleep=wait_for_lanes, interval_s=60)

    assert deliveries == 1
    picked = [payload["external_id"] for kind, payload in events.events if kind == "loop.picked"]
    assert picked == ["754"]  # never re-picked: no transient reason
    assert len([kind for kind, _ in events.events if kind == "loop.failed"]) == 1
    assert not any(kind == "loop.parked" for kind, _ in events.events)


@pytest.mark.parametrize("reason", ["message_table", "verify_failed", "already_started"])
def test_a_deterministic_failure_parks_its_issue_at_once(reason: str):
    """The three deterministic reasons park at once, naming the reason.

    A failure whose outcome is the same on every try — a commit message the
    message rules refuse, a result that cannot be verified, an issue another
    worker already started — parks the issue for this run on its first
    failure: one pick, one ``loop.failed``, one ``loop.parked`` naming the
    reason, and no second pick in the run however many looks it waits (the
    issue stays in the started set, so only a fresh run may try it again).
    """
    events = Recorded()
    loop = BoardLoop(
        fetch=lambda: [issue("753", labels=("type:delivery",))],
        deliver=_always_fails(reason=reason),
        on_event=events.on_event,
    )

    deliveries = loop.run(max_cycles=6, sleep=wait_for_lanes, interval_s=60)

    picked = [payload["external_id"] for kind, payload in events.events if kind == "loop.picked"]
    assert picked == ["753"]  # parked at once: never re-picked this run
    assert deliveries == 1
    assert len([kind for kind, _ in events.events if kind == "loop.failed"]) == 1
    parked = [payload for kind, payload in events.events if kind == "loop.parked"]
    assert len(parked) == 1
    assert parked[0]["external_id"] == "753"
    assert parked[0]["title"] == "issue 753"
    assert parked[0]["attempts"] == 1
    assert parked[0]["reasons"] == [reason]
    assert not [kind for kind, _ in events.events if kind == "loop.delivered"]


def test_a_transient_failure_is_still_retried_beside_a_deterministic_park():
    """A deterministic park never costs the transient retry in the same run.

    One run holds both kinds of failure: issue 753 fails with
    ``verify_failed`` (a reason a retry would only repeat, so it parks at
    once) and issue 754 fails once with ``engine_closed`` (transient) before
    delivering. The parked 753 is never picked again, while 754 is still
    picked a second time and delivered — the at-once park never takes the
    board down with it.
    """
    calls: dict[str, object] = {}
    events = Recorded()
    loop = BoardLoop(
        fetch=lambda: [
            issue("753", labels=("type:delivery", "prio:1"), body="- src/a.py\n"),
            issue("754", labels=("type:delivery", "prio:2"), body="- src/b.py\n"),
        ],
        deliver=_mixed_failures(calls=calls),
        on_event=events.on_event,
        select_fn=pick,
    )

    chosen = []
    for _ in range(6):
        issue_at = loop.run_once()
        if issue_at is not None:
            chosen.append(issue_at.external_id)

    assert chosen == ["753", "754", "754"]  # 753 parked at once; 754 retried and delivered
    picked = [payload["external_id"] for kind, payload in events.events if kind == "loop.picked"]
    assert picked == chosen
    parked = [payload for kind, payload in events.events if kind == "loop.parked"]
    assert len(parked) == 1
    assert parked[0]["external_id"] == "753"
    assert parked[0]["reasons"] == ["verify_failed"]
    succeeded = [payload["external_id"] for kind, payload in events.events if kind == "loop.delivered"]
    assert succeeded == ["754"]
    assert calls == {"753": 1, "754": 2}  # never a second attempt on the parked issue


def test_worker_tags_never_break_the_version_resolution(tmp_path: pathlib.Path) -> None:
    """A partial/aborted worker tag cannot take the build's version down.

    PR #626 for this issue was closed as partial because its CI build died:
    ``git describe`` found the deepest tag, ``partial/GH/20261210T160431Z`` (a
    partial-release tag the delivery itself had just written, t-GH-488), and
    hatch-vcs raised ``Can't parse version``, failing every clean
    ``uv sync``. The fix lives in ``[tool.hatch.version]``: ``git describe``
    is restricted with ``--match`` to real ``<digits>.<digits>`` version tags
    and ``fallback-version`` covers a source with none. This guard proves both:
    the configured ``--match`` glob skips a worker tag on HEAD (no version tag
    is found), and the fallback is present so a build never dies for want of a
    release tag.
    """
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "f").write_text("x\n")
    for command in (
        ["init", "-q"],
        ["config", "user.email", "t@t"],
        ["config", "user.name", "t"],
        ["add", "."],
    ):
        subprocess.run(["git", *command], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-qm", "init"], cwd=repo, check=True, capture_output=True)
    subprocess.run(
        ["git", "tag", "partial/GH-623/20261210T160431Z"], cwd=repo, check=True, capture_output=True
    )

    project_root = pathlib.Path(__file__).resolve().parents[1]
    config = _hatch_version_config(project_root)
    describe_args = ["git", "describe", "--tags", "--long", *config["match_args"]]
    # The worker tag carrying digits matches the default ``*[0-9]*`` glob, proving the
    # restriction is what saves the build; with it, no version tag is found on HEAD.
    loose = subprocess.run(
        ["git", "describe", "--tags", "--long", "--match", "*[0-9]*"],
        cwd=repo,
        check=False,
        capture_output=True,
        text=True,
    )
    assert "partial/GH-623" in loose.stdout or "partial/GH-623" in loose.stderr, loose.stdout
    tight = subprocess.run(describe_args, cwd=repo, check=False, capture_output=True, text=True)
    assert tight.returncode != 0  # no version-matching tag found: fallback is required
    assert config["fallback_version"]  # so the build still resolves a version


def _hatch_version_config(project_root: pathlib.Path) -> dict[str, object]:
    """The ``[tool.hatch.version]`` build-version configuration, read live.

    The package version comes from VCS tags (``source = "vcs"``); the keys
    that keep dev-org worker tags from taking the build down are
    ``fallback-version`` and the version-only ``git describe --match`` glob in
    ``raw-options.git_describe_command``. Reading the real file means this
    guard tracks the configuration it protects instead of a copy of it.
    """
    data = tomllib.loads((project_root / "pyproject.toml").read_text(encoding="utf-8"))
    version = data["tool"]["hatch"]["version"]
    describe = version.get("raw-options", {}).get("git_describe_command")
    assert isinstance(describe, list), "git_describe_command must be configured in raw-options"
    match = describe[describe.index("--match") + 1] if "--match" in describe else ""
    return {"fallback_version": version.get("fallback-version"), "match_args": ["--match", match]}


def test_fetch_open_issues_resolves_the_depends_section(monkeypatch) -> None:
    """A ``## Depends on`` number carries its state into the pick (BOARD-R13).

    The open board gives ``open``; one read of the closed issues tells a
    completed dependency from one closed as not planned, so an issue can
    never run before a dependency it still needs.
    """
    open_payload = [
        {"number": 4, "title": "dep", "labels": [], "body": ""},
        {"number": 7, "title": "dependent", "labels": [], "body": "## Depends on\n\n- #4\n- #81\n"},
    ]

    def fake_gh():
        return "gh"

    def fake_run(cmd, **kwargs):
        del kwargs
        if "issue" in cmd and "list" in cmd:
            closed = "--state" in cmd and cmd[cmd.index("--state") + 1] == "closed"
            stdout = (
                json.dumps([{"number": 81, "stateReason": "NOT_PLANNED"}])
                if closed
                else json.dumps(open_payload)
            )
        else:
            stdout = "[]"
        return type("R", (), {"returncode": 0, "stdout": stdout, "stderr": ""})()

    monkeypatch.setattr(cli, "_gh", fake_gh)
    monkeypatch.setattr(subprocess, "run", fake_run)

    issues = cli._fetch_open_issues("owner/repo")  # noqa: SLF001 - direct helper test
    by_number = {issue.external_id: issue for issue in issues}
    assert by_number["7"].dependencies == {"4": "open", "81": "not_planned"}


def test_fetch_open_issues_makes_one_pr_list_call_for_the_whole_board(monkeypatch) -> None:
    """The open-PR flag is read in one PR-list call, not one per issue.

    The reader once ran a ``gh pr list --head`` subprocess for every open
    issue (an N+1 that took ~52 s on a full board). It now fetches every
    branch that has an open PR in a single combined call and looks each flag
    up in that set, so the number of PR-list subprocesses no longer grows
    with the board and stays at exactly one (issue #527).
    """
    open_payload = [
        {"number": 4, "title": "four", "labels": [], "body": ""},
        {"number": 7, "title": "seven", "labels": [], "body": ""},
        {"number": 9, "title": "nine", "labels": [], "body": ""},
    ]
    pr_payload = [
        {"number": 101, "headRefName": "devorg-t-GH-4-fix"},
        {"number": 102, "headRefName": "devorg-t-GH-9-fix"},
    ]
    calls: list[str] = []

    def fake_gh():
        return "gh"

    def fake_run(cmd, **kwargs):
        del kwargs
        calls.append(" ".join(cmd))
        if "issue" in cmd and "list" in cmd:
            stdout = json.dumps(open_payload)
        elif "pr" in cmd and "list" in cmd:
            stdout = json.dumps(pr_payload)
        else:
            stdout = "[]"
        return type("R", (), {"returncode": 0, "stdout": stdout, "stderr": ""})()

    monkeypatch.setattr(cli, "_gh", fake_gh)
    monkeypatch.setattr(subprocess, "run", fake_run)

    issues = cli._fetch_open_issues("owner/repo")  # noqa: SLF001 - direct helper test
    by_number = {issue.external_id: issue for issue in issues}

    pr_calls = [call for call in calls if "pr" in call and "list" in call]
    assert len(pr_calls) == 1
    assert "headRefName" in pr_calls[0]
    # The combined call carries the delivered branch set: only the issues whose
    # branch now has an open PR are flagged (drafts included, as before).
    assert by_number["4"].has_open_pr is True
    assert by_number["7"].has_open_pr is False
    assert by_number["9"].has_open_pr is True


def test_fetch_open_issues_survives_a_pr_list_failure(monkeypatch) -> None:
    """A PR-list failure leaves every flag false, never raising (best-effort).

    The flag is extra in-flight information; a board whose PR read fails must
    still select and deliver as a board with no open PRs would. The reader
    turns a failed or unparsable answer into an empty set instead of crashing
    the command the board backs (issue #527).
    """
    open_payload = [{"number": 4, "title": "four", "labels": [], "body": ""}]

    def fake_gh():
        return "gh"

    def fake_run(cmd, **kwargs):
        del kwargs
        if "issue" in cmd and "list" in cmd:
            stdout = json.dumps(open_payload)
        elif "pr" in cmd and "list" in cmd:
            return type("R", (), {"returncode": 1, "stdout": "", "stderr": "rate limited"})()
        else:
            stdout = "[]"
        return type("R", (), {"returncode": 0, "stdout": stdout, "stderr": ""})()

    monkeypatch.setattr(cli, "_gh", fake_gh)
    monkeypatch.setattr(subprocess, "run", fake_run)

    issues = cli._fetch_open_issues("owner/repo")  # noqa: SLF001 - direct helper test
    assert len(issues) == 1
    assert issues[0].has_open_pr is False


def test_fetch_open_issues_flag_is_false_when_no_branch_has_a_pr(monkeypatch) -> None:
    """A board with no open PRs flags none of its issues (issue #527)."""
    open_payload = [
        {"number": 4, "title": "four", "labels": [], "body": ""},
        {"number": 7, "title": "seven", "labels": [], "body": ""},
    ]

    def fake_gh():
        return "gh"

    def fake_run(cmd, **kwargs):
        del kwargs
        if "issue" in cmd and "list" in cmd:
            stdout = json.dumps(open_payload)
        elif "pr" in cmd and "list" in cmd:
            stdout = "[]"
        else:
            stdout = "[]"
        return type("R", (), {"returncode": 0, "stdout": stdout, "stderr": ""})()

    monkeypatch.setattr(cli, "_gh", fake_gh)
    monkeypatch.setattr(subprocess, "run", fake_run)

    issues = cli._fetch_open_issues("owner/repo")  # noqa: SLF001 - direct helper test
    assert all(not issue.has_open_pr for issue in issues)


# ---------------------------------------------------------------------------
# The refuse-at-start guard (t-GH-441): a checkout behind origin/main
# ---------------------------------------------------------------------------


def test_the_loop_refuses_a_checkout_behind_origin_main() -> None:
    """A behind checkout never starts a delivery: the loop refuses to run.

    Regression for the 2026-12-05 night, when an old health automation
    resurrected a loop from a checkout 45 commits behind origin/main and
    that stale selection picked non-ready issues and started engine
    sessions. The loop compares its checkout with origin/main before the
    first cycle; a behind checkout refuses with the commit it has and the
    one it needs, and nothing is delivered.
    """
    recorded = Recorded()
    loop = BoardLoop(
        fetch=lambda: [issue("1", labels=("type:delivery",))],
        deliver=recorded.deliver,
        on_event=recorded.on_event,
        check_checkout=lambda: CheckoutStatus(head="abc1234", needed="def5678", behind=True),
    )

    with pytest.raises(CheckoutStaleError) as raised:
        loop.run(max_cycles=3, sleep=wait_for_lanes, interval_s=60)

    assert recorded.started == []  # no session started
    assert raised.value.status.head == "abc1234"
    assert raised.value.status.needed == "def5678"
    refused = [e for e in recorded.events if e[0] == "loop.refused"]
    assert refused == [("loop.refused", {"reason": "stale_checkout", "head": "abc1234", "needed": "def5678"})]


def test_the_loop_runs_normally_on_an_up_to_date_checkout() -> None:
    """An up-to-date checkout runs normally: the guard lets it through."""
    recorded = Recorded()
    loop = BoardLoop(
        fetch=lambda: [issue("1", labels=("type:delivery",))],
        deliver=recorded.deliver,
        on_event=recorded.on_event,
        check_checkout=lambda: CheckoutStatus(head="abc1234", needed="abc1234", behind=False),
    )

    deliveries = loop.run(max_cycles=1, sleep=wait_for_lanes, interval_s=60)

    assert deliveries == 1
    assert recorded.started == ["1"]
    assert not [e for e in recorded.events if e[0] == "loop.refused"]


def test_an_incomparable_checkout_runs_normally() -> None:
    """A checkout that cannot be compared (no git, no origin/main) is not refused.

    An installed program has no checkout to be behind (DEL-R35 is a later
    slice); the guard only refuses what it can prove is behind.
    """
    recorded = Recorded()
    loop = BoardLoop(
        fetch=lambda: [issue("1", labels=("type:delivery",))],
        deliver=recorded.deliver,
        on_event=recorded.on_event,
        check_checkout=lambda: None,
    )

    deliveries = loop.run(max_cycles=1, sleep=wait_for_lanes, interval_s=60)

    assert deliveries == 1
    assert recorded.started == ["1"]


def test_work_with_loop_flag_refuses_a_behind_checkout(monkeypatch, capsys) -> None:
    """dev-org work --loop exits non-zero with one clear line on a behind checkout.

    The refusal is the CLI-R24 / DEL-R32 surface of the guard: instead of
    starting a session, the command names the commit the checkout has and
    the one it needs and exits non-zero (t-GH-441).
    """
    monkeypatch.setattr(
        checkout_staleness,
        "checkout_staleness",
        lambda: CheckoutStatus(head="abc1234", needed="def5678", behind=True),
    )
    monkeypatch.setattr(board_wiring, "fetch_open_issues", lambda *_a, **_k: [])
    # The command's label probe and delivered-reader reach the real board, so
    # a test replaces them with stand-ins (issue #4809).
    monkeypatch.setattr(board_wiring, "ensure_loop_labels", lambda _repo: None)
    monkeypatch.setattr(board_wiring, "delivered_reader", lambda _repo: lambda _numbers: frozenset())
    # The merge timer's workspace sweep asks GitHub which issues are still
    # open; this checkout shows none open (issue #4809).
    monkeypatch.setattr(workspace_round, "open_issues", lambda _repo: set())

    args = argparse.Namespace(
        repo="owner/repo",
        loop=True,
        interval=0.0,
        max_cycles=2,
        dry_run=False,
    )
    code = cli.work(args)

    assert code == 1
    out = capsys.readouterr().out
    assert "behind origin/main" in out
    assert "abc1234" in out
    assert "def5678" in out


def _git(*args: str, cwd: str) -> None:
    """Run one git command in a scratch repository (tests only, DEL-R38)."""
    done = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=False)
    assert done.returncode == 0, f"git {' '.join(args)}: {done.stderr}"


def test_the_staleness_probe_reads_a_real_git_repo(tmp_path) -> None:
    """The probe compares HEAD with origin/main in a real repository.

    The loop's guard is only as good as the probe that feeds it: this proves
    the git comparison itself — a checkout behind origin/main reports
    ``behind`` with the commit it has and the one it needs, and a checkout
    at origin/main does not — against a scratch repository, never the
    operator's (DEL-R38).
    """
    remote = tmp_path / "remote"
    checkout = tmp_path / "checkout"
    remote.mkdir()
    _git("init", "--bare", "-q", str(remote), cwd=str(tmp_path))
    checkout.mkdir()
    _git("init", "-q", cwd=str(checkout))
    _git("config", "user.email", "t@example.com", cwd=str(checkout))
    _git("config", "user.name", "Test", cwd=str(checkout))
    _git("remote", "add", "origin", str(remote), cwd=str(checkout))
    _git("checkout", "-q", "-b", "main", cwd=str(checkout))
    (checkout / "one.txt").write_text("one\n")
    _git("add", "one.txt", cwd=str(checkout))
    _git("commit", "-q", "-m", "one", cwd=str(checkout))
    _git("push", "-q", "-u", "origin", "main", cwd=str(checkout))

    # An up-to-date checkout is not behind.
    current = checkout_staleness.checkout_staleness(checkout)
    assert current is not None
    assert current.behind is False

    # The remote main advances; the checkout stays behind it.
    (checkout / "two.txt").write_text("two\n")
    _git("add", "two.txt", cwd=str(checkout))
    _git("commit", "-q", "-m", "two", cwd=str(checkout))
    _git("push", "-q", "origin", "main", cwd=str(checkout))
    needed_sha = _git_sha(checkout)  # origin/main's short sha before the reset
    _git("reset", "-q", "--hard", "HEAD~1", cwd=str(checkout))
    head_sha = _git_sha(checkout)
    behind = checkout_staleness.checkout_staleness(checkout)
    assert behind is not None
    assert behind.behind is True
    assert behind.head == head_sha
    assert behind.needed == needed_sha
    assert behind.head != behind.needed


# ---------------------------------------------------------------------------
# t-GH-463: the two delivery lanes (DEL-R15)
# ---------------------------------------------------------------------------


class _ParallelRun:
    """Drive a BoardLoop on a background thread so blocked lanes can be watched.

    ``deliver`` in the loop blocks until the test releases its lane; running
    ``run()`` on a thread lets the test inspect what is in flight and then
    release the lanes, so concurrency is proven, not just assumed.
    """

    def __init__(self, loop: BoardLoop, *, max_cycles: int) -> None:
        self.loop = loop
        self.max_cycles = max_cycles
        self.deliveries = 0
        self.done = threading.Event()
        self.thread = threading.Thread(target=self._run, daemon=True)

    def _run(self) -> None:
        self.deliveries = self.loop.run(max_cycles=self.max_cycles, sleep=lambda _seconds: None, interval_s=0)
        self.done.set()

    def start(self) -> _ParallelRun:
        """Begin the loop on its own thread."""
        self.thread.start()
        return self

    def stop(self) -> _ParallelRun:
        """Ask the loop to stop at its next cycle boundary (safe to call anytime)."""
        self.loop.request_stop()
        return self

    def join(self, timeout: float = 10) -> _ParallelRun:
        """Wait for the loop's run to finish."""
        self.thread.join(timeout)
        return self


def _blocking_deliver(releases: dict[str, threading.Event], observed: list[frozenset[str]]):
    """A deliver that records which issues are in flight together, then blocks.

    ``observed`` collects one frozenset of in-flight external ids each time a
    delivery starts, so a test can assert whether a second lane joined the
    first, and that never more than two are in flight at once.
    """
    active: list[str] = []

    def deliver(chosen: BoardIssue) -> object:
        active.append(chosen.external_id)
        observed.append(frozenset(active))
        releases[chosen.external_id].wait(timeout=10)
        active.remove(chosen.external_id)
        return {"pr": chosen.external_id}

    return deliver


def _wait_for(samples: list[frozenset[str]], condition, timeout: float = 5) -> bool:
    """Poll ``samples`` until ``condition`` holds over some sample, or timeout."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if any(condition(sample) for sample in samples):
            return True
        time.sleep(0.005)
    return any(condition(sample) for sample in samples)


def test_two_non_overlapping_eligible_issues_run_concurrently():
    """AC1/DEL-R15: a second delivery starts while the first is still in flight.

    The board holds two non-overlapping eligible issues. The loop must start
    the second on its own lane while the first has not finished, so both are
    in flight at once (the whole point of t-GH-463's second lane).
    """
    releases = {"1": threading.Event(), "2": threading.Event()}
    observed: list[frozenset[str]] = []
    board = [
        issue("1", labels=("prio:1",), body="## Expected files\n- src/a.py\n"),
        issue("2", labels=("prio:1",), body="## Expected files\n- src/b.py\n"),
    ]
    loop = BoardLoop(fetch=lambda: list(board), deliver=_blocking_deliver(releases, observed))
    run = _ParallelRun(loop, max_cycles=4).start()

    # The second lane joined while the first was still in flight: two lanes.
    assert _wait_for(observed, lambda sample: sample == frozenset({"1", "2"}))
    releases["1"].set()
    releases["2"].set()
    run.join()
    assert run.deliveries == 2


def test_overlapping_second_candidate_waits_for_the_first_lane():
    """AC5: an overlapping second candidate waits; it never starts in parallel.

    Two issues share ``src/shared.py``. While the first delivery runs, the
    interference gate (issue #335) holds the second: the observed in-flight set
    never has more than one element, and the second only starts once the first
    releases its lane.
    """
    releases = {"1": threading.Event(), "2": threading.Event()}
    observed: list[frozenset[str]] = []
    board = [
        issue("1", labels=("prio:2",), body="## Expected files\n- src/shared.py\n"),
        issue("2", labels=("prio:1",), body="## Expected files\n- src/shared.py\n"),
    ]
    loop = BoardLoop(fetch=lambda: list(board), deliver=_blocking_deliver(releases, observed))
    run = _ParallelRun(loop, max_cycles=None).start()

    # The first (highest-priority) delivery is in flight; the second must not
    # join it now, because both want the same file.
    assert _wait_for(observed, lambda sample: sample == frozenset({"2"}))
    time.sleep(0.05)
    assert all(len(sample) == 1 for sample in observed)  # never in parallel
    releases["2"].set()  # release the one in flight
    # Once its lane is free, the overlapping peer is eligible and starts.
    assert _wait_for(observed, lambda sample: sample == frozenset({"1"}))
    releases["1"].set()
    run.stop().join()
    assert run.deliveries == 2  # both eventually delivered, never together


def test_a_third_candidate_waits_when_two_lanes_are_busy():
    """AC5/DEL-R15: never more than two concurrent deliveries.

    Three non-overlapping eligible issues. The loop fills two lanes; the third
    must wait even though nothing overlaps it, because ``max_concurrent`` is 2.
    Once a lane frees, the third joins it.
    """
    releases = {"1": threading.Event(), "2": threading.Event(), "3": threading.Event()}
    observed: list[frozenset[str]] = []
    board = [
        issue("1", labels=("prio:1",), body="## Expected files\n- src/a.py\n"),
        issue("2", labels=("prio:1",), body="## Expected files\n- src/b.py\n"),
        issue("3", labels=("prio:1",), body="## Expected files\n- src/c.py\n"),
    ]
    loop = BoardLoop(fetch=lambda: list(board), deliver=_blocking_deliver(releases, observed))
    run = _ParallelRun(loop, max_cycles=None).start()

    # Two lanes fill. The third never runs while two are busy.
    assert _wait_for(observed, lambda sample: sample == frozenset({"1", "2"}))
    time.sleep(0.05)
    assert not any(3 in sample for sample in observed)  # the third waits
    releases["1"].set()  # free one lane
    # The third joins the remaining lane once one frees.
    assert _wait_for(observed, lambda sample: sample == frozenset({"2", "3"}))
    releases["2"].set()
    releases["3"].set()
    run.stop().join()
    assert run.deliveries == 3
    assert not any(len(sample) > 2 for sample in observed)  # never three at once


def test_a_restart_does_not_double_start_either_lane():
    """AC5: a restart after both lanes ran does not start a second owner.

    Two non-overlapping issues are delivered in parallel; the board is
    re-fetched with both issues now carrying a branch (their durable lease),
    and a fresh loop must not re-start either lane.
    """
    releases = {"1": threading.Event(), "2": threading.Event()}
    observed: list[frozenset[str]] = []
    board = [
        issue("1", labels=("prio:1",), body="## Expected files\n- src/a.py\n"),
        issue("2", labels=("prio:1",), body="## Expected files\n- src/b.py\n"),
    ]
    first = BoardLoop(fetch=lambda: list(board), deliver=_blocking_deliver(releases, observed))
    run = _ParallelRun(first, max_cycles=4).start()
    assert _wait_for(observed, lambda sample: sample == frozenset({"1", "2"}))
    releases["1"].set()
    releases["2"].set()
    run.join()
    assert run.deliveries == 2

    # "Restart": a fresh loop over a board where both issues now have a branch.
    restarted: list[str] = []
    fresh_board = [
        issue("1", labels=("prio:1",), body="## Expected files\n- src/a.py\n", has_branch=True),
        issue("2", labels=("prio:1",), body="## Expected files\n- src/b.py\n", has_branch=True),
    ]
    second = BoardLoop(fetch=lambda: list(fresh_board), deliver=lambda c: restarted.append(c.external_id))
    deliveries = second.run(max_cycles=3, sleep=wait_for_lanes, interval_s=0)
    assert deliveries == 0
    assert restarted == []


def test_two_lane_picked_and_delivered_events_name_the_lane():
    """AC4: ``loop.picked``/``loop.delivered`` events name each delivery's lane."""
    releases = {"1": threading.Event(), "2": threading.Event()}
    observed: list[frozenset[str]] = []
    events: list[tuple[str, dict[str, object]]] = []
    board = [
        issue("1", labels=("prio:1",), body="## Expected files\n- src/a.py\n"),
        issue("2", labels=("prio:1",), body="## Expected files\n- src/b.py\n"),
    ]
    loop = BoardLoop(
        fetch=lambda: list(board),
        deliver=_blocking_deliver(releases, observed),
        on_event=lambda t, p: events.append((t, p)),
    )
    run = _ParallelRun(loop, max_cycles=4).start()
    assert _wait_for(observed, lambda sample: sample == frozenset({"1", "2"}))
    picked = [p for t, p in events if t == "loop.picked"]
    assert {p["external_id"] for p in picked} == {"1", "2"}
    assert {p.get("lane") for p in picked} == {"a", "b"}  # two distinct lanes
    releases["1"].set()
    releases["2"].set()
    run.join()
    delivered = [p for t, p in events if t == "loop.delivered"]
    assert {p["external_id"] for p in delivered} == {"1", "2"}
    assert {p.get("lane") for p in delivered} == {"a", "b"}


def _git_sha(checkout) -> str:
    """The short sha of a scratch checkout's HEAD (tests only)."""
    done = subprocess.run(
        ["git", "-C", str(checkout), "rev-parse", "--short", "HEAD"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert done.returncode == 0
    return done.stdout.strip()


def test_a_stop_that_arrives_during_the_pause_is_written_down():
    """A marker stop seen only at the top of the next cycle still emits ``loop.stopping``.

    The night deaths of 10-11 Dec: the shared ``loop-stop`` marker appeared
    while the loop slept between cycles, the ``while`` condition saw it and
    the loop ended with no event, so the trace stopped without a reason.
    """
    marker = {"set": False}
    recorded = Recorded()
    loop = BoardLoop(
        fetch=lambda: [issue("1", labels=("type:delivery",))],
        deliver=recorded.deliver,
        on_event=recorded.on_event,
        stop_requested=lambda: "dev-org interrupt" if marker["set"] else None,
    )

    # The request lands while the loop waits.
    deliveries = loop.run(max_cycles=5, sleep=then(lambda _s: marker.update(set=True)), interval_s=60)

    assert deliveries == 1
    stopping = [payload for kind, payload in recorded.events if kind == "loop.stopping"]
    assert stopping == [{"deliveries": 1, "cycles": 1, "requested_by": "dev-org interrupt"}]


def test_an_authorless_legacy_marker_stops_the_loop_as_author_unknown(tmp_path):
    """An empty or legacy marker still stops the loop, reporting ``author unknown``.

    A marker that names no author (the empty writes of the 10-11 Dec night, for
    example) is a pending stop like any other — the loop must not run on because
    it cannot name the writer — but ``loop.stopping`` says no one can be named.
    """
    marker = tmp_path / "loop-stop"
    marker.write_text("", encoding="utf-8")  # the legacy empty write
    stop_requested = loop_control._marker_author_caller(marker)  # noqa: SLF001 - the marker read surface
    recorded = Recorded()
    loop = BoardLoop(
        fetch=lambda: [issue("1", labels=("type:delivery",))],
        deliver=recorded.deliver,
        on_event=recorded.on_event,
        stop_requested=stop_requested,
    )
    assert loop.run(max_cycles=2, sleep=wait_for_lanes, interval_s=60) == 0
    stopping = [payload for kind, payload in recorded.events if kind == "loop.stopping"]
    assert stopping == [{"deliveries": 0, "cycles": 0, "requested_by": "author unknown"}]


def test_a_stop_asked_in_this_process_names_its_source():
    """A signal or caller stop is told apart from the shared marker in the event."""
    loop, recorded, sleeps = make_loop([issue("1", labels=("type:delivery",))])
    original = loop.deliver

    def deliver_then_stop(chosen: BoardIssue) -> str:
        loop.request_stop()
        return original(chosen)

    loop.deliver = deliver_then_stop
    run_with(loop, sleeps, max_cycles=3)

    stopping = [payload for kind, payload in recorded.events if kind == "loop.stopping"]
    assert [payload["requested_by"] for payload in stopping] == ["this process"]


def test_work_loop_says_so_when_the_marker_stopped_it(monkeypatch, capsys) -> None:
    """``work --loop`` prints the graceful-stop line for a marker stop, then consumes the marker.

    It used to consume the marker first and then ask ``requested_stop``,
    which reads the marker: a marker stop always looked like no stop, and
    the loop exited 0 without a line (the capture log's bare ``EXIT=0``).
    """
    monkeypatch.setattr(
        board_wiring, "fetch_open_issues", lambda *_a, **_k: [issue("1", labels=("type:delivery",))]
    )
    monkeypatch.setattr(checkout_staleness, "checkout_staleness", lambda: None)
    # The command's label probe and delivered-reader reach the real board, so
    # a test replaces them with stand-ins (issue #4809).
    monkeypatch.setattr(board_wiring, "ensure_loop_labels", lambda _repo: None)
    monkeypatch.setattr(stuck_pr_wiring, "open_prs", lambda _repo: [])  # each look reads them (issue #6297)
    monkeypatch.setattr(board_wiring, "delivered_reader", lambda _repo: lambda _numbers: frozenset())
    # The merge timer's workspace sweep asks GitHub which issues are still
    # open; the test's own board names them (issue #4809).
    monkeypatch.setattr(workspace_round, "open_issues", lambda _repo: {"1"})

    def deliver_while_a_stop_is_asked(*_args: object, **_kwargs: object) -> int:
        # A marker that is there at start-up is repaired as stale; this one
        # arrives mid-delivery, as `dev-org stop` (or a stray test) writes it.
        loop_control.write_loop_stop_request()  # the test's own marker (conftest moves it)
        return 0

    monkeypatch.setattr(cli, "_run_delivery", deliver_while_a_stop_is_asked)

    args = argparse.Namespace(repo="owner/repo", loop=True, interval=0.0, max_cycles=3, dry_run=False)
    code = cli.work(args)

    out = capsys.readouterr().out
    assert "graceful stop requested" in out
    assert not loop_control.STOP_MARKER.exists()  # consumed: one request stops the loop once
    assert code == 0


# ---------------------------------------------------------------------------
# t-GH-754: a run of failed deliveries on one engine stops the loop picking
# ---------------------------------------------------------------------------


def test_after_three_failures_in_a_row_the_loop_stops_picking_that_engine():
    """AC1: 3 failed deliveries in a row on one engine stop new deliveries.

    Three different issues fail in a row on the same engine (``opencode``);
    the loop writes ``loop.engine_unhealthy`` on the third and starts no new
    delivery on it for the rest of the run — at most 3 deliveries happen — and
    still runs its merge pass each look, so merging and reporting go on.
    """
    events = Recorded()
    merges: list[str] = []
    calls = {"n": 0}

    def deliver(_chosen: BoardIssue) -> str:
        calls["n"] += 1
        reason = "engine_closed"
        raise _ReasonedDeliveryError(reason, engine="opencode")

    loop = BoardLoop(
        fetch=lambda: [issue(f"{n}", labels=("type:delivery",)) for n in range(1, 9)],
        deliver=deliver,
        on_event=events.on_event,
        merge_pass=lambda: merges.append("pass"),
        clock=lambda: 0.0,
    )

    deliveries = loop.run(max_cycles=20, sleep=wait_for_lanes, interval_s=60)

    assert deliveries == 3  # 3 in a row, then nothing new starts
    assert calls["n"] == 3
    unhealthy = [p for kind, p in events.events if kind == "loop.engine_unhealthy"]
    assert len(unhealthy) == 1
    assert unhealthy[0]["engine"] == "opencode"
    assert unhealthy[0]["in_a_row"] == ENGINE_UNHEALTHY_AFTER
    assert unhealthy[0]["resumes_at"] == 0.0 + ENGINE_RECOVERY_S
    # The loop still merges and reports after the stop.
    assert len(merges) > ENGINE_UNHEALTHY_AFTER
    assert not [k for k, _ in events.events if k == "loop.delivered"]


def test_a_success_between_failures_resets_the_engine_streak():
    """AC2: one delivered issue resets the count, so the stop needs 3 after it.

    The second attempt succeeds, so the stop must wait for three fresh
    failures after that success: five deliveries in total (four failures,
    one success), never the three the pre-reset streak would have hit.
    """
    calls = {"n": 0}

    def deliver(chosen: BoardIssue) -> str:
        calls["n"] += 1
        if calls["n"] == 2:
            return f"PR-{chosen.external_id}"
        reason = "engine_closed"
        raise _ReasonedDeliveryError(reason, engine="opencode")

    events = Recorded()
    loop = BoardLoop(
        fetch=lambda: [issue(f"{n}", labels=("type:delivery",)) for n in range(1, 9)],
        deliver=deliver,
        on_event=events.on_event,
        clock=lambda: 0.0,
    )

    deliveries = loop.run(max_cycles=20, sleep=wait_for_lanes, interval_s=60)

    # Without a reset the third failure after the success would have stopped
    # it at 4 deliveries; with the reset it takes a fifth (the three fresh
    # failures) to stop, proving the success cleared the earlier count.
    unhealthy = [p for kind, p in events.events if kind == "loop.engine_unhealthy"]
    assert len(unhealthy) == 1
    assert calls["n"] == ENGINE_UNHEALTHY_AFTER + 2
    assert deliveries == ENGINE_UNHEALTHY_AFTER + 2
    assert len([p for kind, p in events.events if kind == "loop.delivered"]) == 1


def test_the_loop_starts_an_unhealthy_engine_again_after_the_wait():
    """AC3: after the recovery wait the loop tries the stopped engine again.

    Three failures in a row stop the engine at ``now + ENGINE_RECOVERY_S``.
    While the clock is still before that mark nothing new starts; at the mark
    the loop clears the stop and delivers again on its own, without a probe.
    """
    now = {"t": 0.0}
    calls = {"n": 0}
    events = Recorded()

    def deliver(chosen: BoardIssue) -> str:
        calls["n"] += 1
        if calls["n"] <= ENGINE_UNHEALTHY_AFTER:
            reason = "engine_closed"
            raise _ReasonedDeliveryError(reason, engine="opencode")
        return f"PR-{chosen.external_id}"

    loop = BoardLoop(
        fetch=lambda: [issue(f"{n}", labels=("type:delivery",)) for n in range(1, 9)],
        deliver=deliver,
        on_event=events.on_event,
        clock=lambda: now["t"],
        max_concurrent=1,  # one lane, so one start per cycle (t-GH-1070)
    )

    stopped = loop.run(max_cycles=10, sleep=wait_for_lanes, interval_s=60)
    assert stopped == ENGINE_UNHEALTHY_AFTER  # three in a row stopped it

    now["t"] = ENGINE_RECOVERY_S - 1.0  # still before the wait ends
    waiting = loop.run(max_cycles=6, sleep=wait_for_lanes, interval_s=60)
    assert waiting == 0  # nothing new starts before the wait

    now["t"] = ENGINE_RECOVERY_S  # the wait has passed
    resumed = loop.run(max_cycles=1, sleep=wait_for_lanes, interval_s=60)
    assert resumed == 1  # the engine starts again on its own
    assert calls["n"] == ENGINE_UNHEALTHY_AFTER + 1


def test_a_successful_probe_starts_an_unhealthy_engine_again():
    """AC3: a probe that answers true resumes the stopped engine before the wait.

    The loop asks ``probe_engine`` each look while the engine is unhealthy; a
    true answer clears the stop so a delivery starts even though the 30-minute
    mark has not yet been reached.
    """
    now = {"t": 0.0}
    probes = {"n": 0}
    calls = {"n": 0}
    events = Recorded()

    def probe_engine(_engine: str) -> bool:
        probes["n"] += 1
        return True

    def deliver(chosen: BoardIssue) -> str:
        calls["n"] += 1
        if calls["n"] <= ENGINE_UNHEALTHY_AFTER:
            reason = "engine_closed"
            raise _ReasonedDeliveryError(reason, engine="opencode")
        return f"PR-{chosen.external_id}"

    loop = BoardLoop(
        fetch=lambda: [issue(f"{n}", labels=("type:delivery",)) for n in range(1, 9)],
        deliver=deliver,
        on_event=events.on_event,
        probe_engine=probe_engine,
        clock=lambda: now["t"],
    )

    deliveries = loop.run(max_cycles=20, sleep=wait_for_lanes, interval_s=60)

    assert len([p for kind, p in events.events if kind == "loop.engine_unhealthy"]) == 1
    assert probes["n"] >= 1  # the loop asked whether the engine answered
    assert deliveries >= ENGINE_UNHEALTHY_AFTER + 1  # a delivery started again
    assert len([p for kind, p in events.events if kind == "loop.delivered"]) >= 1
    assert now["t"] < ENGINE_RECOVERY_S  # the probe, not the wait, resumed it


# ---------------------------------------------------------------------------
# t-GH-846 / DEL-R64: two issues failing the local checks with the same test
# pause the loop (checks_broken)
# ---------------------------------------------------------------------------


def _local_checks_fail(*, test: str) -> Callable[[BoardIssue], str]:
    """A deliver that always fails the local checks with the given test."""

    def deliver(_chosen: BoardIssue) -> str:
        msg = "local_checks_failed"
        raise _ReasonedDeliveryError(msg, failed_test=test)

    return deliver


def test_two_local_check_failures_with_the_same_test_pause_the_loop():
    """AC1: the last same-test failure on a different issue pauses the loop.

    ``CHECKS_BROKEN_AFTER`` different issues in a row (three since issue
    #4791) fail the local checks with the same failing test; the loop writes
    ``loop.paused`` with the reason ``checks_broken`` and the test's name, and
    starts no further delivery, and the failing test is named on the event.
    """
    now = {"t": 0.0}
    events = Recorded()
    calls = {"n": 0}

    def deliver(_chosen: BoardIssue) -> str:
        calls["n"] += 1
        msg = "local_checks_failed"
        raise _ReasonedDeliveryError(msg, failed_test="test_price_has_two_decimals")

    loop = BoardLoop(
        fetch=lambda: [issue(f"{n}", labels=("type:delivery",)) for n in range(1, 9)],
        deliver=deliver,
        on_event=events.on_event,
        clock=lambda: now["t"],
    )

    deliveries = loop.run(max_cycles=20, sleep=wait_for_lanes, interval_s=60)

    assert deliveries == CHECKS_BROKEN_AFTER  # two in a row, then nothing new
    assert calls["n"] == CHECKS_BROKEN_AFTER
    paused = [p for kind, p in events.events if kind == "loop.paused"]
    assert len(paused) == 1
    assert paused[0]["reason"] == "checks_broken"
    assert paused[0]["test"] == "test_price_has_two_decimals"
    assert paused[0]["resumes"] == 0.0 + CHECKS_BROKEN_RECOVERY_S
    # Only as many different issues as the streak needs were attempted.
    picked = [p["external_id"] for kind, p in events.events if kind == "loop.picked"]
    assert len(picked) == CHECKS_BROKEN_AFTER
    assert len(set(picked)) == CHECKS_BROKEN_AFTER
    assert not [k for k, _ in events.events if k == "loop.delivered"]


def test_two_different_failing_tests_do_not_pause_the_loop():
    """AC1 (negative): the same test must fail on both issues to pause.

    Two different issues fail the local checks, but on *different* tests; the
    loop is not paused, because nothing shows the same check is broken in a
    row — it keeps picking further issues instead.
    """
    events = Recorded()
    calls = {"n": 0}
    tests = iter(["test_price_has_two_decimals", "test_empty_cart_message"])

    def deliver(_chosen: BoardIssue) -> str:
        calls["n"] += 1
        msg = "local_checks_failed"
        raise _ReasonedDeliveryError(msg, failed_test=next(tests))

    loop = BoardLoop(
        fetch=lambda: [issue(f"{n}", labels=("type:delivery",)) for n in range(1, 9)],
        deliver=deliver,
        on_event=events.on_event,
        clock=lambda: 0.0,
    )

    deliveries = loop.run(max_cycles=8, sleep=wait_for_lanes, interval_s=60)

    assert calls["n"] == 8  # no pause: the tests differ, so neither ran twice
    assert deliveries == 8
    assert not [p for kind, p in events.events if kind == "loop.paused"]


def test_the_same_issue_twice_does_not_count_as_two_issues():
    """AC1 (negative): a single issue re-failing is not the two-issue case.

    The pause needs two *different* issues in a row (DEL-R64). The same issue
    failing its local checks with the same test twice must not pause the loop,
    because a retry of one issue is not two issues; a second genuinely
    different issue is what trips the pause. Proven against the accounting
    step directly, so the "different issue" guard is pinned regardless of how
    the run picks, retries, or restarts issues.
    """
    events = Recorded()
    loop = BoardLoop(
        fetch=lambda: [issue("1", labels=("type:delivery",))],
        deliver=_local_checks_fail(test="test_same"),
        on_event=events.on_event,
        clock=lambda: 0.0,
    )

    # The same issue fails twice with the same test: only one is counted, so
    # the streak never reaches the different-issues threshold.
    loop._account_checks_broken(issue("1"), "test_same")  # noqa: SLF001 - the guard, proved directly
    loop._account_checks_broken(issue("1"), "test_same")  # noqa: SLF001 - the guard, proved directly
    assert loop._checks_streak["test_same"] == 1  # noqa: SLF001 - the streak, proved directly
    assert loop._checks_paused_until is None  # noqa: SLF001 - the paused state, proved directly
    assert not [p for kind, p in events.events if kind == "loop.paused"]

    # Two more, genuinely different issues with the same test trip the pause (issue #4791).
    for number in ("2", "3"):
        loop._account_checks_broken(issue(number), "test_same")  # noqa: SLF001 - the guard, proved directly
    assert loop._checks_streak["test_same"] == CHECKS_BROKEN_AFTER  # noqa: SLF001 - the streak, proved directly
    assert loop._checks_paused_until == CHECKS_BROKEN_RECOVERY_S  # noqa: SLF001 - the paused state, proved directly
    paused = [p for kind, p in events.events if kind == "loop.paused"]
    assert len(paused) == 1
    assert paused[0]["reason"] == "checks_broken"
    assert paused[0]["test"] == "test_same"


def test_a_success_between_failures_resets_the_checks_streak():
    """AC2 (reset): a delivered issue breaks the run, so two more are needed.

    Issue 2 succeeds between two same-test failures, so the pair is not in a
    row: the pause waits for two fresh same-test failures after the success.
    """
    now = {"t": 0.0}
    events = Recorded()
    calls = {"n": 0}

    def deliver(chosen: BoardIssue) -> str:
        calls["n"] += 1
        if calls["n"] == 2:
            return f"PR-{chosen.external_id}"
        msg = "local_checks_failed"
        raise _ReasonedDeliveryError(msg, failed_test="test_same")

    loop = BoardLoop(
        fetch=lambda: [issue(f"{n}", labels=("type:delivery",)) for n in range(1, 9)],
        deliver=deliver,
        on_event=events.on_event,
        clock=lambda: now["t"],
    )

    deliveries = loop.run(max_cycles=20, sleep=wait_for_lanes, interval_s=60)

    # The issue 1 failure before the success is reset by it, so the pause needs
    # two fresh same-test failures after it (issues 3 and 4): 4 deliveries in
    # total, not the 3 a non-resetting streak would have stopped at.
    assert calls["n"] == CHECKS_BROKEN_AFTER + 2
    assert deliveries == CHECKS_BROKEN_AFTER + 2
    paused = [p for kind, p in events.events if kind == "loop.paused"]
    assert len(paused) == 1
    assert paused[0]["reason"] == "checks_broken"
    assert len([p for kind, p in events.events if kind == "loop.delivered"]) == 1


def test_the_loop_starts_again_after_the_checks_recovery_wait():
    """AC3: after the 30-minute wait the loop tries a delivery again.

    Two same-test failures pause the loop at ``now + CHECKS_BROKEN_RECOVERY_S``.
    While the clock is still before that mark nothing new starts; at the mark
    the loop clears the pause and delivers again on its own. A failure resumed
    this way is the first of a fresh streak, so a same-test repeat would not
    pause until the next one after it.
    """
    now = {"t": 0.0}
    calls = {"n": 0}
    events = Recorded()

    def deliver(chosen: BoardIssue) -> str:
        calls["n"] += 1
        if calls["n"] <= CHECKS_BROKEN_AFTER:
            msg = "local_checks_failed"
            raise _ReasonedDeliveryError(msg, failed_test="test_same")
        return f"PR-{chosen.external_id}"

    loop = BoardLoop(
        fetch=lambda: [issue(f"{n}", labels=("type:delivery",)) for n in range(1, 9)],
        deliver=deliver,
        on_event=events.on_event,
        clock=lambda: now["t"],
        max_concurrent=1,  # one lane, so one start per cycle (t-GH-1070)
    )

    stopped = loop.run(max_cycles=10, sleep=wait_for_lanes, interval_s=60)
    assert stopped == CHECKS_BROKEN_AFTER  # two same-test failures paused it
    assert len([p for kind, p in events.events if kind == "loop.paused"]) == 1

    now["t"] = CHECKS_BROKEN_RECOVERY_S - 1.0  # still before the wait ends
    waiting = loop.run(max_cycles=6, sleep=wait_for_lanes, interval_s=60)
    assert waiting == 0  # nothing new starts before the wait

    now["t"] = CHECKS_BROKEN_RECOVERY_S  # the wait has passed
    resumed = loop.run(max_cycles=1, sleep=wait_for_lanes, interval_s=60)
    assert resumed == 1  # a delivery starts again on its own
    assert calls["n"] == CHECKS_BROKEN_AFTER + 1


def test_two_checks_failures_do_not_count_against_their_issues():
    """AC2 (DEL-R14): the two paused failures are not parked with an attempt count.

    ``local_checks_failed`` is not a retry'd or at-once-parked reason, so the
    two issues are left in ``_started`` with no ``loop.parked`` event and no
    attempt figure named against them — the pause holds the queue instead of
    spending each issue's attempts, exactly as DEL-R46 asks for an engine.
    """
    events = Recorded()
    loop = BoardLoop(
        fetch=lambda: [issue(f"{n}", labels=("type:delivery",)) for n in range(1, 5)],
        deliver=_local_checks_fail(test="test_same"),
        on_event=events.on_event,
        clock=lambda: 0.0,
    )

    deliveries = loop.run(max_cycles=10, sleep=wait_for_lanes, interval_s=60)

    assert deliveries == CHECKS_BROKEN_AFTER
    # Two failed events, never a park: the failures do not count as attempts
    # against their issues, so no issue is parked and no third starts.
    assert len([p for kind, p in events.events if kind == "loop.failed"]) == CHECKS_BROKEN_AFTER
    assert not [p for kind, p in events.events if kind == "loop.parked"]
    released = [p["external_id"] for kind, p in events.events if kind == "loop.picked"]
    assert len(released) == CHECKS_BROKEN_AFTER
