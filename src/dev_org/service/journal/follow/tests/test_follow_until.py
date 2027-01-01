"""A script waits on an issue with ``follow --until <state>`` (issue #778, P7, P15).

``dev-org follow --json --until merged 13`` prints the issue's events, one
``dev-org.event.v1`` object per line, and ends when the issue gets there with
exit code 0. When the issue ends in another state first, it ends with exit
code 1 and the error code ``wrong_state``. The logs are stored fixtures: the
course of one delivery, from picked to merged or to failed.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import TYPE_CHECKING

from dev_org import cli
from dev_org.adapters.agents.quality_python import PythonAdapter
from dev_org.core.observe.log.log import LOG_DIR_ENV, FileLogStore, LogError
from dev_org.entries.commands import follow as follow_command

if TYPE_CHECKING:
    from collections.abc import Iterator

    import pytest

    from dev_org.core.observe.log.log import LogRecord

#: The stored logs stay in the shared folder: ``tests/test_exit_codes.py`` reads them too.
FIXTURES = Path(__file__).resolve().parents[6] / "tests" / "fixtures" / "follow_until"

#: The most independent paths one function may have.
_LIMIT = 10


def _log_from(fixture: str, place: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Put one stored log in a throwaway log place and point dev-org at it."""
    place.mkdir(parents=True, exist_ok=True)
    shutil.copy(FIXTURES / f"{fixture}.jsonl", place / "events.jsonl")
    monkeypatch.setenv(LOG_DIR_ENV, str(place))
    return place


def _objects(text: str) -> list[dict[str, object]]:
    return [json.loads(line) for line in text.splitlines() if line.strip()]


