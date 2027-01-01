"""The followed events reach the log store that ``dev-org log`` reads (t-GH-726).

``dev-org follow`` is the old name of ``dev-org log`` (OD-CLI-2, CLI-R33): it
shows the log page as the log command draws it — one line per event in four
columns, a step gets no line for its progress (LOG-R16) and repeats fold
(LOG-R17). For that to work the loop and the deliveries must write the events
they journal (the trace and the database ``follow`` read) also to the log store
that ``dev-org log`` reads. This test drives a stand-in loop whose progress
rows alternate between two deliveries and checks that the log narrows them to
start and end lines with the reason on each, and no progress line.
"""

from __future__ import annotations

import ast
import json
import tomllib
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

from dev_org import cli
from dev_org.adapters.agents import quality_python
from dev_org.core.observe.log import log as log_core
from dev_org.core.observe.log.log import LOG_DIR_ENV
from dev_org.core.observe.quality.quality import history as quality_history
from dev_org.foundation.state.models import Event
from dev_org.foundation.state.trace_records.trace_tail import TraceTail
from dev_org.service.journal.follow import watch as follow_watch
from dev_org.service.journal.sinks.records import log_store
from dev_org.service.loop import loop_events, service
from dev_org.service.loop.loop_wiring import merge_pass

if TYPE_CHECKING:
    import pytest

    from dev_org.model.contracts.adapter_contracts.language import FileFacts


def _picked(issue: int, title: str) -> dict[str, object]:
    """One ``loop.picked`` followed event for an issue."""
    return {
        "event_type": "loop.picked",
        "task_id": f"t-GH-{issue}",
        "external_id": str(issue),
        "title": title,
        "source": "dev-org-loop",
        "occurred_at": datetime.now(UTC).isoformat(),
        "payload": {"external_id": issue, "title": title},
    }


def _progress(issue: int, path: str) -> dict[str, object]:
    """One ``task.progress`` poll row observing a touched file."""
    return {
        "event_type": "task.progress",
        "task_id": f"t-GH-{issue}",
        "source": "acp",
        "occurred_at": datetime.now(UTC).isoformat(),
        "payload": {"files": [path], "agent_reported": True},
    }


def _failed(issue: int, reason: str) -> dict[str, object]:
    """One ``loop.failed`` followed event, carrying the reason."""
    return {
        "event_type": "loop.failed",
        "task_id": f"t-GH-{issue}",
        "source": "dev-org-loop",
        "occurred_at": datetime.now(UTC).isoformat(),
        "payload": {"external_id": issue, "reason": reason, "error": reason},
    }


