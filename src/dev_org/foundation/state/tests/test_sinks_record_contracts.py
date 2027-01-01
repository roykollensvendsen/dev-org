"""The guard that saves an event's issue and attempt asks only for those.

Issue #3065: before dev-org keeps an event in the durable log, it makes sure the
issue and the attempt the event belongs to are there too. The helper that does
this used to ask for a store with every kind of record, so nobody could see
which ones it reads. It now takes one contract made of the issue and attempt
stores alone, and a test runs it against a stand-in with only those operations,
so reaching for another kind of record fails with a missing operation.
"""

from __future__ import annotations

import ast
from pathlib import Path
from typing import Any, get_protocol_members

from dev_org.foundation.state.store import AttemptStore, InMemoryStore, TaskStore
from dev_org.service.journal.sinks import records


def _operations(*contracts: type) -> set[str]:
    """Every operation the contracts offer together."""
    return {name for contract in contracts for name in get_protocol_members(contract)}


def _only(kept: InMemoryStore, *contracts: type) -> Any:
    """A stand-in over ``kept`` with the operations of ``contracts`` and no others."""
    operations = {name: staticmethod(getattr(kept, name)) for name in _operations(*contracts)}
    return type("OnlyThese", (), operations)()


def _names_used(source: str) -> set[str]:
    """Every name a source text imports, reads or reaches through a module."""
    names: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.alias):
            names.add(node.name)
        elif isinstance(node, ast.Name):
            names.add(node.id)
        elif isinstance(node, ast.Attribute):
            names.add(node.attr)
    return names


def _record(**overrides: object) -> dict[str, object]:
    """One followed event's fields: an organization, a project and a title."""
    record: dict[str, object] = {
        "organization_id": "o-1",
        "project_id": "p-1",
        "title": "Fix the title",
    }
    record.update(overrides)
    return record


def test_it_saves_a_missing_issue_and_attempt() -> None:
    kept = InMemoryStore()
    fewer = _only(kept, TaskStore, AttemptStore)
    assert not hasattr(fewer, "save_event")

    records.ensure_task_and_attempt(fewer, _record(), "t-1", "a-1")

    task = kept.get_task("t-1")
    attempt = kept.get_attempt("a-1")
    assert task is not None
    assert attempt is not None
    assert task.title == "Fix the title"
    assert attempt.task_id == "t-1"
    assert attempt.status == "running"


def test_it_leaves_a_saved_issue_and_attempt_unchanged() -> None:
    kept = InMemoryStore()
    fewer = _only(kept, TaskStore, AttemptStore)
    records.ensure_task_and_attempt(fewer, _record(), "t-1", "a-1")
    before = (kept.get_task("t-1"), kept.get_attempt("a-1"))

    records.ensure_task_and_attempt(fewer, _record(title="A new title"), "t-1", "a-1")

    assert (kept.get_task("t-1"), kept.get_attempt("a-1")) == before
    task = kept.get_task("t-1")
    assert task is not None
    assert task.title == "Fix the title"


def test_an_event_with_no_attempt_saves_no_attempt() -> None:
    kept = InMemoryStore()
    fewer = _only(kept, TaskStore, AttemptStore)

    records.ensure_task_and_attempt(fewer, _record(), "t-1", "")

    task = kept.get_task("t-1")
    assert task is not None
    assert task.title == "Fix the title"
    assert kept.attempts_for_task("t-1") == []


def test_the_guard_uses_only_the_issue_and_attempt_operations() -> None:
    assert get_protocol_members(records.TaskAttemptStore) == _operations(TaskStore, AttemptStore)


def test_the_guard_asks_for_no_named_store() -> None:
    source = Path(str(records.__file__)).read_text(encoding="utf-8")
    assert records.ensure_task_and_attempt.__annotations__["store"] == "TaskAttemptStore"
    banned = {"Store", "InMemoryStore"}
    assert not banned & _names_used(source)
