"""The journal's long functions happen in small steps, and write the same as before (issue #2587)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from dev_org.adapters.agents.quality_python import PythonAdapter
from dev_org.core.observe.log import log
from dev_org.core.observe.log.log import (
    DeliveryDiff,
    DeliveryWork,
    FileLogStore,
    LogError,
    LoopLog,
    delivery_work_line,
    make_record,
)
from dev_org.core.observe.log.log_catalogue import EVENT_CATALOGUE

_LIMIT = 10
_PROJECT = "example/shop"
_BEGAN = datetime(2026, 12, 2, 8, 0, tzinfo=UTC)
_NOW = datetime(2026, 12, 2, 9, 0, tzinfo=UTC)
#: An engine report that names nothing; the one payload field that may not be null.
_UNUSED: dict[str, object] = {"engine_s": None, "tokens": None, "money": None}

#: One event of a story: its name, and the issue it is about when it has one.
type _Event = tuple[str, int | None]

_START: _Event = ("loop.started", None)
_STOP: _Event = ("loop.stopped", None)
_PAUSE: _Event = ("loop.paused", None)
_RESUME: _Event = ("loop.resumed", None)


def _tell(place: Path, story: list[_Event]) -> list[str]:
    """Write one event a minute from 08:00 and answer their event ids."""
    store = FileLogStore(place)
    for minute, (event, issue) in enumerate(story):
        required = EVENT_CATALOGUE[event]["required_payload"]
        assert isinstance(required, list)
        store.append(
            make_record(
                event,
                _PROJECT,
                {name: _UNUSED if name == "used" else None for name in required},
                issue=issue,
                claimed=("used",) if "used" in required else (),
                occurred_at=_BEGAN + timedelta(minutes=minute),
                event_id=f"ev-{minute:012x}",
            )
        )
    return [record.event_id for record in store.read_all()]


def test_no_function_in_the_journal_is_over_ten() -> None:
    folder = Path(log.__file__).parent
    steps: dict[str, int] = {}
    for path in folder.glob("*.py"):
        assert "noqa: C901" not in path.read_text(encoding="utf-8"), path.name
        functions = PythonAdapter().read(folder.parents[1], path).functions or ()
        steps |= {f"{path.name}::{function.name}": function.complexity or 0 for function in functions}
    assert {"loop_log.py::recover", "loop_log.py::_left_open"} <= steps.keys()
    assert {"usage.py::delivery_work_line", "store.py::_parse_trace"} <= steps.keys()
    assert {name: count for name, count in steps.items() if count > _LIMIT} == {}


@dataclass(frozen=True)
class _Lost:
    """What a dead loop left: its events, the start the end names, and what runs on."""

    story: list[_Event]
    cause: int | None
    runs_on: list[int]


@pytest.mark.parametrize(
    "lost",
    [
        pytest.param(_Lost([_START], 0, []), id="an open start"),
        pytest.param(_Lost([_START, _STOP, _START], 2, []), id="only the last start is open"),
        pytest.param(_Lost([_START, _PAUSE], 0, []), id="an open start and an open pause"),
        pytest.param(_Lost([_PAUSE], None, []), id="an open pause with no start"),
        pytest.param(_Lost([_START, _STOP, _PAUSE], None, []), id="a pause after the stop"),
        pytest.param(_Lost([_START, _PAUSE, _RESUME], 0, []), id="a pause that ended"),
        pytest.param(
            _Lost([_START, ("delivery.started", 12), ("delivery.started", 11)], 0, [12, 11]),
            id="two deliveries running, in the order they started",
        ),
        pytest.param(
            _Lost([_START, ("delivery.started", 12), ("delivery.started", 12)], 0, [12]),
            id="a second attempt names its issue once",
        ),
        pytest.param(
            _Lost([_START, ("delivery.started", None), ("delivery.started", 11)], 0, [11]),
            id="a delivery with no issue is not named",
        ),
        pytest.param(
            _Lost([("delivery.started", 11), _START, ("delivery.started", 12)], 1, [12]),
            id="a new start forgets the deliveries before it",
        ),
        *(
            pytest.param(
                _Lost([_START, ("delivery.started", 11), ("delivery.started", 12), (end, 11)], 0, [12]),
                id=f"{end} ends its delivery",
            )
            for end in ("delivery.finished", "pr.merged", "issue.closed")
        ),
    ],
)
def test_a_lost_loop_is_closed_with_the_same_record(tmp_path: Path, lost: _Lost) -> None:
    ids = _tell(tmp_path, lost.story)
    (end,) = LoopLog(FileLogStore(tmp_path), _PROJECT, clock=lambda: _NOW).recover()
    last = _BEGAN + timedelta(minutes=len(lost.story) - 1)
    written = end.to_dict()
    assert written.pop("event_id") not in ids
    assert written.pop("recorded_at") is not None
    assert written == {
        "schema": "dev-org.event.v1",
        "seq": len(lost.story) + 1,
        "event_type": "loop.stopped",
        "occurred_at": "2026-12-02T09:00:00Z",
        "project": _PROJECT,
        "issue": None,
        "attempt": None,
        "source": "dev-org",
        "claimed": [],
        "causation_id": None if lost.cause is None else ids[lost.cause],
        "payload": {
            "reason": "lost",
            "ran_s": None,
            "last_event_at": f"{last:%Y-%m-%dT%H:%M:%SZ}",
            "runs_on": lost.runs_on,
        },
        "ids": {"task": None, "attempt": None, "session": None},
        "word": "loop stopped",
        "text": "ended without a stop request",
        "details": [],
    }
    assert FileLogStore(tmp_path).read_all()[-1] == end


@pytest.mark.parametrize("story", [[], [_START, _STOP], [_START, _PAUSE, _STOP], [_PAUSE, _RESUME]])
def test_a_loop_that_wrote_its_end_gets_no_second(tmp_path: Path, story: list[_Event]) -> None:
    _tell(tmp_path, story)
    assert LoopLog(FileLogStore(tmp_path), _PROJECT, clock=lambda: _NOW).recover() == []
    assert len(FileLogStore(tmp_path).read_all()) == len(story)


@pytest.mark.parametrize(
    ("commits", "files", "additions", "deletions", "words"),
    [
        (None, None, None, None, "work unknown"),
        (None, None, None, 3, "-3"),
        (None, None, 9, None, "+9"),
        (None, None, 9, 3, "+9/-3"),
        (None, 5, None, None, "5 files"),
        (None, 5, None, 3, "5 files, -3"),
        (None, 5, 9, None, "5 files, +9"),
        (None, 5, 9, 3, "5 files, +9/-3"),
        (2, None, None, None, "2 commits"),
        (2, None, None, 3, "2 commits, -3"),
        (2, None, 9, None, "2 commits, +9"),
        (2, None, 9, 3, "2 commits, +9/-3"),
        (2, 5, None, None, "2 commits, 5 files"),
        (2, 5, None, 3, "2 commits, 5 files, -3"),
        (2, 5, 9, None, "2 commits, 5 files, +9"),
        (2, 5, 9, 3, "2 commits, 5 files, +9/-3"),
        (1, 1, 1, 1, "1 commit, 1 file, +1/-1"),
        (0, 0, 0, 0, "0 commits, 0 files, +0/-0"),
    ],
)
def test_each_known_and_unknown_size_reads_as_before(
    commits: int | None, files: int | None, additions: int | None, deletions: int | None, words: str
) -> None:
    diff = DeliveryDiff(files=files, additions=additions, deletions=deletions)
    assert delivery_work_line(DeliveryWork(commits=commits, diff=diff)) == words


@pytest.mark.parametrize(
    ("work", "words"),
    [(None, "work unknown"), (DeliveryWork(), "work unknown"), (DeliveryWork(commits=1), "1 commit")],
)
def test_a_delivery_with_no_measured_changes_reads_as_before(work: DeliveryWork | None, words: str) -> None:
    assert delivery_work_line(work) == words


@pytest.mark.parametrize("tail", ['{"seq": 2, "eve', "12"])
def test_only_an_unfinished_last_line_is_left_out(tmp_path: Path, tail: str) -> None:
    trace = tmp_path / "events.jsonl"
    _tell(tmp_path, [_START])
    good = trace.read_text(encoding="utf-8")
    trace.write_text(f"\n{good}{tail}", encoding="utf-8")
    store = FileLogStore(tmp_path)
    assert [record.event_type for record in store.read_all()] == ["loop.started"]
    assert store.torn_tail_dropped is True
    for broken in (f"{good}{tail}\n", f"{tail}\n{good}", f"{tail}\n{good.rstrip()}"):
        trace.write_text(broken, encoding="utf-8")
        with pytest.raises(LogError, match="holds a line that cannot be read"):
            FileLogStore(tmp_path).read_all()
