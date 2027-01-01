"""The read-only views find the config folder in settings (issue #4084).

The status, health, tmux, stats and flow views once read the config folder as
the service's copy of it, which tied them to the most depended-on module.
These tests pin that they read it from settings, that a view drawn on a
folder reads that folder, and that the service's fan-in fell.
"""

from __future__ import annotations

import argparse
import json
import pathlib
import re
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from dev_org.adapters.agents.quality_python import PythonAdapter
from dev_org.core.observe.quality.quality import measure as quality
from dev_org.entries.commands import flow as flow_command
from dev_org.entries.commands.flow import flow_pace
from dev_org.entries.commands.status import gather as status_gather
from dev_org.service import settings

if TYPE_CHECKING:
    import pytest

SOURCE = pathlib.Path(__file__).resolve().parents[1] / "src" / "dev_org"

#: The views of the issue, as paths under ``commands/``.
VIEWS = (
    "status/__init__.py",
    "status/gather.py",
    "status/health_gather.py",
    "health.py",
    "tmux.py",
    "stats/__init__.py",
    "flow/flow_pace.py",
    "flow/flow_hourly.py",
)

#: The views that needed nothing else from the service and dropped it.
NO_SERVICE = ("stats/__init__.py", "flow/flow_pace.py", "flow/flow_hourly.py")

_SERVICE_IMPORT = re.compile(
    r"^from dev_org\.service\.loop(?: import .*\bservice\b|\.service import)", re.MULTILINE
)

#: The service's fan-in in ``dev-org quality --json`` before this issue.
FAN_IN_BEFORE = 17


def _text(name: str) -> str:
    return (SOURCE / "entries" / "commands" / name).read_text(encoding="utf-8")


def test_criterion_1_the_views_read_the_folder_from_settings() -> None:
    """No view names the service's copy of the folder; each reads settings'."""
    assert [name for name in VIEWS if "service.CONFIG_DIR" in _text(name)] == []
    assert [name for name in VIEWS if "settings.CONFIG_DIR" not in _text(name)] == []


def test_criterion_2_the_hourly_view_reads_the_settings_folder(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """`dev-org flow --hourly` counts the merge in the trace of the folder settings names."""
    monkeypatch.setattr(settings, "CONFIG_DIR", tmp_path)
    moment = (datetime.now(UTC) - timedelta(minutes=5)).isoformat()
    row = {"event_type": "pr.merged", "occurred_at": moment, "payload": {}}
    (tmp_path / "follow.jsonl").write_text(json.dumps(row) + "\n", encoding="utf-8")
    args = argparse.Namespace(json=True, hourly=True, since="3h", bucket="30m", mark=None, stages=False)
    assert flow_command.flow(args) == 0
    doc = json.loads(capsys.readouterr().out)
    assert sum(bucket["merged"] for bucket in doc["hourly"]["buckets"]) == 1


def test_criterion_2_the_status_view_reads_the_settings_trace(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The overview's flow row reads the trace in the folder settings names."""
    monkeypatch.setattr(settings, "CONFIG_DIR", tmp_path)
    trace = vars(status_gather)["_trace"]
    assert trace() == tmp_path / "follow.jsonl"


def test_criterion_2_the_pace_view_reads_the_settings_trace(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`dev-org flow --pace` reads the trace in the folder settings names when it runs."""
    monkeypatch.setattr(settings, "CONFIG_DIR", tmp_path)
    read: list[pathlib.Path] = []

    def remember(path: pathlib.Path, _events: object) -> list[object]:
        read.append(path)
        return []

    monkeypatch.setattr(flow_pace.flow_rate, "read_flow_records", remember)
    assert flow_pace.show(argparse.Namespace(json=True, since="3h")) == 0
    assert read == [tmp_path / "follow.jsonl"]


def test_criterion_3_the_service_has_fewer_modules_leaning_on_it() -> None:
    """Fan-in is lower by one for each view that no longer imports the service."""
    assert [name for name in NO_SERVICE if _SERVICE_IMPORT.search(_text(name))] == []
    doc = quality.measure(SOURCE, adapter=PythonAdapter())
    (service,) = [m for m in doc["modules"] if m["module"] == "service.loop.service"]
    assert service["fan_in"] <= FAN_IN_BEFORE - len(NO_SERVICE)
