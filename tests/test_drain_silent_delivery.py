"""A silent delivery is ended, so a draining loop exits (issue #5159).

On 27.12 a draining loop kept its memory and its claim on issue #4967 for an
hour: the delivery's thread never returned, yet it wrote no event and had no
live child. These tests drive a drain whose last delivery went silent.
"""

from __future__ import annotations

import os
import subprocess
import threading
import time
from typing import TYPE_CHECKING

import pytest
from tests.test_loop_restart_adopts import Recorded, issue

from dev_org.core.board_loop import BoardLoop, silent_lanes
from dev_org.core.board_loop.silent_lanes import STALLED_EVENT, SilenceWatch, is_silent
from dev_org.runtime import check_box

if TYPE_CHECKING:
    import pathlib


def _watch(quiet: float | None, ended: list[tuple[str, str]], claims: set[str]) -> SilenceWatch:
    def end_stalled(chosen: object, step: str) -> None:
        number = chosen.external_id  # type: ignore[attr-defined]
        claims.discard(number)
        ended.append((number, step))

    return SilenceWatch(
        quiet_for=lambda _issue: quiet,
        last_step=lambda _issue: "checks",
        end_stalled=end_stalled,
    )


def test_a_delivery_is_silent_only_when_quiet_past_the_limit_without_a_live_child() -> None:
    """AC1: fifteen quiet minutes with no child is silence; a live child or less time is not."""
    limit = silent_lanes.SILENCE_LIMIT_S
    assert limit == 15 * 60
    chosen = issue("4967")
    assert is_silent(_watch(limit, [], set()), chosen)
    assert not is_silent(_watch(limit - 1, [], set()), chosen)
    assert not is_silent(_watch(None, [], set()), chosen)  # a live engine, container or command


def test_a_draining_loop_whose_last_delivery_went_silent_exits_and_frees_the_claim(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """AC1/AC2: the stalled delivery is ended with its last step, its claim freed, and the loop exits."""
    monkeypatch.setattr(silent_lanes, "SILENCE_POLL_S", 0.01)
    record = Recorded()
    ended: list[tuple[str, str]] = []
    claims = {"4967"}
    stop: list[str | None] = [None]

    def deliver(_chosen: object) -> object:
        stop[0] = "dev-org interrupt"
        threading.Event().wait()  # the delivery's thread never returns
        return None

    loop = BoardLoop(
        fetch=lambda: [issue("4967")],
        deliver=deliver,
        on_event=record.on_event,
        stop_requested=lambda: stop[0],
        on_draining=lambda _issues, _lanes: None,
    )
    loop.silence_watch = _watch(float(silent_lanes.SILENCE_LIMIT_S), ended, claims)
    runner = threading.Thread(
        target=lambda: loop.run(max_cycles=None, interval_s=0.01, sleep=lambda _s: time.sleep(0.01)),
        daemon=True,
    )
    runner.start()
    runner.join(timeout=10)
    assert not runner.is_alive()
    assert ended == [("4967", "checks")]
    assert claims == set()
    assert [p["last_step"] for kind, p in record.events if kind == STALLED_EVENT] == ["checks"]


def test_a_check_out_of_time_ends_even_when_removing_its_box_hangs(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """AC3: issue #4967's checks ran out of time, then the box removal waited without a bound.

    The fake Podman both runs the check and removes the box by sleeping for
    good. Before the fix the removal had no time limit, so the delivery hung
    silently after its timed-out checks; now the timeout reaches the caller.
    """
    monkeypatch.setattr(check_box, "REMOVE_BOUND_S", 0.5)
    folder = tmp_path / "podman-bin"
    folder.mkdir()
    podman = folder / "podman"
    podman.write_text("#!/bin/sh\nexec sleep 600\n")
    podman.chmod(0o755)
    box = check_box.CheckBox(git_dir=tmp_path / "no-git", forbidden=(), command=str(podman))
    started = time.monotonic()
    with pytest.raises(subprocess.TimeoutExpired):
        box("true", cwd=tmp_path, env={"PATH": os.environ["PATH"]}, timeout=0.5)
    assert time.monotonic() - started < 10
