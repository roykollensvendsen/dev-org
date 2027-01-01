"""The loop restarts at most once per period on new code (issue #1662).

On 18 Dec the night watch and the loop's own code watch both restarted the
loop when dev-org's code moved, three times in 30 minutes. Under the watch the
watch alone decides; a hub without it keeps its own upgrade period.
"""

from __future__ import annotations

import argparse
import pathlib
import subprocess
import time
from typing import TYPE_CHECKING

from dev_org.core.board.loop.board_loop import BoardLoop
from dev_org.core.board.loop.board_loop.tests.test_night_watch_restart_period import _Rig
from dev_org.core.run.machines.hub_upgrade import (
    NIGHT_WATCH_OWNER,
    RESTART_OWNER_ENV,
    UPGRADED_EVENT,
    loop_owns_restarts,
)
from dev_org.entries.commands import upgrade

if TYPE_CHECKING:
    import pytest

_FAKE_UV = """#!/bin/sh
echo "$NOW $*" >>"$CALLS"
echo "owner=${DEVORG_RESTART_OWNER:-} $*" >>"$CALLS.owners"
"""


def _git(root: pathlib.Path, *args: str) -> str:
    done = subprocess.run(
        ["git", "-C", str(root), "-c", "user.name=t", "-c", "user.email=t@t", *args],
        check=True,
        capture_output=True,
        text=True,
    )
    return done.stdout.strip()


def _loop_starts(owners: pathlib.Path, deadline_s: float = 15.0) -> list[str]:
    """The loop starts the fake ``uv`` recorded, once at least one has landed.

    The watch starts the loop in the background and returns at once, so the
    fake ``uv`` writes its line some time after the round ends. On a loaded CI
    runner that was after the test read the file, and the test saw no start
    (PR #2073, 20 Dec). Wait for the line instead of reading once.
    """
    end = time.monotonic() + deadline_s
    while True:
        lines = owners.read_text().splitlines() if owners.exists() else []
        starts = [line for line in lines if "work --loop" in line]
        if starts or time.monotonic() > end:
            return starts
        time.sleep(0.05)


def _checkout(tmp_path: pathlib.Path) -> pathlib.Path:
    root = tmp_path / "hub"
    root.mkdir()
    _git(root, "init", "-q")
    _git(root, "commit", "-q", "--allow-empty", "-m", "first")
    return root


def _loop_stops(hub_watch: upgrade.HubWatch, checkout: pathlib.Path, moves: int) -> list[str]:
    """Move the code ``moves`` times under a running loop; the stop requests it made."""
    stops: list[str] = []
    ask = hub_watch.wrap(lambda: None)
    for n in range(moves):
        _git(checkout, "commit", "-q", "--allow-empty", "-m", f"move {n}")
        author = ask()
        if author is not None:
            stops.append(author)
    return stops


def test_only_a_named_owner_takes_the_restart_from_the_loop() -> None:
    assert loop_owns_restarts(None)
    assert loop_owns_restarts("  ")
    assert not loop_owns_restarts(NIGHT_WATCH_OWNER)


def test_two_code_moves_within_30_minutes_under_the_watch_restart_the_loop_once(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """AC1 and AC2: the watch asks once per period, and the loop it starts never asks itself."""
    rig = _Rig(tmp_path)
    (rig.bin / "uv").write_text(_FAKE_UV)

    rig.advance_and_settle(60)
    rig.advance_and_settle(600)

    assert rig.requests() == [60]
    starts = _loop_starts(pathlib.Path(f"{rig.calls}.owners"))
    assert starts
    assert all(line.startswith(f"owner={NIGHT_WATCH_OWNER} ") for line in starts)

    monkeypatch.setenv(RESTART_OWNER_ENV, NIGHT_WATCH_OWNER)
    checkout = _checkout(tmp_path)
    hub_watch = upgrade.HubWatch.for_loop(
        argparse.Namespace(loop=True, upgrade_every="1s"), lambda: 0, lambda _k, _p: None, root=checkout
    )

    assert hub_watch.watch is None
    assert hub_watch.scheduled is None
    assert _loop_stops(hub_watch, checkout, moves=2) == []


def test_a_hub_without_the_watch_still_upgrades_on_its_own_period(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """AC3: no owner set, so ``--upgrade-every`` upgrades when due and the loop stops for the new code."""
    monkeypatch.delenv(RESTART_OWNER_ENV, raising=False)
    origin = tmp_path / "origin"
    origin.mkdir()
    _git(origin, "init", "-q", "-b", "main")
    _git(origin, "commit", "-q", "--allow-empty", "-m", "first")
    checkout = tmp_path / "hub"
    subprocess.run(["git", "clone", "-q", str(origin), str(checkout)], check=True)
    old = _git(checkout, "rev-parse", "HEAD")
    # The upgrade brings a change to the program, which needs a restart (DEL-R58).
    (origin / "src").mkdir()
    (origin / "src" / "app.py").write_text("second\n")
    _git(origin, "add", "src/app.py")
    _git(origin, "commit", "-q", "-m", "second")
    new = _git(origin, "rev-parse", "HEAD")
    monkeypatch.setattr(upgrade, "SYNC_COMMAND", ("true",))
    events: list[tuple[str, dict[str, object]]] = []
    now = [0.0]
    hub_watch = upgrade.HubWatch.for_loop(
        argparse.Namespace(loop=True, upgrade_every="1h"),
        lambda: 0,
        lambda k, p: events.append((k, p)),
        root=checkout,
        clock=lambda: now[0],
    )
    stop = hub_watch.wrap(lambda: None)

    now[0] = 1800.0  # half the period: nothing yet
    assert stop() is None
    assert events == []

    now[0] = 3600.0  # the period has passed
    loop = BoardLoop(fetch=list, deliver=lambda _i: "", on_event=lambda _k, _p: None, stop_requested=stop)
    loop.run(max_cycles=3, sleep=lambda _s: None, interval_s=0)

    assert events == [(UPGRADED_EVENT, {"old": old, "new": new})]
    assert hub_watch.watch is not None
    assert hub_watch.watch.moved_to == new
