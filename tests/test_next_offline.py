"""``dev-org next`` picks from the stored copy when GitHub is down, as the loop does (issue #5734).

GitHub's issue list is read through the real gateway with a ``gh`` that
fails; the stored tasks sit in an in-memory store. ``next`` must then name
the issue the loop's look would pick from that copy, or exit 3 when the
loop would trust no copy.
"""

from __future__ import annotations

import functools
import subprocess
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING

import pytest

from dev_org import cli
from dev_org.adapters.gateway.board_read import reads
from dev_org.core.board.store.backlog_fallback import MAX_STORED_AGE_S
from dev_org.entries.cli import cli_view, durable_store
from dev_org.entries.commands import next as next_module
from dev_org.foundation.state.models import BacklogTask
from dev_org.foundation.state.store import InMemoryStore
from dev_org.model.board import board as board_core
from dev_org.service.board import stored_board_wiring
from dev_org.service.hosts import board_wiring, hub_store
from dev_org.service.loop import loop_control

if TYPE_CHECKING:
    from collections.abc import Iterator


def _failing_runner(command: list[str], **_: object) -> subprocess.CompletedProcess[str]:
    """A gh runner whose board read fails, as it does when GitHub is down."""
    return subprocess.CompletedProcess(command, 1, "", "cannot read the board")


def _task(number: int, *labels: str, waits_on: int | None = None) -> BacklogTask:
    """A stored task for one issue, with a file of its own."""
    return BacklogTask(
        id=f"t-GH-{number}",
        title=f"Task {number}",
        author="roy",
        labels=list(labels),
        text=f"## Expected files\n\n- src/shop/part_{number}.py\n",
        dependencies=[f"t-GH-{waits_on}"] if waits_on else [],
        tracker_numbers={"github": number},
    )


def _stored(monkeypatch: pytest.MonkeyPatch, at: datetime) -> None:
    """A store whose copy was made at ``at``: #31 waits on #30, #32 and #33 are ready."""
    store = InMemoryStore()
    tasks = (
        _task(30),
        _task(31, "ready", "prio:1", waits_on=30),
        _task(32, "ready", "prio:3"),
        _task(33, "ready", "prio:2"),
    )
    for task in tasks:
        store.save_backlog_task(task, by="roy", at=at)
    monkeypatch.setattr(hub_store, "open_hub_store", lambda **_: store)


@pytest.fixture(autouse=True)
def offline(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """Throwaway folders, a failing GitHub, an empty log, and the clock in UTC; gives the config folder."""
    monkeypatch.setenv("DEVORG_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("DEVORG_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("TZ", "UTC")
    monkeypatch.setenv("LC_ALL", "C.UTF-8")
    monkeypatch.setenv("COLUMNS", "80")
    time.tzset()
    monkeypatch.setattr(
        board_wiring, "fetch_open_issues", functools.partial(reads.fetch_open_issues, run=_failing_runner)
    )
    monkeypatch.setattr(durable_store, "open_store", lambda **_: InMemoryStore())
    monkeypatch.setattr(loop_control, "STOP_MARKER", SimpleNamespace(exists=lambda: False))
    yield tmp_path / "config"
    monkeypatch.delenv("TZ")
    time.tzset()


def test_next_names_the_loops_pick_from_the_stored_copy_and_when_it_was_made(
    offline: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    made = datetime.now(UTC).replace(microsecond=0) - timedelta(minutes=5)
    _stored(monkeypatch, made)
    loops_pick = board_core.select(stored_board_wiring.fetch_open_issues("acme/shop"))
    assert loops_pick is not None
    (offline / "follow.jsonl").unlink()

    assert cli.main(["next", "--repo", "acme/shop"]) == 0

    lines = capsys.readouterr().out.splitlines()
    assert lines[0] == f"next is #{loops_pick.external_id}" == "next is #33"
    when = cli_view.moment_short(made, now=datetime.now(UTC))
    assert lines[1].startswith(f"acme/shop from the stored copy of the tasks made {when}, read ")
    assert not (offline / "follow.jsonl").exists(), "next changes nothing, not even the loop's trace"


def test_next_still_cannot_read_the_board_without_a_copy_the_loop_trusts(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _stored(monkeypatch, datetime.now(UTC) - timedelta(seconds=MAX_STORED_AGE_S + 60))

    assert cli.main(["next", "--repo", "acme/shop"]) == 3

    printed = capsys.readouterr()
    assert printed.out == ""
    assert printed.err.splitlines()[0] == "error: the board cannot be read"


def test_next_reads_the_board_through_the_loops_own_choice_of_copy(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    asked: list[str] = []

    def loops_read(repo: str, _emit: object) -> stored_board_wiring.BoardRead:
        asked.append(repo)
        return stored_board_wiring.BoardRead([])

    monkeypatch.setattr(stored_board_wiring, "read_open_issues", loops_read)

    assert cli.main(["next", "--repo", "acme/shop"]) == 0

    assert asked == ["acme/shop"]
    assert capsys.readouterr().out.splitlines()[0] == "nothing is ready"
    source = Path(next_module.__file__).read_text(encoding="utf-8")
    assert "hub_store" not in source
    assert "backlog_fallback" not in source
