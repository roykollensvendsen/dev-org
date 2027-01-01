"""The loop's start guard judges the checkout as it was when the process started (issue #6178).

On 30.12 the night watch started a loop on the newest main. The loop spent
twelve minutes on setup before its start guard asked whether the checkout was
behind ``origin/main``. Meanwhile a fetch in another checkout sharing the rig's
git folder moved ``origin/main``, while the watch held the rig still for the
starting loop, so the guard refused a loop that had been current.
"""

from __future__ import annotations

import argparse

from tests.test_board_loop import issue

from dev_org import cli
from dev_org.entries.commands.work import workspace_round
from dev_org.model.board.checkout_status import CheckoutStatus
from dev_org.service.board import stuck_pr_wiring
from dev_org.service.hosts import board_wiring
from dev_org.service.loop import checkout_staleness
from dev_org.service.loop.loop_wiring import merge_pass


def test_main_moving_during_setup_does_not_refuse_a_current_loop(monkeypatch) -> None:
    main = {"moved": False}

    def staleness() -> CheckoutStatus:
        needed = "bbbbbbb" if main["moved"] else "aaaaaaa"
        return CheckoutStatus(head="aaaaaaa", needed=needed, behind=main["moved"])

    def labels_while_main_moves(_repo: str) -> None:
        main["moved"] = True  # a fetch elsewhere moves origin/main during setup

    monkeypatch.setattr(checkout_staleness, "checkout_staleness", staleness)
    monkeypatch.setattr(board_wiring, "ensure_loop_labels", labels_while_main_moves)
    monkeypatch.setattr(
        board_wiring, "fetch_open_issues", lambda *_a, **_k: [issue("1", labels=("type:delivery",))]
    )
    monkeypatch.setattr(board_wiring, "delivered_reader", lambda _repo: lambda _numbers: frozenset())
    monkeypatch.setattr(stuck_pr_wiring, "open_prs", lambda _repo: [])  # each look reads them (issue #6297)
    monkeypatch.setattr(workspace_round, "open_issues", lambda _repo: {"1"})
    monkeypatch.setattr(merge_pass, "loop_merge_pass", lambda _repo, **_: lambda: "")
    monkeypatch.setattr(merge_pass, "loop_blockage_check", lambda _repo: lambda: False)
    monkeypatch.setattr(merge_pass, "loop_propose_splits", lambda _repo, _fetch: lambda: "")
    delivered: list[str] = []
    monkeypatch.setattr(cli, "_run_delivery", lambda *_a, **_k: delivered.append("1") or 0)
    args = argparse.Namespace(repo="owner/repo", loop=True, interval=0.0, max_cycles=1, dry_run=False)

    assert cli.work(args) == 0
    assert delivered == ["1"]


def test_the_reading_at_start_still_refuses_a_checkout_already_behind(monkeypatch) -> None:
    behind = CheckoutStatus(head="aaaaaaa", needed="bbbbbbb", behind=True)
    monkeypatch.setattr(checkout_staleness, "checkout_staleness", lambda: behind)

    reading = checkout_staleness.reading_at_start()
    monkeypatch.setattr(checkout_staleness, "checkout_staleness", lambda: None)

    assert reading() == behind