def test_a_follow_ends_with_exit_0_when_the_stored_issue_merges(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    """The stored course ends in a merge: one event per line, exit code 0."""
    _log_from("merged", tmp_path / "log", monkeypatch)
    code = cli.main(["follow", "--json", "--until", "merged", "13"])
    out = capsys.readouterr()
    assert code == 0
    events = _objects(out.out)
    assert [event["event_type"] for event in events] == [
        "delivery.picked",
        "delivery.started",
        "pr.opened",
        "pr.merged",
    ]
    assert all(event["schema"] == "dev-org.event.v1" for event in events)
    assert "is now" not in out.err  # a wait is not the old name's look


def test_a_follow_ends_with_exit_1_when_the_issue_fails_instead(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    """The stored course ends failed: exit code 1, code wrong_state, events still printed."""
    _log_from("failed", tmp_path / "log", monkeypatch)
    code = cli.main(["follow", "--json", "--until", "merged", "13"])
    out = capsys.readouterr()
    assert code == 1
    assert _objects(out.out)[-1]["event_type"] == "delivery.finished"
    error = json.loads(out.err.strip().splitlines()[-1])
    assert error["schema"] == "dev-org.error.v1"
    assert error["code"] == "wrong_state"
    assert error["exit"] == 1


def test_a_follow_keeps_waiting_until_the_merge_reaches_the_log(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    """The merge arrives while the follow waits: it is printed once, then the follow ends."""
    place = _log_from("merged", tmp_path / "log", monkeypatch)
    lines = (place / "events.jsonl").read_text(encoding="utf-8").splitlines(keepends=True)
    (place / "events.jsonl").write_text("".join(lines[:-1]), encoding="utf-8")
    looks: list[float] = []

    def merge_arrives(seconds: float) -> None:
        looks.append(seconds)
        with (place / "events.jsonl").open("a", encoding="utf-8") as handle:
            handle.write(lines[-1])

    args = cli.build_parser().parse_args(["follow", "--json", "--until", "merged", "13"])
    code = follow_command.follow_until(args, sleep=merge_arrives)
    events = _objects(capsys.readouterr().out)
    assert code == 0
    assert len(looks) == 1
    assert [event["seq"] for event in events] == [1, 2, 3, 4]


def test_a_follow_prints_each_event_once_and_in_order_across_looks(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    """The course arrives one event per look, with a look that brings nothing: no event repeats."""
    place = _log_from("merged", tmp_path / "log", monkeypatch)
    lines = (place / "events.jsonl").read_text(encoding="utf-8").splitlines(keepends=True)
    (place / "events.jsonl").write_text(lines[0], encoding="utf-8")
    arriving = iter([lines[1], "", lines[2], lines[3]])
    printed: list[list[object]] = []

    def next_event(_seconds: float) -> None:
        printed.append([event["seq"] for event in _objects(capsys.readouterr().out)])
        with (place / "events.jsonl").open("a", encoding="utf-8") as handle:
            handle.write(next(arriving))

    args = cli.build_parser().parse_args(["follow", "--json", "--until", "merged", "13"])
    code = follow_command.follow_until(args, sleep=next_event)
    printed.append([event["seq"] for event in _objects(capsys.readouterr().out)])
    assert code == 0
    assert printed == [[1], [2], [], [3], [4]]


def test_a_log_that_goes_away_during_the_wait_is_read_again(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    """Two looks in a row find no log: the follow waits on, and the next look prints the merge."""
    place = _log_from("merged", tmp_path / "log", monkeypatch)
    whole = FileLogStore(place).read_all()
    gone = LogError("the store went away")
    looks: Iterator[list[LogRecord] | LogError] = iter([whole[:-1], gone, gone, whole])
    slept: list[float] = []

    def look(_store: FileLogStore) -> list[LogRecord]:
        found = next(looks)
        if isinstance(found, LogError):
            raise found
        return list(found)

    monkeypatch.setattr(FileLogStore, "read_all", look)
    args = cli.build_parser().parse_args(["follow", "--json", "--until", "merged", "13"])
    code = follow_command.follow_until(args, sleep=slept.append)
    out = capsys.readouterr()
    assert code == 0
    assert len(slept) == 3
    assert [event["seq"] for event in _objects(out.out)] == [1, 2, 3, 4]
    assert out.err == ""


def test_a_follow_until_a_state_without_an_issue_is_typed_wrongly(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    """A state belongs to one issue: no issue is exit code 2, with the way to type it."""
    _log_from("merged", tmp_path / "log", monkeypatch)
    code = cli.main(["follow", "--until", "merged"])
    out = capsys.readouterr()
    assert code == 2
    assert out.out == ""
    assert "dev-org follow --json --until merged 13" in out.err


def test_a_follow_until_a_time_keeps_its_old_meaning(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    """``--until`` with a time is still the end of the window, not a wait."""
    _log_from("merged", tmp_path / "log", monkeypatch)
    code = cli.main(["follow", "--json", "--since", "2026-12-14", "--until", "2026-12-15T09:02:00Z"])
    out = capsys.readouterr()
    assert code == 0
    assert 'is now "log"' in out.err
    assert [event["seq"] for event in _objects(out.out)] == [1, 2]


def test_a_follow_on_an_unreadable_log_exits_3(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    """A log that cannot be read at the start is exit code 3 (CLI-R6)."""
    place = _log_from("merged", tmp_path / "log", monkeypatch)

    reason = "the store cannot be read"

    def unreadable(_store: FileLogStore) -> list[object]:
        raise LogError(reason)

    monkeypatch.setattr(FileLogStore, "read_all", unreadable)
    assert place.exists()
    code = cli.main(["follow", "--json", "--until", "merged", "13"])
    assert code == 3
    assert json.loads(capsys.readouterr().err.strip().splitlines()[-1])["code"] == "unreachable"


def test_no_function_in_the_follow_command_is_over_ten() -> None:
    """The wait and its steps stay small enough to change safely (issue #2685)."""
    path = Path(str(follow_command.__file__))
    functions = PythonAdapter().read(path.parents[2], path).functions or ()
    steps = {function.name: function.complexity or 0 for function in functions}
    assert {"follow_until", "_typed_wait", "_print_new", "_has_arrived"} <= set(steps)
    assert {name: count for name, count in steps.items() if count > _LIMIT} == {}
