"""Tests for how old the stored tasks count as when the board was quiet (issue #5251).

A look that compared the stored copy with GitHub and found no difference
proves the copy was right then, even though no stored change was written.
"""

from __future__ import annotations

import functools
import json
import subprocess
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

import pytest

from dev_org.adapters.gateway.board_read import reads
from dev_org.core.board.store import task_diff_days
from dev_org.core.board.store.backlog_fallback import FALLBACK
from dev_org.core.board.store.task_diff import DIFF_FAILED, DIFFED
from dev_org.foundation.state.models import BacklogTask
from dev_org.foundation.state.store import InMemoryStore
from dev_org.model.contracts.delivery_error import DeliveryError
from dev_org.service.board import stored_board_wiring
from dev_org.service.hosts import board_wiring, hub_store

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path


@pytest.fixture
def folders(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Throwaway state and config folders; returns the config folder."""
    monkeypatch.setenv("DEVORG_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("DEVORG_CONFIG_DIR", str(tmp_path / "config"))
    (tmp_path / "config").mkdir()
    return tmp_path / "config"


def _failing_runner(command: list[str], **_: object) -> subprocess.CompletedProcess[str]:
    """A gh runner whose board read fails, as it does when GitHub is down."""
    return subprocess.CompletedProcess(command, 1, "", "cannot read the board")


def _good_runner(command: list[str], **_: object) -> subprocess.CompletedProcess[str]:
    """A gh runner whose board answers one open issue and no pull requests."""
    answers = {"issue": '[{"number": 4, "title": "Four", "labels": [], "body": ""}]', "pr": "[]"}
    return subprocess.CompletedProcess(command, 0, answers[command[1]], "")


def _github(monkeypatch: pytest.MonkeyPatch, runner: Callable[..., subprocess.CompletedProcess[str]]) -> None:
    """Let the loop's board read run the real gateway read against this gh runner."""
    monkeypatch.setattr(
        board_wiring, "fetch_open_issues", functools.partial(reads.fetch_open_issues, run=runner)
    )


def _store_changed_ago(monkeypatch: pytest.MonkeyPatch, ago: timedelta) -> None:
    """A store whose one open task, issue 5, last changed ``ago``."""
    store = InMemoryStore()
    five = BacklogTask(id="t-GH-5", title="Five", author="roy", tracker_numbers={"github": 5})
    store.save_backlog_task(five, by="roy", at=datetime.now(UTC) - ago)
    monkeypatch.setattr(hub_store, "open_hub_store", lambda **_: store)


def _comparison(config_dir: Path, kind: str, ago: timedelta, differ: int = 0) -> None:
    """Write one comparison record to the follow trace, as the look writes it."""
    payload: dict[str, object] = {"compared": 1, "differ": differ} if kind == DIFFED else {"error": "down"}
    record = {
        "event_type": kind,
        "occurred_at": (datetime.now(UTC) - ago).isoformat(),
        "payload": payload,
    }
    with (config_dir / "follow.jsonl").open("a", encoding="utf-8") as trace:
        trace.write(json.dumps(record) + "\n")


def _fallback(config_dir: Path) -> dict[str, object]:
    """The payload of the one ``backlog.fallback`` record in the follow trace."""
    lines = (config_dir / "follow.jsonl").read_text(encoding="utf-8").splitlines()
    (payload,) = [json.loads(line)["payload"] for line in lines if FALLBACK in line]
    assert isinstance(payload, dict)
    return payload


def test_a_quiet_agreeing_look_keeps_the_stored_copy_young(
    folders: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _store_changed_ago(monkeypatch, timedelta(hours=10))
    _comparison(folders, DIFFED, timedelta(minutes=10))
    _comparison(folders, DIFF_FAILED, timedelta(minutes=1))
    _github(monkeypatch, _failing_runner)

    issues = stored_board_wiring.fetch_open_issues("o/r")

    assert [issue.external_id for issue in issues] == ["5"]
    record = _fallback(folders)
    assert record["used"] is True
    assert 9 * 60 < float(str(record["age_s"])) < 11 * 60


@pytest.mark.parametrize(("kind", "differ"), [(DIFF_FAILED, 0), (DIFFED, 2)], ids=["failed", "differing"])
def test_a_failed_or_differing_look_does_not_make_the_copy_younger(
    folders: Path, monkeypatch: pytest.MonkeyPatch, kind: str, differ: int
) -> None:
    _store_changed_ago(monkeypatch, timedelta(hours=10))
    _comparison(folders, DIFFED, timedelta(hours=11))
    _comparison(folders, kind, timedelta(minutes=10), differ)
    _github(monkeypatch, _failing_runner)

    with pytest.raises(DeliveryError):
        stored_board_wiring.fetch_open_issues("o/r")

    record = _fallback(folders)
    assert record["used"] is False
    assert "too old" in str(record["why"])


def test_a_differing_look_voids_an_older_agreeing_one() -> None:
    now = datetime.now(UTC)
    hour_ago = (now - timedelta(hours=1)).isoformat()
    agreeing = {"event_type": DIFFED, "occurred_at": hour_ago, "payload": {"differ": 0}}
    differing = {"event_type": DIFFED, "occurred_at": now.isoformat(), "payload": {"differ": 1}}

    assert task_diff_days.last_agreed([agreeing, differing]) is None
    assert task_diff_days.last_agreed([agreeing]) == now - timedelta(hours=1)


def test_github_answering_reads_neither_store_nor_comparisons(
    folders: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def must_not_read(*_: object, **__: object) -> None:
        pytest.fail("the fallback read its sources although GitHub answered")

    monkeypatch.setattr(hub_store, "open_hub_store", must_not_read)
    monkeypatch.setattr(stored_board_wiring, "last_agreed_from_trace", must_not_read)
    _github(monkeypatch, _good_runner)

    issues = stored_board_wiring.fetch_open_issues("o/r")

    assert [issue.external_id for issue in issues] == ["4"]
    assert not (folders / "follow.jsonl").exists()
