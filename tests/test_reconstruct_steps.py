"""What rebuilding the lost event log adds, prints and closes (issue #2964)."""

from __future__ import annotations

import ast
import json
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from dev_org import cli
from dev_org.adapters.agents.quality_python import complexity
from dev_org.entries.commands import reconstruct as rebuild
from dev_org.service.loop import service

if TYPE_CHECKING:
    from dev_org.foundation.state.models import Event

_WHEN = "2026-10-01T08:00:00+00:00"
_UNREADABLE = """error: the log cannot be read
  why:  the durable log store is unreachable
  next: dev-org doctor
"""


class _Database:
    """A stand-in for the database: it keeps events by id and says when it is closed."""

    def __init__(self) -> None:
        self.kept: dict[str, Event] = {}
        self.closed = 0
        self.fails_at = ""

    def close(self) -> None:
        self.closed += 1

    def fail_at(self, step: str) -> None:
        """Break when the named step is the one meant to fail."""
        if self.fails_at == step:
            message = f"the database broke at {step}"
            raise RuntimeError(message)


class _Store:
    """The two things the command asks of the real store: to open, and to add what is missing."""

    def __init__(self, database: _Database) -> None:
        database.fail_at("open")
        self._database = database

    def reconstruct_events(self, events: list[Event]) -> int:
        self._database.fail_at("add")
        before = len(self._database.kept)
        for event in events:
            self._database.kept.setdefault(event.id, event)
        return len(self._database.kept) - before


def _record(**fields: object) -> dict[str, object]:
    """One trace record with a kind and a source, and the given fields."""
    return {"event_type": "task.progress", "source": "acp", **fields}


@pytest.fixture
def database(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> _Database:
    """A reachable database, and a trace with three records that count and three that do not."""
    records = [
        _record(task_id="t-1", attempt_id="a-1", occurred_at=_WHEN),
        _record(task_id="t-1", attempt_id="a-2", occurred_at=_WHEN),
        _record(task_id="t-2", occurred_at=_WHEN),
        _record(task_id="t-3", attempt_id="a-3"),
        _record(attempt_id="a-4", occurred_at=_WHEN),
        _record(task_id=None, occurred_at=None),
    ]
    lines = [json.dumps(record) for record in records]
    (tmp_path / "follow.jsonl").write_text("\n".join([*lines, "not a record"]), encoding="utf-8")
    fake = _Database()
    monkeypatch.setattr(service, "CONFIG_DIR", tmp_path)
    monkeypatch.setattr("dev_org.entries.cli.privilege.gate_privileged", lambda _command: None)
    monkeypatch.setattr(service, "hub_credentialed", lambda: True)
    monkeypatch.setattr(rebuild, "require_hub_dsn", lambda: "a database address")
    monkeypatch.setattr(service.psycopg, "connect", lambda _dsn: fake)
    monkeypatch.setattr(service, "PostgresStore", _Store)
    return fake


def test_no_function_of_the_rebuild_is_over_complexity_ten() -> None:
    """Every step is simple, and none earns that with a switched-off complexity limit."""
    source = Path(rebuild.__file__).read_text(encoding="utf-8")
    functions = [node for node in ast.walk(ast.parse(source)) if isinstance(node, ast.FunctionDef)]

    assert "reconstruct" in {node.name for node in functions}
    assert [(node.name, complexity(node)) for node in functions if complexity(node) > 10] == []
    assert "C901" not in source
    assert source.count("noqa") == 3, "the rebuild gained or lost a lint exception"


def test_only_dated_task_records_are_added_back(
    database: _Database, capsys: pytest.CaptureFixture[str]
) -> None:
    """A record without a task or a time is left out, and a second run adds nothing."""
    assert cli.main(["reconstruct"]) == 0
    assert capsys.readouterr().out == (
        "dev-org reconstruct: appended 3 event(s) from 3 trace record(s) (0 already present, skipped)\n"
    )
    added = [(event.task_id, event.attempt_id) for event in database.kept.values()]
    assert added == [("t-1", "a-1"), ("t-1", "a-2"), ("t-2", "")]

    database.kept.popitem()
    assert cli.main(["reconstruct"]) == 0
    assert capsys.readouterr().out == (
        "dev-org reconstruct: appended 1 event(s) from 3 trace record(s) (2 already present, skipped)\n"
    )


@pytest.mark.parametrize(
    ("fails_at", "code", "error"), [("", 0, ""), ("open", 3, _UNREADABLE), ("add", 3, _UNREADABLE)]
)
def test_the_connection_is_closed_when_the_rebuild_fails_or_succeeds(
    database: _Database, capsys: pytest.CaptureFixture[str], fails_at: str, code: int, error: str
) -> None:
    """Whichever step breaks, the connection is closed once and the answer is the known one."""
    database.fails_at = fails_at

    assert cli.main(["reconstruct"]) == code

    assert database.closed == 1
    assert capsys.readouterr().err == error
