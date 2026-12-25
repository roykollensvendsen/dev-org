"""The status, health, tmux, stats and flow views read the settings folder (issue #4084).

The mandate for issue #4084 asked that the read-only views take the config
folder from ``settings``, having until then asked the whole loop service for
its copy of that folder, and that the views that used the service for nothing
else drop the import. These tests pin the three acceptance criteria together
on the branch, so a later change that re-binds any of the eight views to the
service's copy fails here.
"""

from __future__ import annotations

import argparse
import json
import pathlib
import re
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from dev_org import service, settings
from dev_org.agents.quality_python import PythonAdapter
from dev_org.commands import flow as flow_command
from dev_org.commands import health, stats
from dev_org.commands.status import status as status_command
from dev_org.core.quality import measure as quality

if TYPE_CHECKING:
    import pytest

SOURCE = pathlib.Path(__file__).resolve().parents[1] / "src" / "dev_org"
_SERVICE_IMPORT = re.compile(r"^from dev_org(?: import .*\bservice\b|\.service import)", re.MULTILINE)

#: The views the mandate names family by family (status, health, tmux, stats,
#: flow). Each must read the config folder from settings and never name the
#: service's copy of it.
CONFIG_VIEWS = (
    "commands/status/__init__.py",
    "commands/status/gather.py",
    "commands/status/health_gather.py",
    "commands/health.py",
    "commands/tmux.py",
    "commands/stats.py",
    "commands/flow_pace.py",
    "commands/flow_hourly.py",
)

#: The views that used the loop service only for its folder copy, so a success
#: lowers the service's fan-in by one for each.
FOLDER_ONLY_VIEWS = ("stats", "flow_pace", "flow_hourly")

#: The service's fan-in in the quality measure before issue #4084, measured
#: on the branch's base commit with the same ``quality.measure`` call.
FAN_IN_BEFORE = 17


def test_the_eight_views_read_the_settings_folder_not_the_services_copy() -> None:
    """Each status, health, tmux, stats and flow view follows the settings folder."""
    for name in CONFIG_VIEWS:
        source = (SOURCE / name).read_text(encoding="utf-8")
        assert "service.CONFIG_DIR" not in source, name
        assert "settings.CONFIG_DIR" in source, name


def test_the_flow_and_health_views_draw_the_settings_folder_trace(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: pathlib.Path
) -> None:
    """The screens print the same output on the folder the operator points at.

    Holds the observable criterion: when the settings folder holds a trace and
    the service's copy does not, the hourly flow view and the health screen
    still draw the settings folder's trace through the real command entry.
    """
    now = datetime.now(UTC)
    read, empty = tmp_path / "read", tmp_path / "empty"
    read.mkdir()
    empty.mkdir()
    monkeypatch.setattr(settings, "CONFIG_DIR", read)
    monkeypatch.setattr(service, "CONFIG_DIR", empty)

    merged = {
        "event_type": "pr.merged",
        "occurred_at": (now - timedelta(minutes=5)).isoformat(),
        "payload": {},
    }
    progress = {
        "task_id": "t-GH-13",
        "attempt_id": "a-13",
        "event_type": "task.progress",
        "occurred_at": (now - timedelta(minutes=10)).isoformat(),
    }
    lines = [json.dumps(merged), json.dumps(progress)]
    (read / "follow.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")

    args = argparse.Namespace(json=True, hourly=True, since="3h", bucket="30m", mark=[], stages=False)
    assert flow_command.flow(args) == 0
    doc = json.loads(capsys.readouterr().out)
    assert sum(row["merged"] for row in doc["hourly"]["buckets"]) == 1

    monkeypatch.setattr(health, "_now", lambda: now)
    monkeypatch.setattr(health, "_board", lambda _repo: [])
    monkeypatch.setattr(health, "_live_issues", lambda: {"13"})
    monkeypatch.setattr(health, "_loop_running", lambda: True)
    monkeypatch.setattr(health, "_merge_pass_heartbeat", lambda **_: None)
    assert health.health(argparse.Namespace()) == 0
    assert "#13 t-GH-13" in capsys.readouterr().out


def test_status_reads_the_trace_from_the_settings_folder(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
) -> None:
    """The overview's trace read points at the settings folder, not the service's copy."""
    read, empty = tmp_path / "read", tmp_path / "empty"
    read.mkdir()
    empty.mkdir()
    monkeypatch.setattr(settings, "CONFIG_DIR", read)
    monkeypatch.setattr(service, "CONFIG_DIR", empty)
    (read / "follow.jsonl").write_text("", encoding="utf-8")

    seen: list[object] = []

    def _read(path: object) -> list[object]:
        seen.append(path)
        return []

    monkeypatch.setattr(service, "read_trace_records", _read)
    args = argparse.Namespace(repo=None, json=False)
    status_command(args)
    assert seen == [read / "follow.jsonl"], (read, empty)


