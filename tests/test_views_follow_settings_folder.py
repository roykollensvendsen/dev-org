"""The health, overview and tmux views follow the settings folder (issue #4084).

Each test points the settings folder and the service's copy at different
places, so what the view reads must come from the folder in settings.
"""

from __future__ import annotations

import argparse
import ast
import json
import pathlib
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import TYPE_CHECKING, cast

from dev_org import service, settings
from dev_org.commands import health, tmux
from dev_org.commands.status import gather, health_gather
from dev_org.core import status_door

if TYPE_CHECKING:
    import pytest


def _hold_still(monkeypatch: pytest.MonkeyPatch) -> datetime:
    """Every health seam held still but the trace and the blocked notice."""
    now = datetime.now(UTC)
    monkeypatch.setattr(health, "_now", lambda: now)
    monkeypatch.setattr(health, "_board", lambda _repo: [])
    monkeypatch.setattr(health, "_live_issues", lambda: {"13"})
    monkeypatch.setattr(health, "_loop_running", lambda: True)
    monkeypatch.setattr(health, "_merge_pass_heartbeat", lambda **_: None)
    return now


def test_health_reads_the_trace_and_notice_in_the_settings_folder(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: pathlib.Path
) -> None:
    now = _hold_still(monkeypatch)
    read, other = tmp_path / "read", tmp_path / "other"
    read.mkdir()
    other.mkdir()
    monkeypatch.setattr(settings, "CONFIG_DIR", read)
    monkeypatch.setattr(service, "CONFIG_DIR", other)
    record = {
        "task_id": "t-GH-13",
        "attempt_id": "a-13",
        "event_type": "task.progress",
        "occurred_at": (now - timedelta(minutes=10)).isoformat(),
    }
    (read / "follow.jsonl").write_text(json.dumps(record) + "\n", encoding="utf-8")
    (read / "BLOCKED.md").write_text("blocked\n", encoding="utf-8")
    assert health.health(argparse.Namespace()) == 0
    out = capsys.readouterr().out
    assert "#13 t-GH-13" in out
    assert "BLOCKED:" in out


def test_the_overview_flow_row_reads_the_settings_folder_trace(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
) -> None:
    read, other = tmp_path / "read", tmp_path / "other"
    monkeypatch.setattr(settings, "CONFIG_DIR", read)
    monkeypatch.setattr(service, "CONFIG_DIR", other)
    seen: list[object] = []

    def _flow_lines(trace: object, _now: object) -> list[str]:
        seen.append(trace)
        return []

    monkeypatch.setattr(status_door, "flow_lines", _flow_lines)
    overview = cast("gather.Overview", SimpleNamespace(now=datetime.now(UTC)))
    gather.Overview.flow_lines(overview)
    assert seen == [read / "follow.jsonl"]


def test_tmux_lists_the_deliveries_in_the_settings_folder_trace(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: pathlib.Path
) -> None:
    read, other = tmp_path / "read", tmp_path / "other"
    read.mkdir()
    other.mkdir()
    monkeypatch.setattr(settings, "CONFIG_DIR", read)
    monkeypatch.setattr(service, "CONFIG_DIR", other)
    record = {
        "task_id": "t-GH-13",
        "attempt_id": "a-13",
        "event_type": "task.progress",
        "occurred_at": datetime.now(UTC).isoformat(),
    }
    (read / "follow.jsonl").write_text(json.dumps(record) + "\n", encoding="utf-8")
    assert tmux.tmux(argparse.Namespace(apply=False)) == 0
    assert "devorg-t-GH-13" in capsys.readouterr().out


def test_the_health_heartbeat_is_built_from_the_settings_folder() -> None:
    """The night watch's heartbeat path is bound at import, so pin how it is built.

    The suite moves the settings folder only after the module is imported, so the
    bound path cannot be compared at run time; its assignment in the source can.
    """
    tree = ast.parse(pathlib.Path(health_gather.__file__).read_text(encoding="utf-8"))
    (value,) = [
        node.value
        for node in tree.body
        if isinstance(node, ast.Assign) and ast.unparse(node.targets[0]) == "MERGE_PASS_HEARTBEAT"
    ]
    assert ast.unparse(value) == "settings.CONFIG_DIR / 'night-watch-heartbeat'"
