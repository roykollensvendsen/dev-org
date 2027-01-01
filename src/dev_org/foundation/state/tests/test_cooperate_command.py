"""``dev-org cooperate`` lets one session ask another and prints the evidence (issue #2841)."""

from __future__ import annotations

from pathlib import Path

import pytest

from dev_org import cli
from dev_org.adapters.agents.quality_python import PythonAdapter
from dev_org.entries.cli import durable_store
from dev_org.entries.commands import cooperate as cooperate_command
from dev_org.foundation.state.models import ClientSession, Task
from dev_org.foundation.state.store import InMemoryStore
from dev_org.service.loop import service

_LIMIT = 10
_TASK = Task(
    id="t-GH-7", organization_id="o-1", project_id="p-1", external_id="7", title="a task", priority="P1"
)
_UNREADABLE = (
    "error: the log cannot be read\n  why:  the durable log store is unreachable\n  next: dev-org doctor\n"
)
_EVIDENCE = (
    "dev-org cooperate: msg-worker-t-GH-7-q -> msg-maintainer-t-GH-7-a\n"
    "  statuses: {'msg-worker-t-GH-7-q': ['queued', 'available', 'received', 'processed'],"
    " 'msg-maintainer-t-GH-7-a': ['queued']}\n"
    "  thread: ['task.question', 'task.answer']\n"
    "  shared knowledge: k-1\n"
)
# Each option, the recipe's name for it, a value to type, and the value used when it is left out.
_OPTIONS = {
    "--asker-role": ("asker_role", "reviewer", "worker"),
    "--asker-session": ("asker_session_id", "ses-a", ""),
    "--answerer-role": ("answerer_role", "planner", "maintainer"),
    "--answerer-session": ("answerer_session_id", "ses-b", ""),
    "--question": ("question", "is it green?", ""),
    "--answer": ("answer", "it is red", ""),
    "--knowledge-problem": ("knowledge_problem", "a red check", ""),
    "--knowledge-approach": ("knowledge_approach", "read its log", ""),
    "--node-a": ("node_a", "node-one", "node-local"),
    "--node-b": ("node_b", "node-two", "node-local"),
}


def test_no_function_in_the_cooperate_command_is_over_ten() -> None:
    """Counted as ``dev-org quality`` counts, each step stays small enough to change safely."""
    path = Path(str(cooperate_command.__file__))
    functions = PythonAdapter().read(path.parents[2], path).functions or ()
    steps = {function.name: function.complexity or 0 for function in functions}
    assert "cooperate" in steps
    assert {name: count for name, count in steps.items() if count > _LIMIT} == {}


def _session(session_id: str, role: str) -> ClientSession:
    """One live session holding ``role``."""
    return ClientSession(
        id=session_id,
        actor_id=f"{role}-agent",
        actor_type="agent",
        client_type="mcp",
        organization_id="o-1",
        project_id="p-1",
        role=role,
    )


@pytest.fixture
def store(monkeypatch: pytest.MonkeyPatch) -> InMemoryStore:
    """The log the command reads: one task, and one live session for each role."""
    filled = InMemoryStore()
    filled.save_task(_TASK)
    filled.save_session(_session("ses-a", "worker"))
    filled.save_session(_session("ses-b", "maintainer"))
    monkeypatch.setattr(durable_store, "open_store", lambda: filled)
    return filled


def test_a_successful_exchange_prints_its_evidence(
    store: InMemoryStore, capsys: pytest.CaptureFixture[str]
) -> None:
    """The real recipe runs, and its ids, statuses, thread and lesson are printed word for word."""
    argv = ["--asker-session", "ses-a", "--answerer-session", "ses-b", "--knowledge-problem", "a red check"]
    code = cli.main(["cooperate", "--task", _TASK.id, *argv])
    printed = capsys.readouterr()
    assert (code, printed.out, printed.err) == (0, _EVIDENCE, "")
    assert [record.problem for record in store.all_knowledge_records()] == ["a red check"]


@pytest.mark.parametrize(
    ("argv", "named"), [(["--task", "t-GH-9"], "t-GH-9"), ([], "")], ids=["unknown", "left out"]
)
@pytest.mark.usefixtures("store")
def test_an_unknown_task_is_named_and_exits_zero(
    argv: list[str], named: str, capsys: pytest.CaptureFixture[str]
) -> None:
    """A task the log does not hold is said in one line, and is not a failure."""
    code = cli.main(["cooperate", *argv])
    printed = capsys.readouterr()
    assert (code, printed.out, printed.err) == (
        0,
        f"dev-org cooperate: no task {named} in the durable log.\n",
        "",
    )


def test_an_unreadable_log_is_an_error(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A log that cannot be read is never mistaken for a task that is not there."""
    monkeypatch.setattr(durable_store, "open_store", lambda: None)
    code = cli.main(["cooperate", "--task", _TASK.id])
    printed = capsys.readouterr()
    assert (code, printed.out, printed.err) == (3, "", _UNREADABLE)


@pytest.mark.parametrize("left_out", [*([option] for option in _OPTIONS), [], list(_OPTIONS)], ids=str)
@pytest.mark.usefixtures("store")
def test_each_option_left_out_gets_its_own_default(
    left_out: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Only the option left out is filled in; every value that was typed reaches the recipe."""
    asked: list[dict[str, object]] = []

    def record(_comm: service.SessionComms, **values: object) -> dict[str, object]:
        asked.append(values)
        return dict.fromkeys(("question_id", "answer_id", "statuses", "thread", "knowledge_id"), "")

    monkeypatch.setattr(service.SessionComms, "cooperate", record)
    argv = [
        word
        for option, (_, typed, _) in _OPTIONS.items()
        if option not in left_out
        for word in (option, typed)
    ]
    expected = {
        name: default if option in left_out else typed for option, (name, typed, default) in _OPTIONS.items()
    }
    assert cli.main(["cooperate", "--task", _TASK.id, *argv]) == 0
    assert asked == [{"task": _TASK, **expected}]