def test_stats_counts_the_merges_in_the_settings_folder_trace(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
) -> None:
    """The stats view counts a merge from the settings folder, not the service's copy."""
    now = datetime.now(UTC)
    read, empty = tmp_path / "read", tmp_path / "empty"
    read.mkdir()
    empty.mkdir()
    monkeypatch.setattr(settings, "CONFIG_DIR", read)
    monkeypatch.setattr(service, "CONFIG_DIR", empty)
    merged = {"event_type": "pr.merged", "occurred_at": (now - timedelta(minutes=5)).isoformat()}
    (read / "follow.jsonl").write_text(json.dumps(merged) + "\n", encoding="utf-8")
    monkeypatch.setattr(stats, "read_github", lambda _since, _now: ([], []))

    doc = stats.read_stats_document("24h", now=now)
    merges = doc["merges"]
    assert isinstance(merges, dict)
    assert len(merges["at"]) == 1


def test_the_views_that_only_needed_the_folder_drop_the_service() -> None:
    """A view that used the service only for its folder no longer imports it."""
    found = [
        name
        for name in FOLDER_ONLY_VIEWS
        if _SERVICE_IMPORT.search((SOURCE / "commands" / f"{name}.py").read_text(encoding="utf-8"))
    ]
    assert found == []
    # No higher than before, and one lower for each of the three that dropped it.
    doc = quality.measure(SOURCE, adapter=PythonAdapter())
    (service,) = [m for m in doc["modules"] if m["module"] == "service"]
    assert service["fan_in"] <= FAN_IN_BEFORE - len(FOLDER_ONLY_VIEWS)


def test_the_quality_command_reports_the_services_lower_fan_in() -> None:
    """``dev-org quality --json``, the command the criterion names, shows the drop."""
    command = [str(pathlib.Path(sys.executable).parent / "dev-org"), "quality", "--json"]
    done = subprocess.run(
        command, cwd=SOURCE.parents[1], capture_output=True, text=True, check=True, timeout=600
    )
    (service_row,) = [m for m in json.loads(done.stdout)["modules"] if m["module"] == "service"]
    assert service_row["fan_in"] <= FAN_IN_BEFORE - len(FOLDER_ONLY_VIEWS)


def test_the_installed_flow_command_reads_the_folder_the_operator_names(tmp_path: pathlib.Path) -> None:
    """The real ``dev-org flow`` counts the merge in the folder ``DEVORG_CONFIG_DIR`` names."""
    merged = {
        "event_type": "pr.merged",
        "occurred_at": (datetime.now(UTC) - timedelta(minutes=5)).isoformat(),
        "payload": {},
    }
    (tmp_path / "follow.jsonl").write_text(json.dumps(merged) + "\n", encoding="utf-8")
    command = [
        str(pathlib.Path(sys.executable).parent / "dev-org"),
        "flow",
        "--hourly",
        "--since",
        "3h",
        "--json",
    ]
    env = {
        "PATH": str(pathlib.Path(sys.executable).parent),
        "HOME": str(tmp_path),
        "DEVORG_CONFIG_DIR": str(tmp_path),
    }
    done = subprocess.run(command, capture_output=True, text=True, check=True, timeout=120, env=env)
    assert sum(row["merged"] for row in json.loads(done.stdout)["hourly"]["buckets"]) == 1


def test_the_installed_pace_view_reads_the_folder_the_operator_names(tmp_path: pathlib.Path) -> None:
    """The real ``dev-org flow --pace`` counts the merge in the folder ``DEVORG_CONFIG_DIR`` names.

    The pace view dropped its import of the service, so this runs the installed
    command in a fresh process to show the view still finds the operator's trace.
    """
    merged = {
        "event_type": "pr.merged",
        "occurred_at": (datetime.now(UTC) - timedelta(minutes=5)).isoformat(),
        "payload": {"pr": 41},
    }
    (tmp_path / "follow.jsonl").write_text(json.dumps(merged) + "\n", encoding="utf-8")
    dev_org = str(pathlib.Path(sys.executable).parent / "dev-org")
    command = [dev_org, "flow", "--pace", "--since", "3h", "--json"]
    env = {
        "PATH": str(pathlib.Path(sys.executable).parent),
        "HOME": str(tmp_path),
        "DEVORG_CONFIG_DIR": str(tmp_path),
    }
    done = subprocess.run(command, capture_output=True, text=True, check=True, timeout=120, env=env)
    assert sum(row["prs_merged"] for row in json.loads(done.stdout)["pace"]["hours"]) == 1


def test_service_keeps_the_settings_folder_as_an_alias() -> None:
    """The service's folder is still the settings folder, so reading either is the same.

    The whole refactor of issue #4084 lets the views read ``settings.CONFIG_DIR``
    instead of the service's copy; that is safe only while the service's copy is
    still an alias of the settings folder. Pinning the alias keeps the switch
    equivalent to what the views read before (Acceptance 2) and gives a future
    change that splits the two folders a failing test with the reason in its name.
    """
    assert service.CONFIG_DIR == settings.CONFIG_DIR
