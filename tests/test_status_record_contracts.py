"""The status commands take only the record contracts they use (issue #3910, epic #2917).

``Store`` is the contract for every kind of stored record. The status, health
and show commands each read a few kinds, so each names a small contract of its
own. These tests hold each of the three to that, as the quality measure sees it.
"""

from __future__ import annotations

import argparse
import json
import pathlib
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from tests.narrow_records import IssueRecordsOnly

from dev_org.adapters.agents.quality_python import PythonAdapter
from dev_org.core.observe.quality.quality import history
from dev_org.entries.commands import health
from dev_org.entries.commands.status import gather, health_gather, show_gather
from dev_org.foundation.state.store import Store
from dev_org.service import settings
from dev_org.service.loop import service

if TYPE_CHECKING:
    import pytest

SRC = pathlib.Path(__file__).resolve().parents[1] / "src" / "dev_org"


def test_the_quality_measure_lists_no_file_of_the_status_commands() -> None:
    adapter = PythonAdapter()
    folder = SRC / "entries" / "commands" / "status"
    facts = [adapter.read(SRC, path) for path in adapter.files(SRC) if folder in path.parents]
    assert len(facts) >= 3
    assert history.whole_store(facts) == []


def test_each_status_command_asks_for_a_contract_without_the_whole_store() -> None:
    contracts = (gather.StatusRecords, health_gather.HealthRecords, show_gather.ShownRecords)
    for contract in contracts:
        assert Store not in contract.__mro__, contract.__name__


def _hold_health_still(monkeypatch: pytest.MonkeyPatch, folder: pathlib.Path) -> None:
    """Every health seam but the trace held still, with one live run on the trace."""
    now = datetime.now(UTC)
    monkeypatch.setattr(health, "_now", lambda: now)
    monkeypatch.setattr(health, "_board", lambda _repo: [])
    monkeypatch.setattr(health, "_live_issues", lambda: {"13"})
    monkeypatch.setattr(health, "_loop_running", lambda: True)
    monkeypatch.setattr(health, "_blocked", lambda: None)
    monkeypatch.setattr(health, "_merge_pass_heartbeat", lambda **_: None)
    monkeypatch.setattr(service, "read_trace_records", lambda _path: [])
    # The work rows read the trace from the settings' folder (issue #4490).
    monkeypatch.setattr(settings, "CONFIG_DIR", folder)
    seen = now - timedelta(minutes=10, seconds=30)
    record = {
        "task_id": "t-GH-13",
        "attempt_id": "a-13",
        "event_type": "task.progress",
        "occurred_at": seen.isoformat(),
    }
    (folder / "follow.jsonl").write_text(json.dumps(record) + "\n", encoding="utf-8")


def test_the_health_screen_is_the_same_from_only_the_records_it_reads(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: pathlib.Path
) -> None:
    """``dev-org health`` prints the same screen when its trace loads into the issue records alone."""
    _hold_health_still(monkeypatch, tmp_path)
    assert health.health(argparse.Namespace()) == 0
    whole = capsys.readouterr().out
    monkeypatch.setattr(health_gather, "InMemoryStore", IssueRecordsOnly)
    assert health.health(argparse.Namespace()) == 0
    assert capsys.readouterr().out == whole
    assert "#13 t-GH-13" in whole