def test_the_log_shows_start_and_end_lines_with_the_reason_and_no_progress(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    """A stand-in loop's alternating progress narrows to start and end, no progress.

    Two deliveries whose progress rows alternate must reach the log store as
    their start (``picked``) and end (``FAILED``) lines — no ``task.progress``
    row becomes a log line, because a step gets no line for its progress
    (LOG-R16). ``dev-org log`` then renders start and end, reason on each.
    """
    monkeypatch.setenv(LOG_DIR_ENV, str(tmp_path / "log"))
    sink = loop_events.loop_event_sink()  # the stand-in loop's journal
    sink("loop.picked", {"external_id": "1", "title": "The cart includes shipping"})
    sink("task.progress", {"external_id": "2", "title": "Two"})
    # The two deliveries' progress rows alternate, as the Why describes.
    for path in ("src/a.py", "src/b.py", "src/a.py"):
        sink("task.progress", {"external_id": "1", "title": "One", "files": [path]})
        sink("task.progress", {"external_id": "2", "title": "Two", "files": [path]})
    sink("loop.picked", {"external_id": "2", "title": "Two"})
    sink("loop.failed", {"external_id": "1", "reason": "engine_died", "error": "engine died"})
    sink("loop.failed", {"external_id": "2", "reason": "no_change", "error": "the engine changed nothing"})

    records = log_store().read_all()
    # Only the translated lifecycle reaches the log: no task.progress row.
    assert [record.event_type for record in records] == [
        "delivery.picked",
        "delivery.picked",
        "delivery.finished",
        "delivery.finished",
    ]

    returncode = cli.main(["log"])
    assert returncode == 0
    out = capsys.readouterr().out
    # The page's word column renders the start and the end on their own lines.
    assert out.count("picked") >= 2
    assert out.count("FAILED") >= 2
    # No progress line: none of the touched file names appears as an event line.
    assert "progress" not in out
    assert "src/a.py" not in out


def test_follow_is_the_alias_of_log_and_warns_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """``dev-org follow`` runs ``log`` and first prints the CLI-R33 warning.

    The old name accepts the old spelling of the issue (``--task t-GH-1``) and
    prints the same view as ``dev-org log 1``, plus the one warning on stderr.
    """
    monkeypatch.setenv(LOG_DIR_ENV, str(tmp_path / "log"))
    store = log_core.FileLogStore(tmp_path / "log")
    store.append(
        log_core.make_record(
            "delivery.picked",
            "roykollensvendsen/dev-org",
            {"title": "one", "priority": 1, "reason": "highest_priority"},
            issue=1,
            text="one",
        )
    )

    capsys.readouterr()
    assert cli.main(["follow", "--task", "t-GH-1"]) == 0
    captured = capsys.readouterr()
    assert 'warning: "follow" is now "log"' in captured.err
    assert "picked" in captured.out
    # The old name's view is the log view for that issue.
    assert "one" in captured.out


def _follow_an_unreachable_store(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], typed: list[str]
) -> tuple[int, str, str]:
    """Run ``follow`` with the log store's place a plain file, so it cannot be reached."""
    blocked = tmp_path / "not-a-folder"
    blocked.write_text("", encoding="utf-8")
    monkeypatch.setenv(LOG_DIR_ENV, str(blocked))
    capsys.readouterr()
    code = cli.main(["follow", *typed])
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def _only_the_unreachable_error(out: str, err: str) -> None:
    """Nothing on stdout, and stderr is the old-name warning and the CLI-R18 error."""
    assert out == ""
    lines = [line for line in err.splitlines() if not line.startswith("warning: ")]
    assert lines == [
        "error: the log cannot be read",
        "  why:  the log store cannot be read",
        "  next: dev-org doctor",
    ]


