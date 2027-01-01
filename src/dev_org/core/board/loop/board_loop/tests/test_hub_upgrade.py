"""A hub brings its own dev-org code up to date (issue #1432)."""

from __future__ import annotations

import argparse
import subprocess
import threading
from typing import TYPE_CHECKING

import pytest

from dev_org import cli
from dev_org.core.board.loop.board_loop import BoardLoop
from dev_org.core.run.machines.hub_upgrade import (
    RESTART_OWNER_ENV,
    UPGRADED_EVENT,
    CodeWatch,
    IdleUpgrade,
    Upgraded,
    UpgradeError,
    parse_period,
    stop_for_upgrade,
)
from dev_org.entries.commands import upgrade
from dev_org.model.board.board import BoardIssue

if TYPE_CHECKING:
    import pathlib


def _git(cwd: pathlib.Path, *words: str) -> str:
    done = subprocess.run(["git", "-C", str(cwd), *words], capture_output=True, text=True, check=True)
    return done.stdout.strip()


def _commit(repo: pathlib.Path, name: str) -> str:
    (repo / name).write_text(name)
    _git(repo, "add", name)
    _git(repo, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", name)
    return _git(repo, "rev-parse", "HEAD")


@pytest.fixture(autouse=True)
def _no_restart_owner(monkeypatch: pytest.MonkeyPatch) -> None:
    """These tests run as a loop that owns its own restarts.

    A check run under the night watch inherits its restart owner, and the
    loop then leaves its own upgrade off (issue #1662); clear it here.
    """
    monkeypatch.delenv(RESTART_OWNER_ENV, raising=False)


@pytest.fixture
def hub(tmp_path: pathlib.Path) -> tuple[pathlib.Path, pathlib.Path]:
    """A bare origin, the hub's checkout of it, and a second clone that pushes."""
    origin = tmp_path / "origin.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(origin)], check=True)
    writer = tmp_path / "writer"
    subprocess.run(["git", "clone", "-q", str(origin), str(writer)], check=True, capture_output=True)
    _git(writer, "checkout", "-q", "-b", "main")
    _commit(writer, "first")
    _git(writer, "push", "-q", "origin", "main")
    checkout = tmp_path / "hub"
    subprocess.run(["git", "clone", "-q", str(origin), str(checkout)], check=True)
    return checkout, writer


def test_upgrade_moves_the_checkout_to_the_newest_main_syncs_and_prints_both_commits(
    hub: tuple[pathlib.Path, pathlib.Path],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """AC1: the hub's checkout moves to main, the sync runs, and both commits are printed."""
    checkout, writer = hub
    old = _git(checkout, "rev-parse", "HEAD")
    new = _commit(writer, "second")
    _git(writer, "push", "-q", "origin", "main")
    synced = checkout / "synced"
    monkeypatch.setattr(upgrade, "SYNC_COMMAND", ("touch", str(synced)))

    code = cli.main(["upgrade", "--checkout", str(checkout)])

    assert code == 0
    assert _git(checkout, "rev-parse", "HEAD") == new
    assert synced.exists()
    assert capsys.readouterr().out == f"dev-org upgrade: {old[:12]} -> {new[:12]}\n"


def test_upgrade_on_the_newest_main_says_so_and_skips_the_sync(
    hub: tuple[pathlib.Path, pathlib.Path],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    checkout, _writer = hub
    monkeypatch.setattr(upgrade, "SYNC_COMMAND", ("false",))
    assert cli.main(["upgrade", "--checkout", str(checkout)]) == 0
    assert "already on the newest main" in capsys.readouterr().out


def test_upgrade_refuses_a_checkout_with_its_own_commits(
    hub: tuple[pathlib.Path, pathlib.Path], capsys: pytest.CaptureFixture[str]
) -> None:
    checkout, writer = hub
    _commit(writer, "second")
    _git(writer, "push", "-q", "origin", "main")
    own = _commit(checkout, "local")
    assert cli.main(["upgrade", "--checkout", str(checkout)]) == 1
    assert _git(checkout, "rev-parse", "HEAD") == own
    assert "the checkout stays as it was" in capsys.readouterr().out


def test_upgrade_of_a_folder_that_is_not_a_checkout_changes_nothing(
    tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert cli.main(["upgrade", "--checkout", str(tmp_path / "none")]) == 1
    assert "is not a git checkout; nothing changed" in capsys.readouterr().out


def _slice(number: str) -> BoardIssue:
    body = (
        "## Why\n\nNeeded.\n\n## Acceptance criteria\n\n- [ ] One.\n\n"
        "## Expected files\n\n- src/x.py\n\n## Depends on\n\n- nothing\n"
    )
    return BoardIssue(
        external_id=number,
        title=f"Issue {number}",
        labels=frozenset({"ready", "type:delivery", "prio:2"}),
        body=body,
    )


def test_a_running_loop_stops_for_new_code_only_after_the_delivery_finishes() -> None:
    """AC2: new code lands mid-delivery; the loop finishes it, then stops at the boundary."""
    head = ["aaa"]
    watch = CodeWatch(lambda: head[0])
    finished: list[str] = []
    in_delivery = threading.Event()

    def deliver(issue: BoardIssue) -> str:
        in_delivery.set()
        head[0] = "bbb"  # someone ran `dev-org upgrade` while this delivery runs
        finished.append(issue.external_id)
        return ""

    events: list[tuple[str, dict[str, object]]] = []
    loop = BoardLoop(
        fetch=lambda: [_slice("1"), _slice("2")],
        deliver=deliver,
        on_event=lambda kind, payload: events.append((kind, payload)),
        stop_requested=stop_for_upgrade(lambda: None, watch),
        max_concurrent=1,
    )
    loop.run(max_cycles=5, sleep=lambda _s: None, interval_s=0)

    assert in_delivery.is_set()
    assert finished == ["1"]  # the delivery in flight finished; no second one started
    stopping = [payload for kind, payload in events if kind == "loop.stopping"]
    assert stopping
    assert stopping[0]["requested_by"] == "hub upgrade aaa -> bbb"
    assert watch.moved_to == "bbb"


def test_the_loop_starts_again_on_the_new_code_after_it_stopped() -> None:
    """AC2: once the loop returned, the same command starts again, so the new code is loaded."""
    started: list[list[str]] = []
    head = ["aaa"]
    hub = upgrade.HubWatch(CodeWatch(lambda: head[0]), execv=lambda _exe, argv: started.append(argv))
    hub.restart_on_new_code()
    assert started == []
    head[0] = "bbb"
    hub.wrap(lambda: None)()
    hub.restart_on_new_code()
    assert len(started) == 1


def test_the_scheduled_upgrade_waits_for_an_idle_hub_and_traces_both_commits() -> None:
    """AC3: due, but busy, nothing runs; once idle, it upgrades and writes hub.upgraded."""
    now = [0.0]
    busy = [1]
    runs: list[int] = []
    events: list[tuple[str, dict[str, object]]] = []

    def run() -> Upgraded:
        runs.append(1)
        return Upgraded(old="aaa", new="bbb")

    scheduled = IdleUpgrade(
        run,
        busy=lambda: busy[0],
        every_s=3600,
        on_event=lambda k, p: events.append((k, p)),
        clock=lambda: now[0],
    )
    scheduled()
    assert runs == []  # not due yet
    now[0] = 3600.0
    scheduled()
    assert runs == []  # due, but a delivery runs
    busy[0] = 0
    scheduled()
    assert runs == [1]
    assert events == [(UPGRADED_EVENT, {"old": "aaa", "new": "bbb"})]
    scheduled()
    assert runs == [1]  # the next try waits another period


def test_a_failed_scheduled_upgrade_is_traced_and_the_loop_runs_on() -> None:
    events: list[tuple[str, dict[str, object]]] = []

    def run() -> Upgraded:
        msg = "git fetch failed"
        raise UpgradeError(msg)

    now = [0.0]
    scheduled = IdleUpgrade(
        run, busy=lambda: 0, every_s=1, on_event=lambda k, p: events.append((k, p)), clock=lambda: now[0]
    )
    now[0] = 1.0
    scheduled()
    assert events == [("hub.upgrade_failed", {"why": "git fetch failed"})]


def test_work_loop_upgrade_every_upgrades_the_real_checkout_and_the_loop_stops_for_it(
    hub: tuple[pathlib.Path, pathlib.Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    """AC3: ``--upgrade-every`` upgrades while idle, traces it, and the loop stops for the new code."""
    checkout, writer = hub
    old = _git(checkout, "rev-parse", "HEAD")
    new = _commit(writer, "second")
    _git(writer, "push", "-q", "origin", "main")
    monkeypatch.setattr(upgrade, "SYNC_COMMAND", ("true",))
    events: list[tuple[str, dict[str, object]]] = []
    args = argparse.Namespace(loop=True, upgrade_every="1s")
    now = [0.0]
    hub_watch = upgrade.HubWatch.for_loop(
        args, lambda: 0, lambda k, p: events.append((k, p)), root=checkout, clock=lambda: now[0]
    )
    assert hub_watch.scheduled is not None
    now[0] = 1.0  # the period has passed

    loop = BoardLoop(
        fetch=list,
        deliver=lambda _issue: "",
        on_event=lambda _k, _p: None,
        stop_requested=hub_watch.wrap(lambda: None),
    )
    loop.run(max_cycles=3, sleep=lambda _s: None, interval_s=0)

    assert events == [(UPGRADED_EVENT, {"old": old, "new": new})]
    assert _git(checkout, "rev-parse", "HEAD") == new
    assert hub_watch.watch is not None
    assert hub_watch.watch.moved_to == new


def test_the_upgrade_option_takes_hours_minutes_and_seconds() -> None:
    assert parse_period("1h") == 3600
    assert parse_period("30m") == 1800
    assert parse_period("90") == 90
    with pytest.raises(ValueError, match="not a period"):
        parse_period("soon")
