"""A loop a test starts delivers even when the real machine is busy (issue #4114).

The lane hold reads the real free memory and load. While ``dev-org check``
ran the suite in parallel the load was high, so ``work --loop`` tests held
their lane and delivered nothing. The suite's ``the_machine_looks_roomy``
fixture keeps the real machine out of them.
"""

from __future__ import annotations

import argparse

from tests.test_board_loop import issue

from dev_org import cli
from dev_org.adapters.machines.runtime import machine_load
from dev_org.entries.commands.work import workspace_round
from dev_org.service.board import stuck_pr_wiring
from dev_org.service.hosts import board_wiring
from dev_org.service.loop import checkout_staleness
from dev_org.service.loop.loop_wiring import merge_pass


def _make_the_machine_busy(monkeypatch) -> None:
    monkeypatch.setattr(machine_load.os, "getloadavg", lambda: (999.0, 999.0, 999.0))
    monkeypatch.setattr(machine_load, "_free_memory", lambda: 1)


def test_a_test_loop_delivers_on_a_busy_machine(monkeypatch) -> None:
    """``work --loop`` in a test starts its delivery even at a load of 999 and no free memory."""
    _make_the_machine_busy(monkeypatch)
    monkeypatch.setattr(
        board_wiring, "fetch_open_issues", lambda *_a, **_k: [issue("1", labels=("type:delivery",))]
    )
    # The command's label probe and delivered-reader reach the real board, so
    # a test replaces them with stand-ins (issue #4809).
    monkeypatch.setattr(board_wiring, "ensure_loop_labels", lambda _repo: None)
    monkeypatch.setattr(board_wiring, "delivered_reader", lambda _repo: lambda _numbers: frozenset())
    monkeypatch.setattr(stuck_pr_wiring, "open_prs", lambda _repo: [])  # each look reads them (issue #6297)
    # The merge timer's workspace sweep asks GitHub which issues are still
    # open; the test's own board names them (issue #4809).
    monkeypatch.setattr(workspace_round, "open_issues", lambda _repo: {"1"})
    monkeypatch.setattr(checkout_staleness, "checkout_staleness", lambda: None)
    monkeypatch.setattr(merge_pass, "loop_merge_pass", lambda _repo, **_: lambda: "")
    monkeypatch.setattr(merge_pass, "loop_blockage_check", lambda _repo: lambda: False)
    monkeypatch.setattr(merge_pass, "loop_propose_splits", lambda _repo, _fetch: lambda: "")
    delivered: list[str] = []
    monkeypatch.setattr(cli, "_run_delivery", lambda *_a, **_k: delivered.append("1") or 0)

    args = argparse.Namespace(repo="owner/repo", loop=True, interval=0.0, max_cycles=1, dry_run=False)

    assert cli.work(args) == 0
    assert delivered == ["1"]


def test_the_real_reader_still_sees_the_busy_machine(monkeypatch) -> None:
    """The fixture replaces only the loop's hook, not the reader the hold's own tests use."""
    _make_the_machine_busy(monkeypatch)

    reading = machine_load.read_load()

    assert reading.load_1m == 999.0
    assert reading.free_memory == 1