def test_follow_task_on_an_unreachable_log_store_exits_three(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """``follow --task`` on a log store it cannot reach prints only the error and exits 3 (CLI-R18)."""
    code, out, err = _follow_an_unreachable_store(tmp_path, monkeypatch, capsys, ["--task", "t-GH-5"])
    assert code == 3
    _only_the_unreachable_error(out, err)


def test_follow_since_on_an_unreachable_log_store_exits_three(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """``follow --since`` on a log store it cannot reach prints only the error and exits 3 (CLI-R18)."""
    code, out, err = _follow_an_unreachable_store(tmp_path, monkeypatch, capsys, ["--since", "2h"])
    assert code == 3
    _only_the_unreachable_error(out, err)


def test_follow_task_on_a_readable_log_without_its_events_says_so(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A log that was read and holds nothing for the issue says so in words and exits 0 (LOG-R8)."""
    monkeypatch.setenv(LOG_DIR_ENV, str(tmp_path / "log"))
    capsys.readouterr()
    assert cli.main(["follow", "--task", "t-GH-5"]) == 0
    captured = capsys.readouterr()
    assert "no events for #5 yet" in captured.out
    assert "error:" not in captured.err


def test_follow_task_and_since_on_a_readable_empty_log_say_so_and_exit_zero(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A log that was read and holds nothing is one stdout line and exit 0, both ways (CLI-R8)."""
    monkeypatch.setenv(LOG_DIR_ENV, str(tmp_path / "log"))
    for typed, line in ((["--task", "5"], "no events for #5 yet"), (["--since", "2h"], "no events yet")):
        capsys.readouterr()
        assert cli.main(["follow", *typed]) == 0
        captured = capsys.readouterr()
        assert captured.out.splitlines()[-1] == line
        assert "error:" not in captured.err


def test_follow_task_takes_the_plain_issue_number(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """``follow --task 5`` shows issue 5 alone, never the whole log's events (issue #5790)."""
    monkeypatch.setenv(LOG_DIR_ENV, str(tmp_path / "log"))
    log_core.FileLogStore(tmp_path / "log").append(
        log_core.make_record(
            "delivery.picked",
            "roykollensvendsen/dev-org",
            {"title": "another", "priority": 1, "reason": "highest_priority"},
            issue=1,
            text="another",
        )
    )
    capsys.readouterr()
    assert cli.main(["follow", "--task", "5"]) == 0
    out = capsys.readouterr().out
    assert "no events for #5 yet" in out
    assert "another" not in out


def test_the_loop_merge_pass_reaches_the_log_store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A merge decision the loop's own pass writes reaches the log store.

    The loop runs its own merge step each round (t-GH-462); a pull request it
    merges is written as one ``pr.merged`` event. That event must reach the
    log store ``dev-org log`` reads, so the log page says what the merge pass
    did — the operator's reason for reading the log in the first place
    (t-GH-726). The merge hands the number as text; the page keeps it as a
    number.
    """
    monkeypatch.setenv(LOG_DIR_ENV, str(tmp_path / "log"))
    sink = merge_pass.merge_event_sink()  # the loop's merge pass
    sink(
        "pr.merged",
        {
            "pr": "733",
            "merge_commit": "abcdef0123456789abcdef0123456789abcdef01",
            "by": "dev-org",
            "rule": "green_complete_unprotected",
        },
    )

    records = log_store().read_all()
    assert [record.event_type for record in records] == ["pr.merged"]
    assert records[0].payload["pr"] == 733
    assert records[0].payload["merge_commit"] == "abcdef0123456789abcdef0123456789abcdef01"


def _trace_line(kind: str, issue: int, at: datetime) -> bytes:
    """One trace line, as the loop writes it, ending in a newline."""
    record = {"event_type": kind, "task_id": f"t-GH-{issue}", "occurred_at": at.isoformat()}
    return (json.dumps(record) + "\n").encode()


def _kinds(records: list[dict[str, object]]) -> list[tuple[object, object]]:
    """Each record's kind and task, in order."""
    return [(r["event_type"], r["task_id"]) for r in records]


def test_trace_tail_reads_only_new_whole_records(tmp_path: Path) -> None:
    """The view's trace read sees growth, rotation and a cut-off last line (issue #2437).

    A read after the trace grows adds only the new records; a line still being
    written waits for the read after it is finished; a rotated trace is read
    again from the top, so nothing from the old file stays behind.
    """
    now = datetime(2026, 12, 21, 12, tzinfo=UTC)
    trace = tmp_path / "trace.jsonl"
    trace.write_bytes(_trace_line("task.progress", 1, now))
    tail = TraceTail(trace)
    assert _kinds(tail.read(now)) == [("task.progress", "t-GH-1")]

    whole = _trace_line("task.progress", 2, now)
    with trace.open("ab") as handle:
        handle.write(whole + whole[:10])  # the trace grew, and its last line is cut off
    assert _kinds(tail.read(now)) == [("task.progress", "t-GH-1"), ("task.progress", "t-GH-2")]

    with trace.open("ab") as handle:
        handle.write(whole[10:])  # the cut-off line is finished
    assert _kinds(tail.read(now))[-1] == ("task.progress", "t-GH-2")
    assert len(tail.read(now)) == 3

    trace.write_bytes(_trace_line("loop.picked", 3, now))  # rotated: a new, shorter file
    assert _kinds(tail.read(now)) == [("loop.picked", "t-GH-3")]


class _Connection:
    """A stand-in database connection that only remembers being closed."""

    closed = False

    def close(self) -> None:
        self.closed = True


class _OnlyEvents:
    """The durable log's event reads ``follow`` calls, and no other kind of record."""

    def __init__(self, events: list[Event]) -> None:
        """Hold the events in the order they were appended."""
        self.events = events

    def all_events(self) -> list[Event]:
        """Every event, oldest first."""
        return list(self.events)

    def latest_seq(self) -> int:
        """The sequence number of the newest event."""
        return len(self.events)

    def events_after(self, after_seq: int, *, limit: int) -> list[Event]:
        """At most ``limit`` events after ``after_seq``."""
        return self.events[after_seq : after_seq + limit]


def _event_log(count: int) -> _OnlyEvents:
    """An event log holding ``count`` recorded progress events."""
    return _OnlyEvents(
        [
            Event(
                id=f"e-{n}",
                event_type="task.progress",
                organization_id="o",
                project_id="p",
                task_id=f"t-GH-{n}",
                source="s",
            )
            for n in range(1, count + 1)
        ]
    )


def test_follow_reads_the_durable_log_only_through_its_events(monkeypatch: pytest.MonkeyPatch) -> None:
    """Both durable reads see the same events through the event contract alone (issue #3167).

    The opened log is handed over as the events it offers; the whole history and
    the bounded batch come out as before, and the connection is closed after each.
    """
    store, conns = _event_log(3), []

    def opened() -> tuple[_Connection, _OnlyEvents]:
        conns.append(_Connection())
        return conns[-1], store

    monkeypatch.setattr(follow_watch, "_open_event_log", opened)
    assert [event.task_id for event in follow_watch.durable_events() or []] == ["t-GH-1", "t-GH-2", "t-GH-3"]
    batch = vars(follow_watch)["_durable_follow_batch"](None)
    assert batch is not None
    events, latest, started_fresh = batch
    assert [event.task_id for event in events] == ["t-GH-1", "t-GH-2", "t-GH-3"]
    assert (latest, started_fresh) == (3, True)
    assert [conn.closed for conn in conns] == [True, True]


def test_follow_takes_only_the_record_contracts_it_calls() -> None:
    """The daily measure lists no follow file, and the module declares no whole state layer (issue #3233)."""
    follow = Path(follow_watch.__file__).parent
    root = follow.parents[2]
    files = sorted(f for f in follow.rglob("*.py") if "tests" not in f.parts)
    facts = [quality_python.facts(ast.parse(f.read_text()), f.relative_to(root), "dev_org", 1) for f in files]
    assert quality_history.whole_store(facts) == []
    assert quality_history.whole_store([*facts, _whole_store_file()]) == ["service/journal/follow/wide.py"]
    uses = tomllib.loads((follow / "module.toml").read_text())["module"]["uses"]
    assert "dev_org.foundation.state" not in uses


#: The small record contracts a follow file may take from the record store (issue #5268).
_RECORD_CONTRACTS = frozenset({"AttemptStore", "EventStore", "TaskStore"})


def test_each_follow_file_takes_from_the_store_only_record_contracts() -> None:
    """Every name a follow file takes from the record store is one small contract (issue #5268)."""
    root = Path(follow_watch.__file__).parent
    trees = [
        ast.parse(f.read_text())
        for f in sorted(root.rglob("*.py"))
        if "tests" not in f.relative_to(root).parts
    ]
    taken = {alias.name for tree in trees for alias in _store_aliases(tree)}
    assert taken
    assert taken <= _RECORD_CONTRACTS, taken


def _store_aliases(tree: ast.Module) -> list[ast.alias]:
    """The names one module imports from ``dev_org.foundation.state.store``."""
    found: list[ast.alias] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module == "dev_org.foundation.state.store":
            found.extend(node.names)
    return found


def _whole_store_file() -> FileFacts:
    """A made-up follow file that takes the whole store, to show the measure finds one."""
    tree = ast.parse("from dev_org.foundation.state.store import Store\n")
    return quality_python.facts(tree, Path("service/journal/follow/wide.py"), "dev_org", 1)


def test_no_follow_module_names_the_whole_store() -> None:
    """No file under ``follow/`` says ``Store`` or ``InMemoryStore``, in any form (issues #4003, #4670)."""
    root = Path(follow_watch.__file__).parent
    named = {
        f.name: _store_names(ast.parse(f.read_text()))
        for f in sorted(root.rglob("*.py"))
        if "tests" not in f.relative_to(root).parts
    }
    assert set(named.values()) == {0}, named
    assert _store_names(ast.parse("from dev_org.foundation.state import store\nstore.Store()\n")) == 1
    assert _store_names(ast.parse("from dev_org.foundation.state.store import InMemoryStore\n")) == 1


def test_the_follow_command_names_no_whole_store() -> None:
    """The command that builds the follow view passes no whole ``Store`` either (issue #4256)."""
    command = Path(follow_watch.__file__).parents[3] / "entries" / "commands" / "follow.py"
    assert _store_names(ast.parse(command.read_text())) == 0


#: The whole record contract, and the concrete store that keeps every kind of record.
_WHOLE_STORES = frozenset({"Store", "InMemoryStore"})


def _store_names(tree: ast.Module) -> int:
    """How often the tree names ``Store``: an imported alias, a bare name or an attribute."""
    return sum(1 for node in ast.walk(tree) if _says_store(node))


def _says_store(node: ast.AST) -> bool:
    """Whether one node names a whole store, not a smaller contract such as ``EventStore``."""
    if isinstance(node, ast.alias):
        return node.name in _WHOLE_STORES
    if isinstance(node, ast.Name):
        return node.id in _WHOLE_STORES
    return isinstance(node, ast.Attribute) and node.attr in _WHOLE_STORES


def test_follow_reads_nothing_without_hub_credentials(monkeypatch: pytest.MonkeyPatch) -> None:
    """No hub credentials opens no durable log, so both reads fall back (issue #211)."""
    monkeypatch.setattr(follow_watch, "hub_credentialed", lambda: False)
    assert vars(follow_watch)["_open_event_log"]() is None
    assert follow_watch.durable_events() is None


def _source_names(path: Path) -> set[str]:
    """Every name a file imports, reads or reaches through a module."""
    names: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.alias):
            names.add(node.name)
        elif isinstance(node, ast.Name):
            names.add(node.id)
        elif isinstance(node, ast.Attribute):
            names.add(node.attr)
    return names


class _LookbackOnly(_OnlyEvents):
    """The two event reads a backward look calls, and nothing else."""

    def events_for_task(self, task_id: str) -> list[Event]:
        """Every event of one delivery, in order."""
        return [event for event in self.events if event.task_id == task_id]


class _AlsoOtherRecords(_LookbackOnly):
    """The same events behind a store that also offers another kind of record, as the hub's does."""

    def get_task(self, task_id: str) -> None:
        """No issue is kept; follow must never ask for one."""
        raise AssertionError(task_id)


def _lookback_lines(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], store: object
) -> str:
    """What the service's backward look prints for one delivery and for the whole log on ``store``."""
    monkeypatch.setattr(service, "_durable_store", lambda **_: store)
    look = vars(service)["_follow_lookback"]
    assert look(task="t-GH-2", since=None, until=None) == 0
    assert look(task=None, since=None, until=None) == 0
    return capsys.readouterr().out


def test_follow_prints_the_same_on_narrow_contracts(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The service hands follow only the event reads, and it prints the same lines (issue #4813)."""
    events = _event_log(3).events
    narrow = _lookback_lines(monkeypatch, capsys, _LookbackOnly(events))
    wide = _lookback_lines(monkeypatch, capsys, _AlsoOtherRecords(events))
    assert narrow == wide
    assert "t-GH-2" in narrow
    assert "t-GH-3" in narrow


def test_the_follow_tests_need_no_whole_store_double() -> None:
    """The follow test file runs on record contracts, never a whole store for a type (issue #4670)."""
    assert not _source_names(Path(__file__)) & _WHOLE_STORES
