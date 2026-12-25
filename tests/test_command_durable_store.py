"""Commands open the durable log store through their own door (issue #4060).

A command that only needs the store, or the one error it gives when the store
cannot be read, no longer imports the whole loop service for them. These
tests pin the door's hub-only refusal, the shared error, and that no module
outside the service reaches the service's private helpers.
"""

from __future__ import annotations

import pathlib
import re

import psycopg
import pytest

from dev_org import cli_errors
from dev_org.agents.quality_python import PythonAdapter
from dev_org.commands import durable_store
from dev_org.core.quality import measure as quality

ROOT = pathlib.Path(__file__).resolve().parents[1]
SOURCE = ROOT / "src" / "dev_org"
_PRIVATE = re.compile(r"service\._(durable_store|log_unreadable)\b")

#: The commands that leaned on the service mostly to open the store, and now
#: import nothing of it: fifteen fewer modules depend on the service.
STORE_ONLY = (
    "answer",
    "api",
    "backup",
    "compare",
    "cooperate",
    "doctor/checks",
    "flow",
    "inbox",
    "knowledge",
    "message",
    "next",
    "roles",
    "send",
    "status/show_gather",
    "thread",
    "workload",
)


def _clear(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in ("DEVORG_PG_DSN", "DEVORG_CTRL_TOKEN", "DEVORG_NODE_TOKEN", "DEVORG_SESSION_TOKEN"):
        monkeypatch.delenv(key, raising=False)


def _connect_spy(monkeypatch: pytest.MonkeyPatch) -> list[object]:
    calls: list[object] = []

    def spy(*args: object, **kwargs: object) -> object:
        calls.append((args, kwargs))
        msg = "test database is unreachable by design"
        raise psycopg.OperationalError(msg)

    monkeypatch.setattr(psycopg, "connect", spy)
    return calls


@pytest.mark.parametrize("token", ["DEVORG_SESSION_TOKEN", "DEVORG_NODE_TOKEN"])
def test_the_command_door_refuses_a_session_and_a_node(monkeypatch: pytest.MonkeyPatch, token: str) -> None:
    """Without hub credentials the door returns None before any connection."""
    _clear(monkeypatch)
    monkeypatch.setenv(token, "not-a-hub")
    calls = _connect_spy(monkeypatch)
    assert durable_store.open_store() is None
    assert durable_store.open_store(read_only=True) is None
    assert calls == []


def test_the_hub_reaches_the_store_through_the_command_door(monkeypatch: pytest.MonkeyPatch) -> None:
    """A hub attempts the connection; an unreachable store still answers None."""
    _clear(monkeypatch)
    monkeypatch.setenv("DEVORG_PG_DSN", "host=localhost port=5432 dbname=devorg")
    monkeypatch.setenv("DEVORG_CTRL_TOKEN", "hub-secret")
    calls = _connect_spy(monkeypatch)
    assert durable_store.open_store(read_only=True) is None
    assert calls


def test_the_unreadable_log_error_is_one_answer_with_exit_three() -> None:
    """The error lives with the other command errors and names doctor."""
    error = cli_errors.log_unreadable()
    assert error.exit == cli_errors.Exit.UNREACHABLE
    assert (error.message, error.why, error.next) == (
        "the log cannot be read",
        "the durable log store is unreachable",
        "dev-org doctor",
    )


def test_no_module_outside_the_service_calls_its_private_store_helpers() -> None:
    """Only the service itself still reaches its own private opener."""
    found = [
        str(path.relative_to(SOURCE))
        for path in sorted(SOURCE.rglob("*.py"))
        if path.name != "service.py" and _PRIVATE.search(path.read_text(encoding="utf-8"))
    ]
    assert found == []


def test_the_commands_that_only_open_the_store_do_not_import_the_service() -> None:
    """These commands depend on the store door, not the whole service."""
    service_import = re.compile(r"^from dev_org(?: import .*\bservice\b|\.service import)", re.MULTILINE)
    found = [
        name
        for name in STORE_ONLY
        if service_import.search((SOURCE / "commands" / f"{name}.py").read_text(encoding="utf-8"))
    ]
    assert found == []


#: The service's fan-in in the quality measure before issue #4060 moved the door.
FAN_IN_BEFORE = 52


def test_the_quality_measure_counts_fifteen_fewer_modules_on_the_service() -> None:
    """The number `dev-org quality --json` reports fell by at least fifteen."""
    doc = quality.measure(SOURCE, adapter=PythonAdapter())
    (service,) = [m for m in doc["modules"] if m["module"] == "service"]
    assert service["fan_in"] <= FAN_IN_BEFORE - 15


#: The views that read the trace and the settings folder directly (issue #4084).
#: Each may keep an import of the loop service for its other seams, but none of
#: them may name its copy of the folder.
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


def test_the_views_read_the_settings_folder_not_the_services_copy() -> None:
    """The status, health, tmux, stats and flow views read the folder straight from settings."""
    for name in CONFIG_VIEWS:
        source = (SOURCE / name).read_text(encoding="utf-8")
        assert "service.CONFIG_DIR" not in source, name
        assert "settings.CONFIG_DIR" in source, name


#: The views of issue #4084 that used the service only for its folder copy.
FOLDER_ONLY_VIEWS = ("stats", "flow_pace", "flow_hourly")

#: The service's fan-in in the quality measure before issue #4084.
FAN_IN_BEFORE_VIEWS = 37


def test_the_views_that_only_needed_the_folder_drop_the_service() -> None:
    """Each view that dropped its import lowers the service's fan-in by one."""
    service_import = re.compile(r"^from dev_org(?: import .*\bservice\b|\.service import)", re.MULTILINE)
    found = [
        name
        for name in FOLDER_ONLY_VIEWS
        if service_import.search((SOURCE / "commands" / f"{name}.py").read_text(encoding="utf-8"))
    ]
    assert found == []
    doc = quality.measure(SOURCE, adapter=PythonAdapter())
    (service,) = [m for m in doc["modules"] if m["module"] == "service"]
    assert service["fan_in"] <= FAN_IN_BEFORE_VIEWS - len(FOLDER_ONLY_VIEWS)
