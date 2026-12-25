"""Issue #4084: the status, health and flow views read the config folder from settings.

The read-only views took the folder as ``service.CONFIG_DIR``, a copy of
``settings.CONFIG_DIR``, which tied them to the most depended-on module.
"""

from __future__ import annotations

import ast
import json
import os
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from dev_org.agents.quality_python import PythonAdapter
from dev_org.core.quality import measure as quality

SOURCE = Path(__file__).resolve().parents[1] / "src" / "dev_org"
ROOT = SOURCE / "commands"
#: The service's fan-in on main before this change; three views dropped its import.
FAN_IN_BEFORE = 17
VIEWS = (
    "status/__init__.py",
    "status/gather.py",
    "status/health_gather.py",
    "health.py",
    "tmux.py",
    "stats.py",
    "flow_pace.py",
    "flow_hourly.py",
)
#: The views that used nothing else from the service and dropped its import.
FREED = ("stats.py", "flow_pace.py", "flow_hourly.py")


def _imports_service(path: Path) -> bool:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    nodes = [n for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)]
    return any(n.module == "dev_org" and "service" in {a.name for a in n.names} for n in nodes)


@pytest.mark.parametrize("view", VIEWS)
def test_the_eight_views_read_the_settings_folder_not_the_services_copy(view: str) -> None:
    text = (ROOT / view).read_text(encoding="utf-8")
    assert "service.CONFIG_DIR" not in text
    assert "settings.CONFIG_DIR" in text


def test_views_that_need_nothing_else_no_longer_import_the_service() -> None:
    assert [view for view in FREED if _imports_service(ROOT / view)] == []
    assert all(_imports_service(ROOT / view) for view in VIEWS if view not in FREED)


def _trace_line(kind: str, minutes_ago: int, **fields: object) -> str:
    at = (datetime.now(UTC) - timedelta(minutes=minutes_ago)).isoformat()
    task = "t-GH-1" if kind != "pr.merged" else ""
    record = {"event_type": kind, "occurred_at": at, "task_id": task, "payload": fields}
    return json.dumps(record) + "\n"


def test_the_installed_flow_command_reads_the_folder_the_operator_names(tmp_path: Path) -> None:
    """A fresh process, as the operator runs it, reads the trace of the folder it is given."""
    lines = (
        _trace_line("loop.picked", 65),
        _trace_line("pr.opened", 30, pr="11", draft=False),
        _trace_line("pr.merged", 5, pr="11"),
    )
    (tmp_path / "follow.jsonl").write_text("".join(lines), encoding="utf-8")
    env = {**os.environ, "DEVORG_CONFIG_DIR": str(tmp_path)}
    code = "import sys; from dev_org.cli import main; sys.exit(main())"
    argv = [sys.executable, "-c", code, "flow", "--pace", "--json", "--since", "4h"]
    done = subprocess.run(argv, env=env, capture_output=True, text=True, timeout=120, check=False)
    assert done.returncode == 0, done.stderr
    document = json.loads(done.stdout)
    assert sum(hour["prs_merged"] for hour in document["pace"]["hours"]) == 1


def test_the_quality_command_reports_the_services_lower_fan_in() -> None:
    """The number `dev-org quality --json` reports fell by one for each freed view."""
    doc = quality.measure(SOURCE, adapter=PythonAdapter())
    (service,) = [m for m in doc["modules"] if m["module"] == "service"]
    assert service["fan_in"] <= FAN_IN_BEFORE - len(FREED)
