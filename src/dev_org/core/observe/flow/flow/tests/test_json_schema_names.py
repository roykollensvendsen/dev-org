"""A ``--json`` object names its shape, and loses no field within one version (issue #5662).

CLI-R35 gives the object a ``"schema": "dev-org.<name>.v1"``. CLI-R36 lets a
version only gain fields. Each list below holds one object's fields. A field
inside a list is written ``causes[].stops``.
"""

from __future__ import annotations

import argparse
import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from dev_org.core.observe.flow.flow import fix_effect, losses_daily
from dev_org.entries.commands import losses as losses_command
from dev_org.entries.commands import set_aside as set_aside_command
from dev_org.model.backlog.set_aside import SET_ASIDE_EVENT
from dev_org.model.board.board import BoardIssue
from dev_org.service.loop.loop_wiring import flow_watch

LOSSES_TRACE = (Path(__file__).resolve().parents[7] / "tests") / "fixtures" / "flow" / "losses.jsonl"
NOW = datetime(2026, 12, 26, 12, tzinfo=UTC)

#: What the daily ``flow.losses`` record and ``dev-org losses --json`` share.
SUM_FIELDS = frozenset(
    {
        "since",
        "until",
        "stops",
        "unknown_share",
        "causes",
        "causes[].kind",
        "causes[].cause",
        "causes[].stops",
        "causes[].hours",
        "causes[].change",
        "causes[].engines",
        "causes[].models",
        "causes[].examples",
    }
)
LOSSES_FIELDS = SUM_FIELDS | {
    "schema",
    "fixed",
    "fixed.fixes",
    "fixed.fixes[].issue",
    "fixed.fixes[].kind",
    "fixed.fixes[].cause",
    "fixed.fixes[].closed_at",
    "fixed.fixes[].before",
    "fixed.fixes[].before.stops",
    "fixed.fixes[].before.attempts",
    "fixed.fixes[].after",
    "fixed.fixes[].after.stops",
    "fixed.fixes[].after.attempts",
    "fixed.fixes[].verdict",
    "fixed.last",
    "fixed.helped",
    "fixed.too_few",
}


def _fields(value: object, at: str = "") -> set[str]:
    """Every field name in ``value``, with the names of the fields around it."""
    found: set[str] = set()
    if isinstance(value, dict):
        for name, inner in value.items():
            path = f"{at}.{name}" if at else str(name)
            found |= {path} | _fields(inner, path)
    elif isinstance(value, list):
        for item in value:
            found |= _fields(item, f"{at}[]")
    return found


def _assert_keeps(printed: object, fields: frozenset[str]) -> None:
    """Fail with the name of each of ``fields`` that ``printed`` no longer has."""
    gone = sorted(fields - _fields(printed))
    assert not gone, f"fields removed or renamed within one schema version: {', '.join(gone)}"


def _losses_trace(folder: Path) -> Path:
    """The recorded stops, and one checked fix so that ``fixed`` holds an entry."""
    week = fix_effect.Period(stops=6, attempts=20)
    checked = fix_effect.Effect("4501", "split_failed", "c1", NOW, before=week, after=week)
    record = {
        "event_type": fix_effect.CHECKED,
        "occurred_at": NOW.isoformat(),
        "payload": checked.as_dict(),
    }
    trace = folder / "follow.jsonl"
    trace.write_text(LOSSES_TRACE.read_text(encoding="utf-8") + json.dumps(record) + "\n", encoding="utf-8")
    return trace


def test_losses_json_names_its_schema_and_the_daily_record_does_not(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Criterion 1: the command's object gains the name; ``flow.losses`` keeps exactly its fields."""
    trace = _losses_trace(tmp_path)
    monkeypatch.setattr("dev_org.service.loop.service.CONFIG_DIR", tmp_path)
    assert losses_command.losses(argparse.Namespace(json=True, now=NOW)) == 0
    printed = json.loads(capsys.readouterr().out)
    assert printed["schema"] == "dev-org.losses.v1"
    _assert_keeps(printed, LOSSES_FIELDS)

    emitted: list[tuple[str, dict[str, object]]] = []
    flow_watch.daily_losses_watch(trace, lambda *event: emitted.append(event), now=lambda: NOW).step()
    [(kind, record)] = emitted
    assert kind == losses_daily.RECORDED
    assert set(record) == {"day"} | {name for name in SUM_FIELDS if "[]" not in name}
    _assert_keeps(record, SUM_FIELDS)


SET_ASIDE_FIELDS = frozenset(
    {
        "schema",
        "total",
        "causes",
        "causes[].cause",
        "causes[].count",
        "causes[].issues",
        "causes[].issues[].number",
        "causes[].issues[].title",
        "causes[].issues[].days",
        "causes[].issues[].brings_back",
    }
)


def test_set_aside_json_names_its_schema(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Criterion 2: the command's object gains the name and keeps every field."""
    record = {
        "event_type": SET_ASIDE_EVENT,
        "occurred_at": NOW.isoformat(),
        "payload": {"external_id": "GH-1", "cause": "split failed"},
    }
    (tmp_path / "follow.jsonl").write_text(json.dumps(record) + "\n", encoding="utf-8")
    issue = BoardIssue(external_id="GH-1", title="Issue 1", labels=frozenset({"stopped"}))
    monkeypatch.setattr("dev_org.service.loop.service.CONFIG_DIR", tmp_path)
    monkeypatch.setattr("dev_org.service.hosts.board_wiring.fetch_open_issues", lambda _repo: [issue])
    assert set_aside_command.set_aside(argparse.Namespace(repo="o/r", json=True, now=NOW)) == 0
    printed = json.loads(capsys.readouterr().out)
    assert printed["schema"] == "dev-org.set-aside.v1"
    _assert_keeps(printed, SET_ASIDE_FIELDS)


MADE_UP_FIELDS = frozenset({"schema", "total", "rows", "rows[].name"})


def _made_up() -> dict[str, object]:
    return {"schema": "dev-org.made-up.v1", "total": 1, "rows": [{"name": "a"}]}


def test_a_lost_field_fails_by_name_and_a_new_field_passes() -> None:
    """Criterion 3: removing or renaming a field is caught, at any depth; adding one is not."""
    _assert_keeps(_made_up() | {"new": 1, "rows": [{"name": "a", "new": 2}]}, MADE_UP_FIELDS)

    removed = _made_up()
    del removed["total"]
    with pytest.raises(AssertionError, match=r"(?m): total$"):
        _assert_keeps(removed, MADE_UP_FIELDS)
    with pytest.raises(AssertionError, match=r"(?m): rows\[\]\.name$"):
        _assert_keeps(_made_up() | {"rows": [{"title": "a"}]}, MADE_UP_FIELDS)
