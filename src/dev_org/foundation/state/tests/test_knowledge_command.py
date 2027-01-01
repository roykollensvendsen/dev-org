"""``dev-org knowledge`` shares a lesson and looks lessons up (issue #2744)."""

from __future__ import annotations

from pathlib import Path
from typing import NamedTuple

import pytest

from dev_org import cli
from dev_org.adapters.agents.quality_python import PythonAdapter
from dev_org.entries.cli import durable_store
from dev_org.entries.commands import knowledge as knowledge_command
from dev_org.foundation.state.models import KnowledgeRecord
from dev_org.foundation.state.store import InMemoryStore

_LIMIT = 10
_LONG = "a" * 60


def test_no_function_in_the_knowledge_command_is_over_ten() -> None:
    """Counted as ``dev-org quality`` counts, each step stays small enough to change safely."""
    path = Path(str(knowledge_command.__file__))
    functions = PythonAdapter().read(path.parents[2], path).functions or ()
    steps = {function.name: function.complexity or 0 for function in functions}
    assert "knowledge" in steps
    assert {name: count for name, count in steps.items() if count > _LIMIT} == {}


def _record(record_id: str, scope: str, problem: str, approach: str, **owner: str) -> KnowledgeRecord:
    """One stored lesson with the given owner."""
    return KnowledgeRecord.model_validate(
        {
            "id": record_id,
            "scope": scope,
            "problem": problem,
            "approach": approach,
            "task_id": "t-1",
            "responsible": "worker",
            **owner,
        }
    )


def _filled_store() -> InMemoryStore:
    """Lessons for two roles, two projects and the whole organization."""
    store = InMemoryStore()
    for record in (
        _record("k-org", "organization", "org problem", "org advice"),
        _record("k-p1", "project", "p-1 problem", "p-1 advice", project_id="p-1"),
        _record("k-p2", "project", "p-2 secret", "p-2 advice", project_id="p-2"),
        _record("k-worker", "role", "worker problem", _LONG + "cut", role_id="worker"),
        _record("k-reviewer", "role", "reviewer problem", "reviewer advice", role_id="reviewer"),
    ):
        store.save_knowledge_record(record)
    return store


def _use(monkeypatch: pytest.MonkeyPatch, store: InMemoryStore | None) -> None:
    """Let the command read and write ``store``; None is a log that cannot be read."""
    monkeypatch.setattr(durable_store, "open_store", lambda: store)


class _Case(NamedTuple):
    """One way to type the command, and what it answers."""

    store: InMemoryStore | None
    argv: list[str]
    code: int
    out: str
    err: str = ""


_UNREADABLE = (
    "error: the log cannot be read\n  why:  the durable log store is unreachable\n  next: dev-org doctor\n"
)
_EVERY_SHARE_VALUE = [
    *("--scope", "component", "--problem", "slow start", "--approach", "warm the cache"),
    *("--task", "t-GH-7", "--responsible", "curator", "--role-id", "reviewer"),
    *("--project-id", "p-1", "--component", "hub", "--worker-id", "w-1"),
]
_CASES = {
    "share with defaults": _Case(
        InMemoryStore(),
        ["share", "--project-id", "p-1"],
        0,
        "dev-org knowledge: shared k-1 (project) for task .\n",
    ),
    "share with every value": _Case(
        InMemoryStore(),
        ["share", *_EVERY_SHARE_VALUE],
        0,
        "dev-org knowledge: shared k-1 (component) for task t-GH-7.\n",
    ),
    "lookup with defaults": _Case(
        _filled_store(),
        [],
        0,
        "dev-org knowledge: 2 record(s) for role worker\n"
        f"  role worker problem: {_LONG}\n"
        "  organization org problem: org advice\n",
    ),
    "lookup with records": _Case(
        _filled_store(),
        ["query", "--role", "reviewer", "--project-id", "p-1", "--authorized", "p-3,,p-1"],
        0,
        "dev-org knowledge: 3 record(s) for role reviewer\n"
        "  role reviewer problem: reviewer advice\n"
        "  project p-1 problem: p-1 advice\n"
        "  organization org problem: org advice\n",
    ),
    "lookup with none": _Case(
        InMemoryStore(), ["query"], 0, "dev-org knowledge: no records for role worker.\n"
    ),
    "lookup with none for a named role": _Case(
        InMemoryStore(),
        ["query", "--role", "reviewer"],
        0,
        "dev-org knowledge: no records for role reviewer.\n",
    ),
    "share in an unreadable store": _Case(None, ["share"], 3, "", _UNREADABLE),
    "lookup in an unreadable store": _Case(None, ["query"], 3, "", _UNREADABLE),
}


@pytest.mark.parametrize("case", _CASES.values(), ids=_CASES.keys())
def test_the_command_prints_its_answer_and_exit_code(
    case: _Case, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Sharing, looking up and an unreadable store each keep their exact words and code."""
    _use(monkeypatch, case.store)
    code = cli.main(["knowledge", *case.argv])
    printed = capsys.readouterr()
    assert (code, printed.out, printed.err) == (case.code, case.out, case.err)


@pytest.mark.parametrize(
    ("argv", "expected"),
    [
        (
            ["--project-id", "p-1"],
            {
                "scope": "project",
                "problem": "",
                "approach": "",
                "task_id": "",
                "responsible": "worker",
                "role_id": None,
                "project_id": "p-1",
                "component": None,
                "worker_id": None,
            },
        ),
        (
            _EVERY_SHARE_VALUE,
            {
                "scope": "component",
                "problem": "slow start",
                "approach": "warm the cache",
                "task_id": "t-GH-7",
                "responsible": "curator",
                "role_id": None,
                "project_id": "p-1",
                "component": "hub",
                "worker_id": None,
            },
        ),
        (["--scope", "role", "--role-id", "reviewer"], {"scope": "role", "role_id": "reviewer"}),
        (["--scope", "worker", "--worker-id", "w-1"], {"scope": "worker", "worker_id": "w-1"}),
    ],
    ids=["defaults", "every value", "role", "worker"],
)
def test_a_shared_lesson_is_stored_with_its_values(
    argv: list[str], expected: dict[str, str | None], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Missing values are filled in, given ones are kept, and only the scope's owner is stored."""
    store = InMemoryStore()
    _use(monkeypatch, store)
    assert cli.main(["knowledge", "share", *argv]) == 0
    (record,) = store.all_knowledge_records()
    assert record.model_dump(include=set(expected)) == expected


def test_sharing_without_naming_the_project_stores_nothing(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The default scope is a project, so a bare share fails on the missing name, as before."""
    store = InMemoryStore()
    _use(monkeypatch, store)
    with pytest.raises(ValueError, match="project scope requires project_id"):
        cli.main(["knowledge", "share"])
    assert store.all_knowledge_records() == []
    assert capsys.readouterr().out == ""


@pytest.mark.parametrize("authorized", [[], ["--authorized", "p-1"]], ids=["no project", "another project"])
def test_a_lookup_in_an_unauthorized_project_is_refused_without_its_records(
    authorized: list[str], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The refusal is the whole answer: no lesson of the project is printed."""
    store = _filled_store()
    _use(monkeypatch, store)
    assert "k-p2" in store.knowledge_records
    code = cli.main(["knowledge", "query", "--project-id", "p-2", *authorized])
    printed = capsys.readouterr()
    refusal = "dev-org knowledge: project p-2 is outside this worker's scope\n"
    assert (code, printed.out, printed.err) == (1, refusal, "")
