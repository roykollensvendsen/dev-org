"""The log keeps one order, and it only grows (LOG-R4, issue #6636).

Every view, the iteration report and the defect count read the log in the
order the store gives. These tests prove that order is one order, the same
on every read, that earlier events keep their place as the log grows, and
that the store offers no call that changes or removes an event it holds.
"""

from __future__ import annotations

import threading
from typing import TYPE_CHECKING

from dev_org.core.observe.log.log import FileLogStore, make_record

if TYPE_CHECKING:
    from pathlib import Path

    from dev_org.core.observe.log.log import LogRecord

EACH_WRITER = 25

# Every public name of the store. Each one either reads or adds, never rewrites:
# a new public name fails the test below until it is judged and listed here.
READS = {"place", "store_path", "kept_path", "torn_tail_dropped", "read_all", "kept_records"}
ADDS = {"append", "flush_kept"}


def _picked(writer: str, number: int) -> LogRecord:
    """One picked record whose title names its writer and its place in that writer's run."""
    title = f"{writer} {number}"
    payload = {"title": title, "priority": 1, "reason": "highest_priority"}
    return make_record("delivery.picked", "example/shop", payload, issue=11, text=title)


def _write_many(place: Path, writer: str, start: threading.Barrier) -> None:
    """Write one writer's events through its own store, after both writers are ready."""
    store = FileLogStore(place)
    start.wait()
    for number in range(EACH_WRITER):
        store.append(_picked(writer, number))


def _write_at_once(place: Path, writers: tuple[str, ...]) -> None:
    """Let every writer write at the same time, and wait until all are done."""
    start = threading.Barrier(len(writers))
    threads = [threading.Thread(target=_write_many, args=(place, name, start)) for name in writers]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()


def _titles(records: list[LogRecord]) -> list[object]:
    """The title of each record, in the order read."""
    return [record.payload["title"] for record in records]


def _titles_of(records: list[LogRecord], writer: str) -> list[object]:
    """The titles one writer wrote, in the order read."""
    return [title for title in _titles(records) if str(title).startswith(f"{writer} ")]


def test_two_writers_at_once_read_back_in_one_order_the_same_every_time(tmp_path: Path) -> None:
    """Two writers at once give one numbered order, and every read gives that order."""
    _write_at_once(tmp_path, ("left", "right"))
    first = FileLogStore(tmp_path).read_all()
    assert [record.seq for record in first] == list(range(1, 2 * EACH_WRITER + 1))
    for writer in ("left", "right"):
        assert _titles_of(first, writer) == [f"{writer} {number}" for number in range(EACH_WRITER)]
    for _ in range(3):
        again = FileLogStore(tmp_path).read_all()
        assert [record.to_dict() for record in again] == [record.to_dict() for record in first]


def test_earlier_events_stay_unchanged_and_ahead_of_new_ones(tmp_path: Path) -> None:
    """Adding events leaves every earlier event as it was, in its place, first."""
    store = FileLogStore(tmp_path)
    for number in range(5):
        store.append(_picked("early", number))
    before = [record.to_dict() for record in store.read_all()]
    raw_before = store.store_path.read_bytes()
    for number in range(5):
        store.append(_picked("late", number))
    after = store.read_all()
    assert [record.to_dict() for record in after[: len(before)]] == before
    assert _titles(after[len(before) :]) == [f"late {number}" for number in range(5)]
    assert store.store_path.read_bytes().startswith(raw_before)


def _public_names() -> set[str]:
    """Every public name the store offers its callers."""
    return {name for name in dir(FileLogStore(".")) if not name.startswith("_")}


def test_the_store_offers_no_call_that_changes_or_removes_an_event(tmp_path: Path) -> None:
    """The store's public operations only read or add; none rewrites or removes."""
    assert _public_names() == READS | ADDS
    store = FileLogStore(tmp_path)
    store.append(_picked("kept", 0))
    before = store.store_path.read_bytes()
    assert store.flush_kept() == 0  # emptying the kept file never touches the store
    assert store.store_path.read_bytes() == before
