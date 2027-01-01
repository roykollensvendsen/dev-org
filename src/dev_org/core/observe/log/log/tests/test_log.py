"""The log store, the one record shape, and the printed page (t-GH-388, t-GH-390, t-GH-391).

These tests prove the slices of the log surface. The store slice
(LOG-R2, R3, R4, R9, R22): every event reaches one store as a
``dev-org.event.v1`` record, the store numbers each event as it arrives
and reads oldest first, a name outside the closed catalogue cannot be
written while programs accept unknown fields, events and codes when
reading, and a writer running under a test refuses the operator's place
while a test sets a place of its own. The page slice (LOG-R10 to R15):
each event is one line of at most 80 columns in four columns, the narrow
form fits 40, every view opens with two lines, the word column holds only
the catalogue's words, and no text is lost to the width. The interaction
slice (LOG-R8, R16 to R21, R23): the step durations, the folds, the
200-event limit, the ``--since``/``--until`` forms, ``--follow``,
``--json``, the ``used:`` report, and the unreadable-store failure.
"""

from __future__ import annotations

import dataclasses
import importlib.util
import json
import pathlib
import re
import sys
from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal

import pytest

from dev_org import cli
from dev_org.core.board.loop.board_loop import BoardLoop
from dev_org.core.observe.log import log as log_core
from dev_org.core.observe.log.log import (
    LOG_DIR_ENV,
    FileLogStore,
    InvalidRecordError,
    LogError,
    LogRecord,
    LoopLog,
    OperatorLogWriteRefusedError,
    UnknownEventError,
    format_duration,
    format_money,
    format_tokens,
    journal_session_usage,
    make_record,
    operator_place,
    usage_line,
    used_line,
    validate_record,
    word_for,
)
from dev_org.core.observe.log.log_catalogue import EVENT_CATALOGUE
from dev_org.core.observe.views.views import log_view
from dev_org.entries.commands import log as log_cmd
from dev_org.entries.commands.log import log_follow
from dev_org.entries.commands.log.log_follow import FollowSettings, Window
from dev_org.model.board.board import BoardIssue
from dev_org.service.journal.sinks.records import log_store

ROOT = pathlib.Path(__file__).resolve().parents[7]

#: The command's seams a test drives: the time reader and the follow loops.
parse_time = log_cmd._parse_time  # noqa: SLF001
parse_form = log_cmd._parse_form  # noqa: SLF001
follow_view = log_follow.follow_view
follow_json = log_follow.follow_json


def _spec_pages():
    """The page reader, loaded by path: scripts/ is not a package."""
    name = "spec_pages"
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts/spec_pages.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def _picked(*, title="The cart total includes shipping", **overrides):
    """One picked record, as the loop writes it."""
    return make_record(
        "delivery.picked",
        "example/shop",
        {"title": title, "priority": 1, "reason": "highest_priority"},
        issue=11,
        text=title,
        **overrides,
    )


def _merged(**overrides):
    """One merged record for pull request 21."""
    return make_record(
        "pr.merged",
        "example/shop",
        {
            "pr": 21,
            "merge_commit": "8c1d2e74a90b3f6d5e21c07f9ab4d3e8f6a1b2c0",
            "by": "dev-org",
            "rule": "green_complete_unprotected",
            "approved_by": "no approval needed",
        },
        issue=11,
        attempt=1,
        text="PR #21 by dev-org",
        details=["rule: checks green, complete, not protected"],
        **overrides,
    )


def _finished(outcome, *, criteria=None):
    """One finished attempt record, with criteria only when given.

    ``used`` is the engine's own report, so it is named in ``claimed``;
    ``criteria`` is only carried by a partial finish, and is claimed too.
    """
    payload = {
        "outcome": outcome,
        "reason": "out_of_time",
        "duration_s": 60,
        "used": {"engine_s": 50, "tokens": 100, "money": None},
        "kept": None,
        "next": None,
    }
    claimed = ["used"]
    if criteria is not None:
        payload["criteria"] = criteria
        claimed.append("criteria")
    return make_record("delivery.finished", "example/shop", payload, issue=11, attempt=1, claimed=claimed)


class Clock:
    """A clock a test moves by hand, so the 10-minute rules need no waiting."""

    def __init__(self, now: datetime) -> None:
        """Start at one moment."""
        self.now = now

    def __call__(self) -> datetime:
        """The current moment."""
        return self.now

    def advance(self, seconds: int) -> None:
        """Move the clock forward."""
        self.now += timedelta(seconds=seconds)


def _loop_log(tmp_path):
    """A loop writer over its own store, with a clock at 08:00 UTC."""
    clock = Clock(datetime(2026, 12, 2, 8, 0, tzinfo=UTC))
    return LoopLog(FileLogStore(tmp_path), "example/shop", clock=clock), clock


def test_the_store_numbers_each_event_as_it_arrives_and_reads_oldest_first(tmp_path) -> None:
    """Seq grows by arrival, and reads are oldest first even if times fall back (LOG-R4)."""
    store = FileLogStore(tmp_path)
    first = store.append(_picked(occurred_at="2026-12-02T08:00:05Z"))
    earlier_clock = store.append(_merged(occurred_at="2026-12-02T07:59:00Z"))
    assert (first.seq, earlier_clock.seq) == (1, 2)
    assert first.recorded_at is not None
    read = store.read_all()
    assert [record.event_type for record in read] == [
        "delivery.picked",
        "pr.merged",
    ]  # seq order, not clock order
    reopened = FileLogStore(tmp_path)
    assert [record.seq for record in reopened.read_all()] == [1, 2]  # numbering survives a reopen


def test_a_record_carries_every_field_of_the_page_table(tmp_path) -> None:
    """A stored record is one dev-org.event.v1 object with every field (LOG-R2)."""
    stored = FileLogStore(tmp_path).append(_merged())
    data = stored.to_dict()
    assert list(data) == [
        "schema",
        "seq",
        "event_id",
        "event_type",
        "occurred_at",
        "recorded_at",
        "project",
        "issue",
        "attempt",
        "source",
        "claimed",
        "causation_id",
        "payload",
        "ids",
        "word",
        "text",
        "details",
    ]
    assert data["schema"] == "dev-org.event.v1"
    assert re.fullmatch(r"ev-[0-9a-f]{12}", data["event_id"])
    assert data["payload"]["merge_commit"] == "8c1d2e74a90b3f6d5e21c07f9ab4d3e8f6a1b2c0"
    assert data["ids"]["task"] == "t-GH-11"
    line = (tmp_path / "events.jsonl").read_text(encoding="utf-8").strip()
    assert json.loads(line) == data  # the store file holds the same object


def _page_catalogue():
    """The catalogue table read straight off the page, in listed order."""
    lines = (ROOT / "spec" / "surfaces" / "log.md").read_text(encoding="utf-8").splitlines()
    start = next(i for i, line in enumerate(lines) if line.startswith("| Event | Word | Basis |"))
    row = re.compile(r"^\| `([^`]+)` \| ([^|]+) \| [^|]+ \| ([^|]+) \|")
    code = re.compile(r"`([^`]+)`")
    catalogue = {}
    for line in lines[start + 2 :]:
        match = row.match(line)
        if match is None:
            if catalogue:
                break
            continue
        name, words_cell, required_cell = match.groups()
        main, separator, conditional_cell = required_cell.partition(" and for ")
        conditional = {}
        if separator:
            tokens = code.findall(conditional_cell)
            conditional[tokens[0]] = tokens[1:]
        catalogue[name] = {
            "words": code.findall(words_cell),
            "required_payload": code.findall(main),
            "conditional_payload": conditional,
        }
    return catalogue


#: An event name is `<area>.<what happened>`, in lower case (LOG-R3).
EVENT_NAME = re.compile(r"[a-z]+(?:_[a-z]+)*\.[a-z]+(?:_[a-z]+)*")


def _page_not_built():
    """The page's table of events wanted and not built yet: name -> the fields it lists.

    A row whose event is already in the first table names only the fields
    it adds to that event (LOG-R3).
    """
    lines = (ROOT / "spec" / "surfaces" / "log.md").read_text(encoding="utf-8").splitlines()
    start = next(i for i, line in enumerate(lines) if line.startswith("| Not built yet | Word | Basis |"))
    row = re.compile(r"^\| `([^`]+)` \| [^|]+ \| [^|]+ \| ([^|]+) \|")
    code = re.compile(r"`([^`]+)`")
    rows: dict[str, list[str]] = {}
    for line in lines[start + 2 :]:
        match = row.match(line)
        if match is None:
            break
        name, fields_cell = match.groups()
        rows[name] = code.findall(fields_cell)
    return rows


def _provisional_events() -> frozenset[str]:
    """The events the code marks provisional, by naming them in `PROVISIONAL_EVENTS` of the log module.

    None is marked today; the mark is how code may add an event before the
    page lists it (LOG-R3).
    """
    return frozenset(getattr(log_core, "PROVISIONAL_EVENTS", ()))


def _catalogue_faults(page, not_built, code, provisional) -> list[str]:
    """Every way the code's events and the page's two tables disagree (LOG-R3).

    `page` is the first table, `not_built` the second, `code` the generated
    catalogue the writer reads, and `provisional` the events the code marks
    provisional.
    """
    faults = []
    if page != code:
        drift = sorted(set(page) ^ set(code)) or sorted(n for n in page if page[n] != code.get(n))
        faults.append(f"the first table and the code disagree on {drift}")
    unlisted = sorted((set(code) | provisional) - set(page) - provisional)
    faults.extend(f"{name} is written by the code, but neither listed nor provisional" for name in unlisted)
    for name, fields in not_built.items():
        if name in page:
            built = set(code.get(name, {}).get("required_payload", ()))
            faults.extend(f"{name} `{f}` is built: move it to the first table" for f in fields if f in built)
        elif name in code or name in provisional:
            faults.append(f"{name} is written by the code: move its row to the first table")
    faults.extend(
        f"{name} is listed, so it is no longer provisional" for name in sorted(provisional & set(page))
    )
    names = sorted({*page, *not_built, *provisional})
    faults.extend(
        f"{n} is not of the form <area>.<what happened>" for n in names if not EVENT_NAME.fullmatch(n)
    )
    return faults


def test_the_catalogue_on_the_page_and_the_generated_file_agree() -> None:
    """Every event in code is listed or provisional, and the lists match the code (LOG-R3)."""
    page = _page_catalogue()
    assert len(page) == 34
    assert page == EVENT_CATALOGUE  # neither side may drift from the other
    not_built = _page_not_built()
    assert not_built, "the page names the events wanted and not built yet"
    code = dict(EVENT_CATALOGUE)
    assert set(log_core.EVENT_TYPES) == set(code)  # the writer accepts exactly the catalogue
    assert _catalogue_faults(page, not_built, code, _provisional_events()) == []


def test_the_catalogue_check_fails_for_an_event_neither_listed_nor_provisional() -> None:
    """A name the code writes off the list fails, unless the code marks it provisional (LOG-R3)."""
    page = _page_catalogue()
    not_built = _page_not_built()
    extra = {"words": ["handed over"], "required_payload": [], "conditional_payload": {}}
    code = {**EVENT_CATALOGUE, "task.handover": extra}
    faults = _catalogue_faults(page, not_built, code, frozenset())
    assert any(
        "task.handover is written by the code, but neither listed nor provisional" in f for f in faults
    )
    # Marked provisional, the same name is allowed beside the list.
    assert _catalogue_faults(page, not_built, dict(EVENT_CATALOGUE), frozenset({"task.handover"})) == []
    # A wanted event the code starts writing must move to the first table.
    code = {**EVENT_CATALOGUE, "loop.parked": extra}
    faults = _catalogue_faults(page, not_built, code, frozenset())
    assert any("loop.parked is written by the code: move its row" in f for f in faults)
    # A provisional name must still have the form of a name.
    faults = _catalogue_faults(page, not_built, dict(EVENT_CATALOGUE), frozenset({"Handover"}))
    assert any("Handover is not of the form" in f for f in faults)


def test_a_name_outside_the_catalogue_cannot_be_written(tmp_path) -> None:
    """A writer cannot build or store an event that is not in the list (LOG-R3)."""
    with pytest.raises(UnknownEventError, match=r"task\.handover"):
        make_record("task.handover", "example/shop", {})
    foreign = LogRecord.from_dict(
        {
            "schema": "dev-org.event.v1",
            "event_id": "ev-0123456789ab",
            "event_type": "task.handover",
            "occurred_at": "2026-12-02T08:00:05Z",
            "project": "example/shop",
            "payload": {},
        }
    )
    with pytest.raises(UnknownEventError):
        FileLogStore(tmp_path).append(foreign)  # the store gate refuses it too
    assert FileLogStore(tmp_path).read_all() == []  # nothing reached the store


def test_a_reader_accepts_unknown_fields_events_and_codes() -> None:
    """Programs accept what they do not know, and never drop the record (LOG-R22)."""
    record = LogRecord.from_dict(
        {
            "schema": "dev-org.event.v1",
            "seq": 9,
            "event_id": "ev-0123456789ab",
            "event_type": "task.handover",
            "occurred_at": "2026-12-02T08:00:05Z",
            "recorded_at": "2026-12-02T08:00:06Z",
            "project": "example/shop",
            "issue": 11,
            "payload": {"reason": "some_future_code", "brand_new_field": 1},
            "word": "",
            "text": "",
            "future_field": {"kept": True},
        }
    )
    assert record.word == "unknown event"  # LOG-R3's reader wording
    assert record.text == "task.handover"
    assert record.payload["reason"] == "some_future_code"
    round_trip = record.to_dict()
    assert round_trip["future_field"] == {"kept": True}  # unknown fields written back
    assert round_trip["payload"]["brand_new_field"] == 1


def test_an_unknown_payload_field_cannot_be_written() -> None:
    """The writer is closed where the reader is open: unknown payloads are refused."""
    payload = {"title": "T", "priority": 1, "reason": "highest_priority", "surprise": True}
    with pytest.raises(InvalidRecordError, match="surprise"):
        make_record("delivery.picked", "example/shop", payload, issue=11)


def test_required_payload_fields_must_be_present_but_may_be_null() -> None:
    """A missing field is refused; an unlearned field is present as null (LOG-R2)."""
    with pytest.raises(InvalidRecordError, match="title"):
        make_record(
            "delivery.picked", "example/shop", {"priority": 1, "reason": "highest_priority"}, issue=11
        )
    record = make_record(
        "delivery.picked",
        "example/shop",
        {"title": None, "priority": 1, "reason": "highest_priority"},
        issue=11,
    )
    assert record.payload["title"] is None  # never left out, never 0


def test_criteria_is_required_only_for_a_partial_finish() -> None:
    """The catalogue's one conditional payload field follows the outcome (LOG-R3)."""
    with pytest.raises(InvalidRecordError, match="criteria"):
        _finished("partial")
    assert _finished("partial", criteria={"met": 2, "of": 4}).payload["criteria"] == {"met": 2, "of": 4}
    assert "criteria" not in _finished("failed").payload
    with pytest.raises(InvalidRecordError, match="criteria"):
        _finished("failed", criteria={"met": 2, "of": 4})  # carried only by a partial finish


def test_payload_types_are_checked_against_the_page_table() -> None:
    """Counts are integers, commits are 40 hex digits, times are UTC (the type table)."""
    with pytest.raises(InvalidRecordError, match="merge_commit"):
        make_record(
            "pr.merged",
            "example/shop",
            {
                "pr": 21,
                "merge_commit": "abc",
                "by": "dev-org",
                "rule": "green_complete_unprotected",
                "approved_by": None,
            },
            issue=11,
        )
    with pytest.raises(InvalidRecordError, match="interval_s"):
        make_record(
            "loop.started",
            "example/shop",
            {
                "version": "1.0.0",
                "interval_s": "60",
                "running_at_once": 2,
                "attempt_minutes": 30,
                "attempts": 3,
                "started_by": "dev-org",
            },
        )
    with pytest.raises(InvalidRecordError, match="ends_by"):
        make_record(
            "delivery.started",
            "example/shop",
            {
                "engine": "opencode",
                "model": "deepseek-v4-flash",
                "node": "local",
                "branch": "devorg/11-cart-total-shipping",
                "of": 3,
                "failures": 0,
                "ends_by": "tomorrow",
                "kept": None,
                "engine_session": None,
            },
            issue=11,
            attempt=1,
        )


def test_the_words_follow_the_outcome_of_the_event() -> None:
    """Multi-word events take their word from the payload outcome (LOG-R14 catalogue)."""
    assert word_for("checks.local", {"outcome": "failed"}) == "CHECKS FAILED"
    assert word_for("checks.local", {"outcome": "passed"}) == "checks passed"
    assert word_for("delivery.finished", {"outcome": "stopped"}) == "stopped"
    assert word_for("delivery.finished", {"outcome": "partial"}) == "PARTIAL"
    assert word_for("no.such.event", {}) == "unknown event"


def test_the_record_examples_on_the_page_are_valid_records() -> None:
    """LOG-E17 and LOG-E18 records check against the field table and catalogue (LOG-R2)."""
    reader = _spec_pages()
    merged = json.loads(reader.example("LOG-E17"))
    record = LogRecord.from_dict(merged)
    validate_record(record)
    assert record.to_dict() == merged  # field for field, as the page shows it
    for line in reader.example("LOG-E18").splitlines():
        validate_record(LogRecord.from_dict(json.loads(line)))


def test_kept_events_are_written_in_order_when_the_store_answers(tmp_path) -> None:
    """While the store cannot be written, events are kept; then flushed in order (LOG-R2)."""
    place = tmp_path / "log"
    place.mkdir()
    store_dir = place / "events.jsonl"
    store_dir.mkdir()  # a directory where the store file belongs: unwritable as a file
    store = FileLogStore(place)
    first = store.append(_picked())
    second = store.append(_merged())
    assert (first.seq, second.seq) == (None, None)  # kept: numbered only when stored
    assert [record.event_type for record in store.kept_records()] == ["delivery.picked", "pr.merged"]
    store_dir.rmdir()
    assert store.flush_kept() == 2
    assert [record.seq for record in store.read_all()] == [1, 2]
    assert store.kept_records() == []
    assert (place / "kept.jsonl").read_text(encoding="utf-8") == ""  # emptied, in order written


def test_a_writer_under_a_test_refuses_the_operators_place(monkeypatch) -> None:
    """The LOG-E6 refusal, word for word, and no address in it (LOG-R9)."""
    monkeypatch.delenv(LOG_DIR_ENV, raising=False)
    with pytest.raises(OperatorLogWriteRefusedError) as caught:
        FileLogStore().append(_picked())
    assert str(caught.value) == _spec_pages().example("LOG-E6")
    assert str(operator_place()) not in str(caught.value)


def test_a_writer_under_a_test_refuses_an_explicit_operator_setting(monkeypatch) -> None:
    """Naming the operator's folder through the setting is refused the same way (LOG-R9)."""
    monkeypatch.setenv(LOG_DIR_ENV, str(operator_place()))
    with pytest.raises(OperatorLogWriteRefusedError):
        FileLogStore().append(_picked())


def test_a_test_sets_a_place_of_its_own(tmp_path, monkeypatch) -> None:
    """Through the one setting and through the constructor, a test writes freely (LOG-R9)."""
    monkeypatch.setenv(LOG_DIR_ENV, str(tmp_path / "from-setting"))
    from_setting = FileLogStore()
    assert from_setting.append(_picked()).seq == 1
    own = FileLogStore(tmp_path / "own")
    assert own.append(_picked()).seq == 1
    assert (tmp_path / "from-setting" / "events.jsonl").is_file()


def test_outside_a_test_the_operators_place_may_be_written(tmp_path, monkeypatch) -> None:
    """The refusal is for tests at the operator's place, never for the operator."""
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.delenv(LOG_DIR_ENV, raising=False)
    store = FileLogStore(under_test=False)
    assert store.place == operator_place()
    assert store.append(_picked()).seq == 1
    assert store.store_path.is_file()


def test_no_refusal_prints_the_store_address(tmp_path) -> None:
    """No message from the writer names where the store lives (LOG-R9)."""
    store = FileLogStore(tmp_path)
    messages = []
    with pytest.raises(UnknownEventError) as unknown:
        make_record("task.handover", "example/shop", {})
    messages.append(str(unknown.value))
    with pytest.raises(InvalidRecordError) as invalid:
        make_record("delivery.picked", "example/shop", {"priority": 1, "reason": "x"}, issue=11)
    messages.append(str(invalid.value))
    with pytest.raises(InvalidRecordError) as closed:
        store.append(LogRecord.from_dict({"event_type": "delivery.picked", "payload": {"title": "T"}}))
    messages.append(str(closed.value))
    for message in messages:
        assert str(tmp_path) not in message
        assert "events.jsonl" not in message


def test_the_service_factory_reads_the_one_setting(tmp_path, monkeypatch) -> None:
    """The composition root chooses the store from the one setting (ADR-DEV-013)."""
    monkeypatch.setenv(LOG_DIR_ENV, str(tmp_path / "service-log"))
    store = log_store()
    assert store.place == tmp_path / "service-log"
    assert store.append(_picked()).seq == 1
    assert log_store(tmp_path / "elsewhere").place == tmp_path / "elsewhere"


# -- the log survives a torn write: atomic append, a torn tail is skipped (LOG-R32)


def test_a_writer_appends_each_line_in_one_write(tmp_path, monkeypatch) -> None:
    """A record lands as one whole write, so a kill cannot tear a line (LOG-R32, AC1)."""
    writes: list[bytes] = []
    original_write = log_core.store.os.write

    def _spy(fd, chunk) -> int:  # type: ignore[no-untyped-def]
        writes.append(bytes(chunk))
        return original_write(fd, chunk)

    monkeypatch.setattr(log_core.store.os, "write", _spy)
    store = FileLogStore(tmp_path)
    store.append(_picked())
    store.append(_merged())
    # One whole line per append; a kill between two calls never tears a line.
    assert len(writes) == 2
    assert all(chunk.endswith(b"\n") for chunk in writes)
    for chunk in writes:
        json.loads(chunk.decode("utf-8"))


def test_a_reader_skips_a_torn_tail_and_reads_the_rest(tmp_path) -> None:
    """A final line a kill tore (no trailing newline) is skipped, the rest read (LOG-R32, AC2)."""
    store = FileLogStore(tmp_path)
    store.append(_picked())
    store.append(_merged())
    store_path = tmp_path / "events.jsonl"
    # A kill left a torn last line: a partial record with no trailing newline.
    store_path.write_bytes(store_path.read_bytes() + b'{"seq": 3, "event_ty')
    fresh = FileLogStore(tmp_path)
    records = fresh.read_all()
    assert [record.event_type for record in records] == ["delivery.picked", "pr.merged"]
    assert fresh.torn_tail_dropped is True
    # The reader only skips it, never removes it (LOG-R4: history is not cut).
    assert store_path.read_bytes().endswith(b'{"seq": 3, "event_ty')


def test_a_corrupt_line_in_the_middle_is_still_an_error(tmp_path) -> None:
    """Only a torn tail is skipped; a finished line that is corrupt stays an error (LOG-R8)."""
    store_path = tmp_path / "events.jsonl"
    store_path.write_text(f"{_picked().to_json_line()}\ngarbage{{\n", encoding="utf-8")
    with pytest.raises(LogError):
        FileLogStore(tmp_path).read_all()


def test_a_writer_heals_a_torn_tail_so_the_trace_ends_with_a_whole_line(tmp_path) -> None:
    """The next append drops the fragment a kill left; the trace ends whole (LOG-R32, AC1)."""
    store = FileLogStore(tmp_path)
    store.append(_picked())
    store_path = tmp_path / "events.jsonl"
    store_path.write_bytes(store_path.read_bytes() + b'{"seq": 2, "event_ty')
    reader = FileLogStore(tmp_path)
    assert [record.event_type for record in reader.read_all()] == ["delivery.picked"]
    assert reader.torn_tail_dropped is True

    merged = store.append(_merged())
    assert merged.seq == 2  # numbered after the last good line
    lines = store_path.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 2
    for line in lines:
        json.loads(line)  # every line reads: the torn fragment is gone
    assert [record.event_type for record in store.read_all()] == ["delivery.picked", "pr.merged"]


def test_log_warns_once_when_the_trace_ends_in_a_torn_line(tmp_path, monkeypatch, capsys) -> None:
    """``dev-org log`` warns once and still renders the page (LOG-R32, AC2)."""
    monkeypatch.setenv(LOG_DIR_ENV, str(tmp_path))
    store = FileLogStore(tmp_path)
    store.append(_picked())
    store_path = tmp_path / "events.jsonl"
    store_path.write_bytes(store_path.read_bytes() + b'{"seq": 2, "event_ty')

    assert cli.main(["log"]) == 0
    captured = capsys.readouterr()
    assert "0 need you" in captured.out  # the page still renders
    assert captured.err.count("warning:") == 1
    assert "the log ends with a line that cannot be read" in captured.err


def test_a_loop_starts_and_journals_on_a_trace_with_a_torn_tail(tmp_path) -> None:
    """A dead loop's torn tail does not stop the next round; the loop journals (LOG-R32, AC3)."""
    log, clock = _loop_log(tmp_path)
    log.started(interval_s=60, running_at_once=1)
    store_path = tmp_path / "events.jsonl"
    # The 2026-12-05 symptom: the kill left a torn last line after the start.
    store_path.write_bytes(store_path.read_bytes() + b'{"seq": 2, "event_t')
    clock.advance(15 * 60)

    next_log = LoopLog(FileLogStore(tmp_path), "example/shop", clock=clock)
    recovered = next_log.recover()
    assert [record.event_type for record in recovered] == ["loop.stopped"]
    assert recovered[0].payload["reason"] == "lost"

    unready = BoardIssue(external_id="5", title="waiting", body="## Expected files\n- src/x.py\n")
    loop = BoardLoop(fetch=lambda: [unready], deliver=lambda _issue: None, log=next_log)
    assert loop.run(max_cycles=1, sleep=lambda _seconds: None, interval_s=60) == 0

    events = [record.event_type for record in next_log.store.read_all()]
    assert events == ["loop.started", "loop.stopped", "loop.started", "loop.idle", "loop.stopped"]
    # The trace is whole again: every line reads, and no torn tail is left.
    assert next_log.store.torn_tail_dropped is False
    for line in store_path.read_text(encoding="utf-8").splitlines():
        json.loads(line)


# -- the loop's writer: starts end, silence is an event, only what is known --


def test_every_loop_start_gets_its_end_even_after_a_loss(tmp_path) -> None:
    """A start left open by a dead loop is ended by the next one (LOG-R5)."""
    log, clock = _loop_log(tmp_path)
    start = log.started(interval_s=60, running_at_once=1)
    assert log.open_start is start
    clock.advance(15 * 60)  # the process died without writing its end

    next_log = LoopLog(FileLogStore(tmp_path), "example/shop", clock=clock)
    recovered = next_log.recover()

    assert [record.event_type for record in recovered] == ["loop.stopped"]
    lost = recovered[0]
    assert lost.payload["reason"] == "lost"
    assert lost.causation_id == start.event_id  # the end names its start
    assert lost.payload["last_event_at"] == start.occurred_at
    assert next_log.open_start is None

    restarted = next_log.started(interval_s=60, running_at_once=1, recovered=True)
    stopped = next_log.stopped(reason="operator")
    assert stopped.causation_id == restarted.event_id
    assert next_log.open_start is None
    assert [record.event_type for record in FileLogStore(tmp_path).read_all()] == [
        "loop.started",
        "loop.stopped",
        "loop.started",
        "loop.stopped",
    ]


def test_loop_stopped_closes_an_open_pause(tmp_path) -> None:
    """LOOP PAUSED ends at loop stopped, with no resumed line after it (LOG-R5)."""
    log, clock = _loop_log(tmp_path)
    start = log.started(interval_s=60, running_at_once=1)
    pause = log.paused(reason="no_credit", resumes="dev-org start")
    assert pause is not None
    assert log.paused(reason="no_credit") is None  # one pause, not a stream
    clock.advance(60)

    stopped = log.stopped(reason="operator")

    assert log.open_pause is None
    assert log.resumed() is None  # nothing is left open to resume
    assert stopped.causation_id == start.event_id  # never the pause it closes
    assert [record.event_type for record in log.store.read_all()] == [
        "loop.started",
        "loop.paused",
        "loop.stopped",
    ]


def test_loop_resumed_closes_the_pause_and_says_how_long(tmp_path) -> None:
    """The one end of a pause is loop resumed, and it names the pause (LOG-R5)."""
    log, clock = _loop_log(tmp_path)
    log.started(interval_s=60, running_at_once=1)
    pause = log.paused(reason="no_credit", resumes="dev-org start")
    assert pause is not None
    clock.advance(410)

    resumed = log.resumed(by="operator")

    assert resumed is not None
    assert resumed.causation_id == pause.event_id
    assert resumed.payload["paused_s"] == 410
    assert log.open_pause is None
    assert log.resumed() is None  # a closed pause is never resumed twice


def test_an_attempts_end_closes_its_open_quiet(tmp_path) -> None:
    """One QUIET per silence, and the attempt's end closes it (LOG-R5, LOG-R7)."""
    log, clock = _loop_log(tmp_path)
    last_sign = clock()
    log.attempt_running(issue=13, attempt=1)
    assert log.quiet(attempt=1, last_sign_at=last_sign, engine_alive=True, ends_by=None) is None

    clock.advance(600)
    quiet = log.quiet(attempt=1, last_sign_at=last_sign, engine_alive=True, ends_by=None)
    assert quiet is not None
    assert quiet.payload["silent_s"] == 600
    assert quiet.payload["engine_alive"] is True
    assert log.quiet(attempt=1, last_sign_at=last_sign, engine_alive=True, ends_by=None) is None

    closed = log.attempt_ended(attempt=1, end_id="ev-0123456789ab")
    assert closed is quiet
    assert log.open_quiets == {}
    assert log.quiet(attempt=1, last_sign_at=last_sign, engine_alive=True, ends_by=None) is None

    log.attempt_running(issue=14, attempt=2)
    second_sign = clock()
    clock.advance(600)
    second = log.quiet(attempt=2, last_sign_at=second_sign, engine_alive=False, ends_by=None)
    assert second is not None
    with pytest.raises(InvalidRecordError, match="QUIET"):
        log.attempt_ended(attempt=2, end_id=second.event_id)
    assert log.open_quiets[2] is second  # the refusal changed nothing


def test_idle_is_written_at_the_first_silent_look_when_it_changes_and_every_ten_minutes(
    tmp_path,
) -> None:
    """The three idle triggers, and repeat only for the 10-minute one (LOG-R7)."""
    log, clock = _loop_log(tmp_path)
    first = log.idle(reason="nothing_ready")
    assert first is not None
    assert first.payload["repeat"] is False
    assert first.payload["waiting"] == []

    clock.advance(60)
    assert log.idle(reason="nothing_ready") is None  # same reason, log not silent

    changed = log.idle(reason="nothing_ready", running=[13])
    assert changed is not None  # the words changed: no other issue is ready
    assert changed.payload["repeat"] is False
    assert changed.payload["running"] == [13]

    clock.advance(600)
    repeated = log.idle(reason="nothing_ready", running=[13])
    assert repeated is not None  # nothing has reached the log for ten minutes
    assert repeated.payload["repeat"] is True

    clock.advance(60)
    assert log.idle(reason="nothing_ready", running=[13]) is None


def test_idle_repeats_only_when_the_whole_log_has_been_silent(tmp_path) -> None:
    """Another writer's event counts: the repeat is about the log (LOG-R7)."""
    log, clock = _loop_log(tmp_path)
    log.idle(reason="nothing_ready")
    clock.advance(590)
    log.store.append(_picked(occurred_at=clock()))  # a delivery reaches the same store
    clock.advance(10)  # 600s since the idle, but 10s since the delivery event
    assert log.idle(reason="nothing_ready") is None
    clock.advance(590)
    repeated = log.idle(reason="nothing_ready")
    assert repeated is not None
    assert repeated.payload["repeat"] is True


def test_idle_says_which_files_are_shared(tmp_path) -> None:
    """A files-overlap idle names the waiting issues and what holds them (LOG-R7)."""
    log, _ = _loop_log(tmp_path)
    record = log.idle(reason="files_overlap", waiting=[12, 13], held_by=[11], running=[11])
    assert record is not None
    assert record.text == "#12 and #13 wait: they share files with #11"
    assert record.payload["held_by"] == [11]


def test_a_checked_word_is_never_the_engines_claim() -> None:
    """committed, merged and closed are dev-org's own facts; engine words are claimed (LOG-R6)."""
    committed = {
        "commit": "8c1d2e74a90b3f6d5e21c07f9ab4d3e8f6a1b2c0",
        "subject": "feat: Add shipping",
        "files_changed": 3,
        "by": "dev-org",
    }
    with pytest.raises(InvalidRecordError, match="source"):
        make_record("work.committed", "example/shop", committed, issue=11, source="engine")
    with pytest.raises(InvalidRecordError, match="claimed"):
        make_record("work.committed", "example/shop", committed, issue=11, claimed=("subject",))
    assert make_record("work.committed", "example/shop", committed, issue=11).claimed == ()

    edited = make_record(
        "work.edited",
        "example/shop",
        {"files": ["shop/cart.py"]},
        issue=11,
        source="engine",
        claimed=("files",),
    )
    assert edited.claimed == ("files",)
    with pytest.raises(InvalidRecordError, match="claimed"):
        make_record("work.edited", "example/shop", {"files": ["shop/cart.py"]}, issue=11, source="engine")

    ended = {
        "duration_s": 60,
        "stop_reason": "finished",
        "ended_by": "engine",
        "commits": 1,
        "used": {"engine_s": 50, "tokens": 100, "money": None},
    }
    with pytest.raises(InvalidRecordError, match="used"):
        make_record("session.ended", "example/shop", ended, issue=11, attempt=1)
    assert make_record(
        "session.ended", "example/shop", ended, issue=11, attempt=1, claimed=("used",)
    ).claimed == ("used",)


def test_the_board_loop_writes_its_start_idle_and_end(tmp_path) -> None:
    """A loop with a writer opens and closes its start, and says why it is idle (LOG-R5, R7)."""
    log, _ = _loop_log(tmp_path)
    unready = BoardIssue(external_id="5", title="waiting", body="## Expected files\n- src/x.py\n")
    loop = BoardLoop(fetch=lambda: [unready], deliver=lambda _issue: None, log=log)

    assert loop.run(max_cycles=1, sleep=lambda _seconds: None, interval_s=60) == 0

    records = log.store.read_all()
    assert [record.event_type for record in records] == ["loop.started", "loop.idle", "loop.stopped"]
    assert records[1].payload["reason"] == "nothing_ready"
    assert records[1].payload["waiting"] == [5]
    assert records[2].causation_id == records[0].event_id


def test_the_board_loop_writes_no_idle_when_it_starts_something(tmp_path) -> None:
    """A look that starts a delivery is not silence; the start still ends (LOG-R5, R7)."""
    log, _ = _loop_log(tmp_path)
    ready = BoardIssue(
        external_id="6",
        title="clear",
        labels=frozenset({"ready", "type:delivery", "prio:2"}),
        body=(
            "## Why\n\nNeeded.\n\n## Acceptance criteria\n\n- [ ] One.\n- [ ] Two.\n\n"
            "## Expected files\n\n- src/y.py\n\n## Depends on\n\n- nothing\n"
        ),
    )
    loop = BoardLoop(fetch=lambda: [ready], deliver=lambda _issue: None, log=log)

    assert loop.run(max_cycles=1, sleep=lambda _seconds: None, interval_s=60) == 1

    assert [record.event_type for record in log.store.read_all()] == ["loop.started", "loop.stopped"]


def test_no_end_is_written_for_a_start_that_never_was(tmp_path) -> None:
    """A writer cannot show something finished that it never started (LOG-R5)."""
    log, _ = _loop_log(tmp_path)
    with pytest.raises(LogError, match="no loop start"):
        log.stopped(reason="operator")


# -- the printed page: one event, one line, four columns, at any width --

#: The zone of the reference story: the pages are read at 09:31 CET.
CET = timezone(timedelta(hours=1), "CET")
READ_AT = datetime(2026, 12, 2, 9, 31, tzinfo=CET)

#: Every word the word column may hold: the catalogue's, and the one the
#: reader gives an event outside it (LOG-R3, LOG-R14).
PAGE_WORDS = {word for spec in EVENT_CATALOGUE.values() for word in spec["words"]} | {"unknown event"}


def _rec(  # noqa: PLR0913 - one argument per field of the record the page reads
    event_type,
    payload,
    *,
    issue=None,
    attempt=None,
    when="2026-12-02T08:00:00Z",
    source="dev-org",
    claimed=(),
    text="",
    details=(),
):
    """One record for the page tests, at a story time held in UTC."""
    return make_record(
        event_type,
        "example/shop",
        payload,
        issue=issue,
        attempt=attempt,
        occurred_at=when,
        source=source,
        claimed=claimed,
        text=text,
        details=details,
    )


def _story():
    """The reference story's morning: the loop, #11, #12 and #13 (LOG-E3)."""
    return [
        _rec(
            "loop.started",
            {
                "version": "1.0.0",
                "interval_s": 60,
                "running_at_once": 2,
                "attempt_minutes": 30,
                "attempts": 3,
                "started_by": "dev-org",
            },
            when="2026-12-02T08:00:00Z",
            text="version 1.0.0; looks every 60s, up to 2 at once",
        ),
        _rec(
            "delivery.picked",
            {"title": "The cart total includes shipping", "priority": 1, "reason": "highest_priority"},
            issue=11,
            when="2026-12-02T08:00:05Z",
            text="The cart total includes shipping",
            details=["why: priority 1, ready, depends on nothing open"],
        ),
        _rec(
            "delivery.started",
            {
                "engine": "opencode",
                "model": "deepseek-v4-flash",
                "node": "local",
                "branch": "devorg/11-cart-total-shipping",
                "of": 3,
                "failures": 0,
                "ends_by": "2026-12-02T08:30:07Z",
                "kept": None,
                "engine_session": None,
            },
            issue=11,
            attempt=1,
            when="2026-12-02T08:00:07Z",
            text="attempt 1: opencode, deepseek-v4-flash, local",
        ),
        _rec(
            "delivery.picked",
            {
                "title": "An empty cart says so instead of showing a blank page",
                "priority": 1,
                "reason": "highest_priority",
            },
            issue=12,
            when="2026-12-02T08:12:05Z",
            text="An empty cart says so instead of showing a blank page",
        ),
        _rec(
            "delivery.picked",
            {"title": "Prices show two decimals everywhere", "priority": 2, "reason": "highest_priority"},
            issue=13,
            when="2026-12-02T08:21:00Z",
            text="Prices show two decimals everywhere",
            details=["why: priority 2, ready, depends on nothing open"],
        ),
        _rec(
            "delivery.started",
            {
                "engine": "opencode",
                "model": "deepseek-v4-flash",
                "node": "local",
                "branch": "devorg/13-two-decimal-prices",
                "of": 3,
                "failures": 0,
                "ends_by": "2026-12-02T08:51:02Z",
                "kept": None,
                "engine_session": None,
            },
            issue=13,
            attempt=1,
            when="2026-12-02T08:21:02Z",
            text="attempt 1: opencode, deepseek-v4-flash, local",
        ),
    ]


def _asked(issue, kind, asks, *, when="2026-12-02T07:50:00Z", answer_with=None):
    """One open ``NEEDS YOU`` for an issue."""
    return _rec(
        "operator.asked",
        {"kind": kind, "asks": asks, "read_first": None, "answer_with": answer_with},
        issue=issue,
        when=when,
        text=f"{kind}: {asks}",
    )


def _closed11():
    """#11 from picked to closed (LOG-E1's end), merged and closed."""
    return [
        _rec(
            "pr.merged",
            {
                "pr": 21,
                "merge_commit": "8c1d2e74a90b3f6d5e21c07f9ab4d3e8f6a1b2c0",
                "by": "dev-org",
                "rule": "green_complete_unprotected",
                "approved_by": "no approval needed",
            },
            issue=11,
            attempt=1,
            when="2026-12-02T08:20:02Z",
            text="PR #21 by dev-org",
            details=["rule: checks green, complete, not protected"],
        ),
        _rec(
            "issue.closed",
            {
                "pr": 21,
                "duration_s": 1197,
                "attempts": 1,
                "commits": 2,
                "board_state": "done",
                "used": {"engine_s": 643, "tokens": 41000, "money": {"amount": "0.12", "currency": "USD"}},
            },
            issue=11,
            attempt=1,
            when="2026-12-02T08:20:02Z",
            claimed=("used",),
            text="done in 19m 57s, 1 attempt; the board shows done",
            details=["used: 10m 43s, 41k tokens, USD 0.12"],
        ),
    ]


def test_each_event_is_one_line_of_four_columns_at_80() -> None:
    """Each event is one line of at most 80 columns in four columns (LOG-R10)."""
    lines = log_view.render(_story(), log_view.LogView(project="example/shop", read_at=READ_AT))
    assert all(len(line) <= 80 for line in lines)
    # The page's own lines, character for character (LOG-E1, LOG-E3).
    assert "09:00:05  #11  picked         The cart total includes shipping" in lines
    assert "09:00:07  #11  started        attempt 1: opencode, deepseek-v4-flash, local" in lines
    assert "09:12:05  #12  picked         An empty cart says so instead of showing a blank…" in lines
    # The loop's own lines leave the issue column empty (LOG-R10).
    assert "09:00:00       loop started   version 1.0.0; looks every 60s, up to 2 at once" in lines
    # Every event line: time, two spaces, issue, two spaces, word, two spaces, text.
    for line in lines:
        if not re.match(r"^\d{2}:\d{2}:\d{2}  ", line):
            continue
        assert line[8:10] == "  "
        issue = line[10:13].strip()
        assert issue == "" or re.fullmatch(r"#\d+", issue)
        assert line[13:15] == "  "
        word = line[15:28].strip()
        assert word in PAGE_WORDS
        if len(line) >= 30:
            assert line[28:30] == "  "


def test_the_narrow_form_fits_40_and_holds_time_issue_and_word() -> None:
    """The narrow form fits 40 columns; text and details follow two columns in (LOG-R11)."""
    lines = log_view.render(_story(), log_view.LogView(project="example/shop", read_at=READ_AT, narrow=True))
    assert all(len(line) <= 40 for line in lines)
    # The page's own narrow lines, character for character (LOG-E2).
    assert "09:00:05  #11  picked" in lines
    assert "  The cart total includes shipping" in lines
    assert "  why: priority 1, ready, depends on" in lines
    assert "  nothing open" in lines
    assert "09:00:07  #11  started" in lines
    assert "  attempt 1: opencode," in lines
    assert "  deepseek-v4-flash, local" in lines
    # The first line of each event holds time, issue and word at the same
    # places as at 80; the word ends the line.
    for line in lines:
        if not re.match(r"^\d{2}:\d{2}:\d{2}  ", line):
            continue
        assert line[8:10] == "  "
        assert line[10:13].strip() == "" or re.fullmatch(r"#\d+", line[10:13].strip())
        assert line[13:15] == "  "
        word = line[15:]
        assert word in PAGE_WORDS
        assert len(line) == 15 + len(word)


def test_every_view_opens_with_two_lines() -> None:
    """Every view opens with two lines: the count with its alarm, then the reading (LOG-R12)."""
    asked = [
        _asked(15, "question", "Which payment provider should invoices use?"),
        _asked(16, "split", "the local checks fail, so the work is not finished"),
    ]
    records = _story() + asked
    lines = log_view.render(records, log_view.LogView(project="example/shop", read_at=READ_AT))
    # Line 1 of the whole-log view is the first line of `dev-org status`.
    assert lines[0] == "2 need you"
    # Line 2 names the project, the time of reading and the zone, once.
    assert lines[1] == "example/shop, read 09:31 CET"
    # The first alarm that holds stands in front of the count (CLI-R9).
    paused = _rec(
        "loop.paused",
        {"reason": "no_credit", "resumes": "dev-org start"},
        text="no credit at the model provider",
    )
    down = _rec(
        "source.lost", {"source": "log", "error": "connection refused"}, text="cannot reach the log store"
    )
    stopped = _rec(
        "loop.stopped",
        {"reason": "operator", "ran_s": 1570, "last_event_at": "2026-12-02T08:26:10Z", "runs_on": []},
        text="the operator asked",
    )
    assert log_view.first_line([*records, paused]) == "LOOP PAUSED: 3 need you"
    assert log_view.first_line([*records, down]) == "LOG DOWN: 2 need you"
    assert log_view.first_line([*records, stopped]) == "loop stopped: 2 need you"
    assert log_view.first_line([*_story(), asked[0]]) == "1 needs you"
    assert log_view.first_line(records) == "2 need you"
    # Line 1 of a one-issue view is the issue as `dev-org show` names it:
    # mark, number and title, with the mark of the state the log shows.
    one = log_view.render(
        records + _closed11(), log_view.LogView(project="example/shop", read_at=READ_AT, issue=11)
    )
    assert one[0] == "✓ #11 The cart total includes shipping"
    assert one[1] == "example/shop, read 09:31 CET"
    running = log_view.render(records, log_view.LogView(project="example/shop", read_at=READ_AT, issue=13))
    assert running[0] == "● #13 Prices show two decimals everywhere"
    quiet = [
        *records,
        _rec(
            "delivery.quiet",
            {
                "silent_s": 620,
                "last_sign_at": "2026-12-02T08:20:40Z",
                "engine_alive": True,
                "ends_by": "2026-12-02T08:51:02Z",
            },
            issue=13,
            attempt=1,
            when="2026-12-02T08:31:00Z",
            text="no sign of life for 10m 20s; the engine still runs",
        ),
    ]
    assert log_view.render(quiet, log_view.LogView(project="example/shop", read_at=READ_AT, issue=13))[
        0
    ].startswith("‖ #13 ")
    needs = [
        *records,
        _rec(
            "delivery.picked",
            {
                "title": "Choose between card and invoice at checkout",
                "priority": 2,
                "reason": "highest_priority",
            },
            issue=15,
            when="2026-12-02T07:40:00Z",
            text="Choose between card and invoice at checkout",
        ),
    ]
    assert log_view.render(needs, log_view.LogView(project="example/shop", read_at=READ_AT, issue=15))[0] == (
        "? #15 Choose between card and invoice at checkout"
    )
    partial = [
        _rec(
            "delivery.picked",
            {"title": "Orders can be exported as a spreadsheet", "priority": 2, "reason": "highest_priority"},
            issue=16,
            when="2026-12-02T07:40:00Z",
            text="Orders can be exported as a spreadsheet",
        ),
        _rec(
            "delivery.finished",
            {
                "outcome": "partial",
                "reason": "out_of_time",
                "duration_s": 1854,
                "used": {"engine_s": 1800, "tokens": 96000, "money": {"amount": "0.27", "currency": "USD"}},
                "kept": None,
                "next": None,
                "criteria": {"met": 2, "of": 4},
            },
            issue=16,
            attempt=1,
            when="2026-12-02T08:40:24Z",
            claimed=("used", "criteria"),
            text="attempt 1 after 30m 54s: out of time, 2 of 4 criteria met",
        ),
    ]
    assert log_view.render(partial, log_view.LogView(project="example/shop", read_at=READ_AT, issue=16))[
        0
    ] == ("◐ #16 Orders can be exported as a spreadsheet")
    refused = [
        _rec(
            "delivery.picked",
            {
                "title": "Checkout keeps the cart when the connection drops",
                "priority": 2,
                "reason": "operator",
            },
            issue=14,
            when="2026-12-02T08:31:00Z",
            text="Checkout keeps the cart when the connection drops",
        ),
        _rec(
            "delivery.refused",
            {"reason": "depends_on_open_issue", "detail": {"issues": [12]}},
            issue=14,
            when="2026-12-02T08:31:00Z",
            text="it depends on #12, which is still open",
        ),
    ]
    assert log_view.render(refused, log_view.LogView(project="example/shop", read_at=READ_AT, issue=14))[
        0
    ] == ("… #14 Checkout keeps the cart when the connection drops")


def test_times_are_local_and_the_zone_is_named_once() -> None:
    """Times are local on screen, the zone named once, day lines at a change of day (LOG-R13)."""
    records = [
        _rec(
            "loop.started",
            {
                "version": "1.0.0",
                "interval_s": 60,
                "running_at_once": 2,
                "attempt_minutes": 30,
                "attempts": 3,
                "started_by": "dev-org",
            },
            when="2026-12-01T22:00:00Z",
            text="version 1.0.0; looks every 60s, up to 2 at once",
        ),
        _rec(
            "delivery.picked",
            {"title": "The cart total includes shipping", "priority": 1, "reason": "highest_priority"},
            issue=11,
            when="2026-12-02T08:00:05Z",
            text="The cart total includes shipping",
        ),
    ]
    lines = log_view.render(records, log_view.LogView(project="example/shop", read_at=READ_AT))
    # Line 2 gives the reading at HH:MM and the zone once.
    assert lines[1] == "example/shop, read 09:31 CET"
    # 22:00:00Z is 23:00 on Tuesday in the zone; the day line stands before
    # the first event and again wherever the local date changes.
    assert lines[2] == "-- Tuesday 1 December 2026 --"
    assert lines[3] == "23:00:00       loop started   version 1.0.0; looks every 60s, up to 2 at once"
    assert lines[4] == "-- Wednesday 2 December 2026 --"
    # Event lines give HH:MM:SS in the local zone: 08:00:05Z is 09:00:05.
    assert lines[5].startswith("09:00:05  #11  picked")


def test_the_word_column_holds_only_the_catalogue_words() -> None:
    """The word column holds only the catalogue's words or `unknown event` (LOG-R14)."""
    # Every event of the catalogue reads with one of its words.
    for event_type, spec in EVENT_CATALOGUE.items():
        assert word_for(event_type, {}) in spec["words"]
    # Exactly seven words are in capitals.
    capitals = {word for spec in EVENT_CATALOGUE.values() for word in spec["words"] if word.isupper()}
    assert capitals == {
        "LOOP PAUSED",
        "CHECKS FAILED",
        "PARTIAL",
        "FAILED",
        "QUIET",
        "NEEDS YOU",
        "LOG DOWN",
    }
    # A record outside the catalogue is never dropped: it reads as
    # `unknown event` with its name as the text (LOG-R3).
    unknown = LogRecord.from_dict(
        {
            "event_type": "task.handover",
            "occurred_at": "2026-12-02T08:00:00Z",
            "issue": 11,
            "payload": {},
            "source": "dev-org",
        }
    )
    lines = log_view.render([unknown], log_view.LogView(project="example/shop", read_at=READ_AT))
    assert "09:00:00  #11  unknown event  task.handover" in lines
    # A record carrying a word the catalogue does not give it prints the
    # catalogue's word instead.
    bogus = LogRecord.from_dict(
        {
            "event_type": "delivery.picked",
            "word": "bogus",
            "occurred_at": "2026-12-02T08:00:05Z",
            "issue": 11,
            "payload": {
                "title": "The cart total includes shipping",
                "priority": 1,
                "reason": "highest_priority",
            },
            "text": "The cart total includes shipping",
            "source": "dev-org",
        }
    )
    lines = log_view.render([bogus], log_view.LogView(project="example/shop", read_at=READ_AT))
    assert "09:00:05  #11  picked         The cart total includes shipping" in lines


def test_a_title_that_does_not_fit_is_cut_after_a_whole_word() -> None:
    """Titles and subjects are cut after a whole word; other text wraps (LOG-R15)."""
    picked_long = _rec(
        "delivery.picked",
        {
            "title": "An empty cart says so instead of showing a blank page",
            "priority": 1,
            "reason": "highest_priority",
        },
        issue=12,
        when="2026-12-02T08:12:05Z",
        text="An empty cart says so instead of showing a blank page",
    )
    committed_long = _rec(
        "work.committed",
        {
            "commit": "8c1d2e74a90b3f6d5e21c07f9ab4d3e8f6a1b2c0",
            "subject": "test: Cover a cart that qualifies for free shipping",
            "files_changed": 1,
            "by": "dev-org",
        },
        issue=11,
        when="2026-12-02T08:10:15Z",
        text="test: Cover a cart that qualifies for free shipping (1 file)",
    )
    wide = log_view.render(
        [picked_long, committed_long], log_view.LogView(project="example/shop", read_at=READ_AT)
    )
    # The page's own cuts at 80: the title cut after its last whole word,
    # and the subject cut while its file count stays (LOG-E1, LOG-E3).
    assert "09:12:05  #12  picked         An empty cart says so instead of showing a blank…" in wide
    assert "09:10:15  #11  committed      test: Cover a cart that qualifies for… (1 file)" in wide
    # At 40 the same cuts fall, and the text of an event that is not a
    # title wraps at its room (LOG-E2).
    committed_short = _rec(
        "work.committed",
        {
            "commit": "8c1d2e74a90b3f6d5e21c07f9ab4d3e8f6a1b2c0",
            "subject": "feat: Add shipping to the cart total",
            "files_changed": 3,
            "by": "dev-org",
        },
        issue=11,
        when="2026-12-02T08:06:40Z",
        text="feat: Add shipping to the cart total (3 files)",
    )
    narrow = log_view.render(
        [picked_long, committed_short], log_view.LogView(project="example/shop", read_at=READ_AT, narrow=True)
    )
    assert all(len(line) <= 40 for line in narrow)
    assert "09:12:05  #12  picked" in narrow
    assert "  An empty cart says so instead of…" in narrow
    assert "09:06:40  #11  committed" in narrow
    assert "  feat: Add shipping to the… (3 files)" in narrow
    # Line 1 is cut at the width even inside a word (LOG-E4).
    story = _story()
    first = log_view.render(
        story, log_view.LogView(project="example/shop", read_at=READ_AT, narrow=True, issue=13)
    )
    assert first[0] == "● #13 Prices show two decimals everywhe…"
    # A word longer than the room is broken at the edge.
    edited = _rec(
        "work.edited",
        {"files": ["shop/" + "long" * 10 + ".py"]},
        issue=11,
        attempt=1,
        source="engine",
        claimed=("files",),
        when="2026-12-02T08:01:30Z",
        text="shop/" + "long" * 10 + ".py",
    )
    broken = log_view.render([edited], log_view.LogView(project="example/shop", read_at=READ_AT, narrow=True))
    assert all(len(line) <= 40 for line in broken)
    event_at = next(i for i, line in enumerate(broken) if re.match(r"^\d{2}:\d{2}:\d{2}  ", line))
    parts = broken[event_at + 1 :]
    # The first line is filled to the edge: the word is broken there.
    assert len(parts[0]) == 40
    assert "".join(part[2:] for part in parts) == "shop/" + "long" * 10 + ".py (claimed)"
    # Where the locale does not name UTF-8, the cut ends in three dots.
    ascii_lines = log_view.render(
        [picked_long],
        log_view.LogView(project="example/shop", read_at=READ_AT, narrow=True, utf8=False, issue=12),
    )
    assert ascii_lines[0] == "* #12 An empty cart says so instead o..."
    assert "  An empty cart says so instead of..." in ascii_lines


def test_a_claimed_field_ends_its_line_in_claimed() -> None:
    """What only the engine stated ends in (claimed) on the line that carries it."""
    edited = _rec(
        "work.edited",
        {"files": ["shop/cart.py"]},
        issue=11,
        attempt=1,
        source="engine",
        claimed=("files",),
        when="2026-12-02T08:01:30Z",
        text="shop/cart.py",
    )
    lines = log_view.render([edited], log_view.LogView(project="example/shop", read_at=READ_AT, issue=11))
    # An edit claims its files, so the text ends in (claimed) (LOG-E1).
    assert "09:01:30  #11  edited         shop/cart.py (claimed)" in lines
    # A closed delivery claims what the engine used: the used: line ends
    # in it, and the event line itself carries no mark (LOG-R23).
    closed = _closed11()[1]
    lines = log_view.render([closed], log_view.LogView(project="example/shop", read_at=READ_AT, issue=11))
    assert any(line.endswith("used: 10m 43s, 41k tokens, USD 0.12 (claimed)") for line in lines)
    assert not any("(claimed)" in line for line in lines if "used:" not in line)
    # When the engine reported nothing, the line reads used: unknown and
    # carries no claim.
    silent = _rec(
        "delivery.finished",
        {
            "outcome": "stopped",
            "reason": "loop_ended",
            "duration_s": 243,
            "used": {"engine_s": None, "tokens": None, "money": None},
            "kept": {"commits": 2, "uncommitted_files": 1},
            "next": None,
        },
        issue=11,
        attempt=1,
        when="2026-12-02T08:25:05Z",
        claimed=("used",),
        text="attempt 1 after 4m 03s: the loop went down",
        details=["used: unknown", "kept: 2 files not committed"],
    )
    lines = log_view.render([silent], log_view.LogView(project="example/shop", read_at=READ_AT, issue=11))
    assert not any("(claimed)" in line for line in lines)
    assert any(line.endswith("used: unknown") for line in lines)


def test_colour_is_added_only_on_a_terminal() -> None:
    """Colour only adds, only on a terminal, and never with NO_COLOR (LOG-R14)."""
    records = _story() + _closed11()
    plain = log_view.render(records, log_view.LogView(project="example/shop", read_at=READ_AT))
    assert not any("\033" in line for line in plain)
    coloured = log_view.render(records, log_view.LogView(project="example/shop", read_at=READ_AT, color=True))
    # started is blue and closed is green; the codes wrap the word only.
    assert any("\033[34mstarted\033[0m" in line for line in coloured)
    assert any("\033[32mclosed\033[0m" in line for line in coloured)
    # The page reads the same aloud: stripping the codes gives the plain page.
    stripped = [re.sub(r"\033\[\d+m|\033\[0m", "", line) for line in coloured]
    assert stripped == plain


def test_a_wider_issue_column_moves_the_word_and_text_right() -> None:
    """The issue column is as wide as the widest issue in view, never under 3 (LOG-R10)."""
    small = _rec(
        "delivery.picked",
        {"title": "The cart total includes shipping", "priority": 1, "reason": "highest_priority"},
        issue=11,
        when="2026-12-02T08:00:05Z",
        text="The cart total includes shipping",
    )
    big = _rec(
        "delivery.picked",
        {"title": "Prices show two decimals everywhere", "priority": 2, "reason": "highest_priority"},
        issue=4102,
        when="2026-12-02T08:00:06Z",
        text="Prices show two decimals everywhere",
    )
    lines = log_view.render([small, big], log_view.LogView(project="example/shop", read_at=READ_AT))
    # #4102 is five columns wide, so the word and the text move right by two.
    big_line = next(line for line in lines if "#4102" in line)
    assert big_line[10:15] == "#4102"
    assert big_line[15:17] == "  "
    assert big_line[17:30].strip() == "picked"
    assert big_line[30:32] == "  "
    assert big_line[32:] == "Prices show two decimals everywhere"
    # The smaller issue keeps the same columns, padded to the width.
    small_line = next(line for line in lines if "#11" in line)
    assert small_line[10:15] == "#11  "
    assert small_line[30:32] == "  "
    assert small_line[32:] == "The cart total includes shipping"


def test_a_log_that_holds_nothing_for_the_question_says_so() -> None:
    """A read log that holds nothing for the question says so, and is never an error (LOG-R8)."""
    lines = log_view.render([], log_view.LogView(project="example/shop", read_at=READ_AT))
    assert lines == ["0 need you", "example/shop, read 09:31 CET", "no events yet"]
    # An issue the log holds nothing of: the header and the one line that
    # says so, not a refusal — the log was read and it holds nothing yet.
    lines = log_view.render([], log_view.LogView(project="example/shop", read_at=READ_AT, issue=99))
    assert lines == ["○ #99", "example/shop, read 09:31 CET", "no events for #99 yet"]


# -- the interaction: durations, folds, filters, follow, JSON, used, failure --

#: The story's morning, one minute per record, starting at 07:00 UTC.
_LIMIT_BASE = datetime(2026, 12, 2, 7, 0, tzinfo=UTC)


def _at(minutes: int) -> str:
    """One record time a minute after the limit test's base."""
    return (_LIMIT_BASE + timedelta(minutes=minutes)).strftime("%Y-%m-%dT%H:%M:%SZ")


def _idle(text: str, *, minutes: int = 0, repeat: bool = False):
    """One ``idle`` record for the fold and limit tests."""
    return _rec(
        "loop.idle",
        {"reason": "nothing_ready", "waiting": [], "held_by": [], "running": [], "repeat": repeat},
        when=_at(minutes),
        text=text,
    )


def _edit(files: list[str], *, minutes: int = 0, attempt: int = 1):
    """One ``edited`` record of issue #11, attempt 1, as the engine reports it."""
    return _rec(
        "work.edited",
        {"files": files},
        issue=11,
        attempt=attempt,
        source="engine",
        claimed=("files",),
        when=_at(minutes),
        text=", ".join(files),
    )


def _event_lines(lines: list[str]) -> list[str]:
    """The event lines of a view: the ones that start with a time."""
    return [line for line in lines if re.match(r"^\d{2}:\d{2}:\d{2}  ", line)]


def test_a_step_that_took_time_says_so_on_the_line_that_ends_it() -> None:
    """A step that took time says how long on the line that ends it (LOG-R16)."""
    # The duration forms of the page.
    assert format_duration(38) == "38s"
    assert format_duration(462) == "7m 42s"
    assert format_duration(1800) == "30m 00s"
    assert format_duration(3900) == "1h 05m"
    # The lines that end the steps carry the duration, and the record
    # keeps whole seconds in duration_s.
    checks = _rec(
        "checks.local",
        {"outcome": "passed", "duration_s": 38, "command": "uv run pytest", "failed": []},
        when="2026-12-02T08:11:30Z",
        text="local checks, in 38s",
    )
    engine = _rec(
        "session.ended",
        {
            "duration_s": 643,
            "stop_reason": "finished",
            "ended_by": "engine",
            "commits": 2,
            "used": {"engine_s": 643, "tokens": 41000, "money": None},
        },
        issue=11,
        attempt=1,
        claimed=("used",),
        when="2026-12-02T08:10:50Z",
        text="turn ended after 10m 43s; 2 commits",
    )
    closed = _rec(
        "issue.closed",
        {
            "pr": 21,
            "duration_s": 1197,
            "attempts": 1,
            "commits": 2,
            "board_state": "done",
            "used": {"engine_s": 643, "tokens": 41000, "money": {"amount": "0.12", "currency": "USD"}},
        },
        issue=11,
        attempt=1,
        claimed=("used",),
        when="2026-12-02T08:20:02Z",
        text="done in 19m 57s, 1 attempt; the board shows done",
    )
    lines = log_view.render(
        [checks, engine, closed], log_view.LogView(project="example/shop", read_at=READ_AT)
    )
    assert any("local checks, in 38s" in line for line in lines)
    assert any("turn ended after 10m 43s; 2 commits" in line for line in lines)
    assert any("done in 19m 57s, 1 attempt; the board shows done" in line for line in lines)
    for record in (checks, engine, closed):
        assert isinstance(record.payload["duration_s"], int)


def test_the_view_shows_the_newest_200_and_since_lifts_the_limit() -> None:
    """Without --since the newest 200 events are shown, counted before folding (LOG-R18)."""
    distinct = [_idle(f"line {i}", minutes=i) for i in range(250)]
    lines = log_view.render(distinct, log_view.LogView(project="example/shop", read_at=READ_AT))
    # The limit leaves older events out, and the view says so on line 3.
    assert lines[2] == "older events not shown: use --since"
    shown = _event_lines(lines)
    assert len(shown) == 200
    # The newest 200: the first shown is record 50, in the page's zone.
    first = (_LIMIT_BASE + timedelta(minutes=50)).astimezone(READ_AT.tzinfo)
    assert shown[0].startswith(f"{first:%H:%M:%S}")
    # --since lifts the limit: every event is shown, and no line 3.
    lines = log_view.render(
        distinct, log_view.LogView(project="example/shop", read_at=READ_AT, since=_LIMIT_BASE)
    )
    assert "older events not shown: use --since" not in lines
    assert len(_event_lines(lines)) == 250
    # The count is before folding: 250 identical idles fold to one line,
    # but the fold covers the newest 200, not all 250.
    same = [_idle("no issue is ready", minutes=i, repeat=i > 0) for i in range(250)]
    lines = log_view.render(same, log_view.LogView(project="example/shop", read_at=READ_AT))
    shown = _event_lines(lines)
    assert len(shown) == 1
    first = (_LIMIT_BASE + timedelta(minutes=50)).astimezone(READ_AT.tzinfo)
    last = (_LIMIT_BASE + timedelta(minutes=249)).astimezone(READ_AT.tzinfo)
    assert shown[0].startswith(f"{first:%H:%M:%S}")
    assert f"again at {last:%H:%M:%S}" in shown[0]


def test_one_issue_view_shows_that_issue_only_with_it_as_line_one() -> None:
    """dev-org log 13 shows the events of #13 only, with #13 as line 1 (LOG-R18)."""
    records = [*_story(), *_closed11()]
    lines = log_view.render(records, log_view.LogView(project="example/shop", read_at=READ_AT, issue=13))
    assert lines[0] == "● #13 Prices show two decimals everywhere"
    assert lines[1] == "example/shop, read 09:31 CET"
    for line in _event_lines(lines):
        assert "#13" in line
    assert not any("#11" in line or "#12" in line for line in lines)


def test_times_are_read_in_the_forms_the_page_names() -> None:
    """--since/--until read the page's forms, and a form that does not read is refused (LOG-R20)."""
    now = datetime(2026, 12, 2, 10, 0, tzinfo=CET)
    # HH:MM or HH:MM:SS: that time today, and yesterday when later than now.
    assert parse_time("09:00", "--since", now=now) == datetime(2026, 12, 2, 9, 0, tzinfo=CET)
    assert parse_time("11:00", "--since", now=now) == datetime(2026, 12, 1, 11, 0, tzinfo=CET)
    assert parse_time("09:00:30", "--since", now=now) == datetime(2026, 12, 2, 9, 0, 30, tzinfo=CET)
    # YYYY-MM-DD: the start of that day, local.
    assert parse_time("2026-12-01", "--since", now=now) == datetime(2026, 12, 1, 0, 0, tzinfo=CET)
    # YYYY-MM-DDTHH:MM: local, or the exact moment when a zone is named.
    assert parse_time("2026-12-01T16:40", "--since", now=now) == datetime(2026, 12, 1, 16, 40, tzinfo=CET)
    assert parse_time("2026-12-01T16:40:24", "--since", now=now) == datetime(
        2026, 12, 1, 16, 40, 24, tzinfo=CET
    )
    assert parse_time("2026-12-01T16:40Z", "--since", now=now) == datetime(2026, 12, 1, 16, 40, tzinfo=UTC)
    assert parse_time("2026-12-01T16:40+02:00", "--since", now=now) == datetime(
        2026, 12, 1, 16, 40, tzinfo=timezone(timedelta(hours=2))
    )
    # A number and s, m, h or d: that long before now.
    assert parse_time("2h", "--since", now=now) == datetime(2026, 12, 2, 8, 0, tzinfo=CET)
    assert parse_time("30m", "--since", now=now) == datetime(2026, 12, 2, 9, 30, tzinfo=CET)
    assert parse_time("45s", "--since", now=now) == datetime(2026, 12, 2, 9, 59, 15, tzinfo=CET)
    assert parse_time("1d", "--since", now=now) == datetime(2026, 12, 1, 10, 0, tzinfo=CET)
    # today and yesterday: the start of those days, local.
    assert parse_time("today", "--since", now=now) == datetime(2026, 12, 2, 0, 0, tzinfo=CET)
    assert parse_time("yesterday", "--since", now=now) == datetime(2026, 12, 1, 0, 0, tzinfo=CET)
    # A time that cannot be read reads as no form at all.
    for bad in ("teatime", "25:00", "09:60", "2026-13-01", "2026-02-30", "2e", "half past nine", ""):
        assert parse_form(bad, now=now) is None


def test_a_time_that_cannot_be_read_is_a_usage_error_with_nothing_on_stdout(
    tmp_path, monkeypatch, capsys
) -> None:
    """A bad time, an inverted window, or --follow with --until: exit 2, nothing on stdout."""
    monkeypatch.setenv(LOG_DIR_ENV, str(tmp_path))
    assert cli.main(["log", "--since", "teatime"]) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    # The error of LOG-E8, character for character.
    assert captured.err.splitlines() == [
        'error: cannot read "teatime" as a time for --since',
        "  why:  a time reads like 09:15, 2026-12-01, 2026-12-01T09:15, 2h or today",
        "  next: dev-org log --help",
    ]
    # --until before --since, and --follow with --until, are the same kind of error.
    # The inverted window is written with full dates, not clock times: a
    # bare 09:00 reads as yesterday while the clock is before nine, which
    # made this window valid (and the test red) between 08:00 and 09:00 UTC.
    for argv in (
        ["log", "--since", "2026-12-02T09:00", "--until", "2026-12-02T08:00"],
        ["log", "--follow", "--until", "08:00"],
        ["log", "--until", "teatime"],
    ):
        capsys.readouterr()
        assert cli.main(argv) == 2
        assert capsys.readouterr().out == ""


def test_neighbouring_repeats_fold_showing_time_never_a_count() -> None:
    """Neighbouring repeats fold into one line showing time, never a count of looks (LOG-R17)."""
    # Four edits of one attempt fold, at the time of the first (LOG-E1).
    edits = [
        _rec(
            "work.edited",
            {"files": ["shop/cart.py"]},
            issue=11,
            attempt=1,
            source="engine",
            claimed=("files",),
            when="2026-12-02T08:01:30Z",
            text="shop/cart.py",
        ),
        _rec(
            "work.edited",
            {"files": ["shop/cart.py", "shop/templates/cart.html"]},
            issue=11,
            attempt=1,
            source="engine",
            claimed=("files",),
            when="2026-12-02T08:03:00Z",
            text="shop/cart.py, shop/templates/cart.html",
        ),
        _rec(
            "work.edited",
            {"files": ["shop/templates/cart.html"]},
            issue=11,
            attempt=1,
            source="engine",
            claimed=("files",),
            when="2026-12-02T08:05:00Z",
            text="shop/templates/cart.html",
        ),
        _rec(
            "work.edited",
            {"files": ["tests/test_cart.py"]},
            issue=11,
            attempt=1,
            source="engine",
            claimed=("files",),
            when="2026-12-02T08:06:20Z",
            text="tests/test_cart.py",
        ),
    ]
    lines = log_view.render(edits, log_view.LogView(project="example/shop", read_at=READ_AT))
    assert lines == [
        "0 need you",
        "example/shop, read 09:31 CET",
        "-- Wednesday 2 December 2026 --",
        "09:01:30  #11  edited         4 edits in 3 files, last at 09:06:20 (claimed)",
    ]
    # One file reads 1 file.
    pair = [_edit(["shop/cart.py"], minutes=1), _edit(["shop/cart.py"], minutes=2)]
    lines = log_view.render(pair, log_view.LogView(project="example/shop", read_at=READ_AT))
    assert "2 edits in 1 file, last at" in _event_lines(lines)[0]
    # Four idle repeats with the same words fold, ending in again at (LOG-E9).
    idles = [
        _rec(
            "loop.idle",
            {"reason": "nothing_ready", "waiting": [], "held_by": [], "running": [], "repeat": i > 0},
            when=f"2026-12-02T08:{minute:02d}:05Z",
            text="no issue is ready",
        )
        for i, minute in enumerate((0, 10, 20, 30))
    ]
    lines = log_view.render(idles, log_view.LogView(project="example/shop", read_at=READ_AT))
    assert _event_lines(lines) == ["09:00:05       idle           no issue is ready; again at 09:30:05"]
    # Any other line between them ends the fold.
    committed = _rec(
        "work.committed",
        {
            "commit": "8c1d2e74a90b3f6d5e21c07f9ab4d3e8f6a1b2c0",
            "subject": "fix: one",
            "files_changed": 1,
            "by": "dev-org",
        },
        issue=11,
        attempt=1,
        when="2026-12-02T08:02:00Z",
        text="fix: one (1 file)",
    )
    mixed = [_edit(["a.py"], minutes=1), committed, _edit(["b.py"], minutes=3)]
    lines = log_view.render(mixed, log_view.LogView(project="example/shop", read_at=READ_AT))
    assert len(_event_lines(lines)) == 3
    # Edits of different attempts do not fold.
    attempts = [_edit(["a.py"], minutes=1, attempt=1), _edit(["b.py"], minutes=2, attempt=2)]
    lines = log_view.render(attempts, log_view.LogView(project="example/shop", read_at=READ_AT))
    assert len(_event_lines(lines)) == 2
    # Idle lines with different words do not fold.
    different = [_idle("no issue is ready", minutes=0), _idle("paused: no credit", minutes=10)]
    lines = log_view.render(different, log_view.LogView(project="example/shop", read_at=READ_AT))
    assert len(_event_lines(lines)) == 2


def test_follow_prints_the_view_then_keeps_reading_until_ctrl_c(tmp_path, capsys) -> None:
    """--follow prints the view, line 1 once, then keeps reading until Ctrl-C (LOG-R19)."""
    store = FileLogStore(tmp_path)
    store.append(
        _rec(
            "delivery.picked",
            {"title": "Prices show two decimals everywhere", "priority": 2, "reason": "highest_priority"},
            issue=13,
            when="2026-12-02T08:21:00Z",
            text="Prices show two decimals everywhere",
        )
    )
    store.append(
        _rec(
            "delivery.started",
            {
                "engine": "opencode",
                "model": "deepseek-v4-flash",
                "node": "local",
                "branch": "devorg/13-two-decimal-prices",
                "of": 3,
                "failures": 0,
                "ends_by": "2026-12-02T08:51:02Z",
                "kept": None,
                "engine_session": None,
            },
            issue=13,
            attempt=1,
            when="2026-12-02T08:21:02Z",
            text="attempt 1: opencode, deepseek-v4-flash, local",
        )
    )
    records = store.read_all()
    fed = [
        _rec(
            "work.edited",
            {"files": ["shop/cart.html"]},
            issue=13,
            attempt=1,
            source="engine",
            claimed=("files",),
            when="2026-12-02T08:30:40Z",
            text="shop/cart.html",
        ),
        _rec(
            "work.edited",
            {"files": ["shop/templates/cart.html"]},
            issue=13,
            attempt=1,
            source="engine",
            claimed=("files",),
            when="2026-12-02T08:31:00Z",
            text="shop/templates/cart.html",
        ),
        _rec(
            "work.committed",
            {
                "commit": "8c1d2e74a90b3f6d5e21c07f9ab4d3e8f6a1b2c0",
                "subject": "fix: Format every price with two decimals",
                "files_changed": 2,
                "by": "dev-org",
            },
            issue=13,
            attempt=1,
            when="2026-12-02T08:32:00Z",
            text="fix: Format every price with two decimals (2 files)",
        ),
    ]
    clock = [READ_AT]
    calls = [0]

    def feed(seconds: float) -> None:
        calls[0] += 1
        clock[0] += timedelta(seconds=seconds)
        if calls[0] <= len(fed):
            store.append(fed[calls[0] - 1])
        if calls[0] > len(fed) + 1:
            raise KeyboardInterrupt

    # Ctrl-C reaches the command's boundary, which ends it with 130 (CLI-R42).
    with pytest.raises(KeyboardInterrupt):
        follow_view(
            store,
            records,
            FollowSettings(
                issue=13,
                since=None,
                project="example/shop",
                read_at=READ_AT,
                narrow=False,
                color=False,
                utf8=True,
                clock=lambda: clock[0],
                sleep=feed,
                terminal=True,
            ),
        )
    out = capsys.readouterr().out
    # The view is printed and line 1 is printed once.
    assert out.count("● #13 Prices show two decimals everywhere") == 1
    # A new event adds its line, and the fold that grows rewrites its own lines.
    assert "2 edits in 2 files, last at 09:31:00 (claimed)" in out
    assert "committed" in out
    # The live line says the clock and the count, and is rewritten.
    assert "now 09:31:00, 0 need you" in out
    assert out.count("need you") >= 2
    # A new line never lands on the end of the live line: every finished
    # line, after the last carriage return, is free of the live line's text.
    for line in out.split("\n")[:-1]:
        assert "need you" not in line.rsplit("\r", 1)[-1], line
    # A new event's line reaches the screen within 2 seconds of the store.
    assert log_cmd.POLL_S <= 2.0


def test_a_pipe_gets_the_same_lines_as_a_look_back(tmp_path, capsys) -> None:
    """A follow that is not a terminal has no live line and folds once ended (LOG-R19)."""
    store = FileLogStore(tmp_path)
    store.append(
        _rec(
            "delivery.picked",
            {"title": "Prices show two decimals everywhere", "priority": 2, "reason": "highest_priority"},
            issue=13,
            when="2026-12-02T08:21:00Z",
            text="Prices show two decimals everywhere",
        )
    )
    records = store.read_all()
    fed = [
        _rec(
            "work.edited",
            {"files": ["shop/cart.html"]},
            issue=13,
            attempt=1,
            source="engine",
            claimed=("files",),
            when="2026-12-02T08:30:40Z",
            text="shop/cart.html",
        ),
        _rec(
            "work.edited",
            {"files": ["shop/templates/cart.html"]},
            issue=13,
            attempt=1,
            source="engine",
            claimed=("files",),
            when="2026-12-02T08:31:00Z",
            text="shop/templates/cart.html",
        ),
    ]
    calls = [0]

    def feed(_seconds: float) -> None:
        calls[0] += 1
        if calls[0] <= len(fed):
            store.append(fed[calls[0] - 1])
        if calls[0] > len(fed):
            raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        follow_view(
            store,
            records,
            FollowSettings(
                issue=None,
                since=None,
                project="example/shop",
                read_at=READ_AT,
                narrow=False,
                color=False,
                utf8=True,
                clock=lambda: READ_AT,
                sleep=feed,
                terminal=False,
            ),
        )
    out = capsys.readouterr().out
    # No live line, and no colour: the pipe gets the same lines as a look back.
    assert "now " not in out
    expected = log_view.render([*records, *fed], log_view.LogView(project="example/shop", read_at=READ_AT))
    assert out.splitlines() == expected


def test_a_follow_that_loses_the_log_ends_with_three_while_it_is_down(tmp_path, capsys) -> None:
    """A follow that loses the log keeps its lines, retries, and ends with 3 while down."""
    store = FileLogStore(tmp_path)
    store.append(
        _rec(
            "delivery.picked",
            {"title": "Prices show two decimals everywhere", "priority": 2, "reason": "highest_priority"},
            issue=13,
            when="2026-12-02T08:21:00Z",
            text="Prices show two decimals everywhere",
        )
    )
    records = store.read_all()
    calls = [0]

    def feed(_seconds: float) -> None:
        calls[0] += 1
        if calls[0] == 1:
            # The store goes down between two reads.
            (tmp_path / "events.jsonl").write_text("bad{{\n", encoding="utf-8")
        if calls[0] > 2:
            raise KeyboardInterrupt

    code = follow_view(
        store,
        records,
        FollowSettings(
            issue=None,
            since=None,
            project="example/shop",
            read_at=READ_AT,
            narrow=False,
            color=False,
            utf8=True,
            clock=lambda: READ_AT,
            sleep=feed,
            terminal=True,
        ),
    )
    # Ctrl-C ends the follow with 3 while the log cannot be read (LOG-R19).
    assert code == 3
    out = capsys.readouterr().out
    # The lines kept, and the live line says the log is down and retrying.
    assert "09:21:00  #13  picked" in out
    assert "LOG DOWN, retrying" in out


def test_json_follow_is_a_stream_of_new_events(tmp_path, capsys) -> None:
    """--follow with --json is a stream: new events append their objects (LOG-R21)."""
    store = FileLogStore(tmp_path)
    store.append(
        _rec(
            "delivery.picked",
            {"title": "Prices show two decimals everywhere", "priority": 2, "reason": "highest_priority"},
            issue=13,
            when="2026-12-02T08:21:00Z",
            text="Prices show two decimals everywhere",
        )
    )
    records = store.read_all()
    calls = [0]

    def feed(_seconds: float) -> None:
        calls[0] += 1
        if calls[0] == 1:
            store.append(
                _rec(
                    "delivery.started",
                    {
                        "engine": "opencode",
                        "model": "deepseek-v4-flash",
                        "node": "local",
                        "branch": "devorg/13-two-decimal-prices",
                        "of": 3,
                        "failures": 0,
                        "ends_by": "2026-12-02T08:51:02Z",
                        "kept": None,
                        "engine_session": None,
                    },
                    issue=13,
                    attempt=1,
                    when="2026-12-02T08:21:02Z",
                    text="attempt 1: opencode, deepseek-v4-flash, local",
                )
            )
        if calls[0] > 2:
            raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        follow_json(store, records, Window(issue=None, since=None, until=None), sleep=feed)
    objects = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert [obj["event_type"] for obj in objects] == ["delivery.picked", "delivery.started"]


def test_json_prints_one_object_per_line_and_nothing_else(tmp_path, monkeypatch, capsys) -> None:
    """--json prints the same events in the same order, one object per line, nothing else (LOG-R21)."""
    monkeypatch.setenv(LOG_DIR_ENV, str(tmp_path))
    store = FileLogStore(tmp_path)
    story = [*_story(), *_closed11()]
    edits = [_edit(["a.py"], minutes=0), _edit(["b.py"], minutes=1), _edit(["c.py"], minutes=2)]
    for record in [*story, *edits]:
        store.append(record)
    assert cli.main(["log", "--json"]) == 0
    out = capsys.readouterr().out
    lines = out.splitlines()
    # No header, no day line, no fold: one object per event, in store order.
    assert len(lines) == len(story) + len(edits)
    objects = [json.loads(line) for line in lines]
    assert all(obj["schema"] == "dev-org.event.v1" for obj in objects)
    assert [obj["event_type"] for obj in objects] == [record.event_type for record in [*story, *edits]]
    # The issue question filters the stream, and the page reads the same way.
    assert cli.main(["log", "13", "--json"]) == 0
    objects = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert objects
    assert all(obj["issue"] == 13 for obj in objects)
    assert cli.main(["log", "13"]) == 0
    page = capsys.readouterr().out.splitlines()
    # The page names #13 as line 1; the mark is the state the log shows now.
    assert page[0].endswith("#13 Prices show two decimals everywhere")
    # --json has the same limit: the newest 200 without --since.
    many_place = tmp_path / "many"
    monkeypatch.setenv(LOG_DIR_ENV, str(many_place))
    many_store = FileLogStore(many_place)
    for index in range(250):
        many_store.append(_idle(f"line {index}", minutes=index))
    assert cli.main(["log", "--json"]) == 0
    assert len(capsys.readouterr().out.splitlines()) == 200


def test_an_error_is_one_json_object_on_stderr(tmp_path, monkeypatch, capsys) -> None:
    """With --json an error is one dev-org.error.v1 object on stderr (LOG-R21, CLI-R35)."""
    monkeypatch.setenv(LOG_DIR_ENV, str(tmp_path))
    (tmp_path / "events.jsonl").write_text("not json{{{\n", encoding="utf-8")
    assert cli.main(["log", "--json"]) == 3
    captured = capsys.readouterr()
    assert captured.out == ""
    err_lines = captured.err.splitlines()
    assert len(err_lines) == 1
    obj = json.loads(err_lines[0])
    assert obj["schema"] == "dev-org.error.v1"
    assert obj["code"] == "unreachable"
    assert obj["exit"] == 3
    assert obj["error"] == "the log cannot be read"
    assert obj["next"] == "dev-org doctor"
    # A command typed wrongly is the same object with the usage code.
    assert cli.main(["log", "--since", "teatime", "--json"]) == 2
    captured = capsys.readouterr()
    obj = json.loads(captured.err.splitlines()[0])
    assert obj["schema"] == "dev-org.error.v1"
    assert obj["code"] == "usage"
    assert obj["exit"] == 2


def test_used_is_shown_as_reported_and_summed_over_turns() -> None:
    """What the engine used is shown as it reported it and summed from exact numbers (LOG-R23)."""
    # One report reads as the page gives it.
    assert (
        used_line([{"engine_s": 643, "tokens": 41000, "money": {"amount": "0.12", "currency": "USD"}}])
        == "10m 43s, 41k tokens, USD 0.12"
    )
    # Tokens: under 1,000 the number; whole thousands; millions with one decimal.
    assert format_tokens(950) == "950 tokens"
    assert format_tokens(49230) == "49k tokens"
    assert format_tokens(1234567) == "1.2M tokens"
    # Money: rounded half up to two decimals; two currencies are never added.
    assert format_money({"USD": Decimal("0.1483")}) == "USD 0.15"
    assert (
        used_line(
            [
                {"engine_s": None, "tokens": None, "money": {"amount": "0.12", "currency": "USD"}},
                {"engine_s": None, "tokens": None, "money": {"amount": "0.05", "currency": "EUR"}},
            ]
        )
        == "engine time unknown, tokens unknown, EUR 0.05 and USD 0.12"
    )
    # A part only some reports named reads at least.
    assert (
        used_line(
            [
                {"engine_s": 100, "tokens": 30410, "money": None},
                {"engine_s": None, "tokens": None, "money": None},
            ]
        )
        == "at least 1m 40s, at least 30k tokens, money unknown"
    )
    # None of the three reported: the line reads unknown, and carries no claim.
    assert used_line([{"engine_s": None, "tokens": None, "money": None}]) == "unknown"
    # The sum over the attempts of a delivery, rounded once (LOG-E19).
    turns = [
        {"engine_s": 476, "tokens": 30410, "money": {"amount": "0.0912", "currency": "USD"}},
        {"engine_s": 290, "tokens": 18820, "money": {"amount": "0.0571", "currency": "USD"}},
    ]
    assert used_line(turns) == "12m 46s, 49k tokens, USD 0.15"
    # An attempt's end without a merge and closed carry the line, claimed.
    failed = _rec(
        "delivery.finished",
        {
            "outcome": "failed",
            "reason": "pr_checks_failed",
            "duration_s": 983,
            "used": {"engine_s": 476, "tokens": 30410, "money": {"amount": "0.0912", "currency": "USD"}},
            "kept": None,
            "next": None,
        },
        issue=12,
        attempt=1,
        claimed=("used",),
        when="2026-12-02T08:28:30Z",
        text="attempt 1 after 16m 23s: checks failed on PR #22",
    )
    lines = log_view.render([failed], log_view.LogView(project="example/shop", read_at=READ_AT, issue=12))
    assert any(line.endswith("used: 7m 56s, 30k tokens, USD 0.09 (claimed)") for line in lines)
    closed = _rec(
        "issue.closed",
        {
            "pr": 22,
            "duration_s": 1860,
            "attempts": 2,
            "commits": 3,
            "board_state": "done",
            "used": {"engine_s": 766, "tokens": 49230, "money": {"amount": "0.1483", "currency": "USD"}},
        },
        issue=12,
        attempt=2,
        claimed=("used",),
        when="2026-12-02T08:43:05Z",
        text="done in 31m 00s, 2 attempts; the board shows done",
    )
    lines = log_view.render([closed], log_view.LogView(project="example/shop", read_at=READ_AT, issue=12))
    assert any(line.endswith("used: 12m 46s, 49k tokens, USD 0.15 (claimed)") for line in lines)
    # An engine done record keeps the engine's report for its turn, and shows no line.
    turn = _rec(
        "session.ended",
        {
            "duration_s": 476,
            "stop_reason": "finished",
            "ended_by": "engine",
            "commits": 1,
            "used": {"engine_s": 476, "tokens": 30410, "money": {"amount": "0.0912", "currency": "USD"}},
        },
        issue=12,
        attempt=1,
        claimed=("used",),
        when="2026-12-02T08:20:03Z",
        text="turn ended after 7m 56s; 1 commit",
    )
    lines = log_view.render([turn], log_view.LogView(project="example/shop", read_at=READ_AT, issue=12))
    assert not any("used:" in line for line in lines)
    assert json.loads(turn.to_json_line())["payload"]["used"]["tokens"] == 30410


def test_an_unreadable_log_prints_only_the_error_and_exits_three(tmp_path, monkeypatch, capsys) -> None:
    """An unreadable log prints only the error of CLI-R18 and exits 3 (LOG-R8)."""
    monkeypatch.setenv(LOG_DIR_ENV, str(tmp_path))
    (tmp_path / "events.jsonl").write_text("bad{{\n", encoding="utf-8")
    assert cli.main(["log"]) == 3
    captured = capsys.readouterr()
    # Only the error: nothing on stdout, and no time without a LOG DOWN event.
    assert captured.out == ""
    assert captured.err.splitlines() == [
        "error: the log cannot be read",
        "  why:  the log store holds a line that cannot be read",
        "  next: dev-org doctor",
    ]
    # With the LOG DOWN event kept on the hub, why: says since when.
    down = make_record(
        "source.lost",
        "example/shop",
        {"source": "log", "error": "connection refused"},
        occurred_at="2026-12-02T08:28:00Z",
        text="cannot reach the log store",
    )
    (tmp_path / "kept.jsonl").write_text(down.to_json_line() + "\n", encoding="utf-8")
    assert cli.main(["log"]) == 3
    captured = capsys.readouterr()
    since = datetime.fromisoformat("2026-12-02T08:28:00Z").astimezone()
    assert captured.err.splitlines()[1] == (
        f"  why:  the log store holds a line that cannot be read since {since:%H:%M}"
    )
    # A log that was read and holds nothing for the question is not an error.
    empty = tmp_path / "empty"
    monkeypatch.setenv(LOG_DIR_ENV, str(empty))
    assert cli.main(["log"]) == 0
    assert "no events yet" in capsys.readouterr().out
    assert cli.main(["log", "17"]) == 0
    assert "no events for #17 yet" in capsys.readouterr().out
    # When the hub holds kept events, line 2 ends in the count.
    kept_place = tmp_path / "kept-note"
    monkeypatch.setenv(LOG_DIR_ENV, str(kept_place))
    kept_place.mkdir()
    (kept_place / "events.jsonl").write_text("", encoding="utf-8")
    (kept_place / "kept.jsonl").write_text(down.to_json_line() + "\n", encoding="utf-8")
    assert cli.main(["log"]) == 0
    page = capsys.readouterr().out.splitlines()
    assert page[1].endswith("; 1 event not yet in the log")


def test_a_window_that_holds_nothing_names_the_newest() -> None:
    """A question whose window holds nothing names the newest event (LOG-R8, LOG-E5)."""
    story = _story()  # #11's newest is its started at 09:00:07 CET.
    lines = log_view.render(
        story,
        log_view.LogView(
            project="example/shop", read_at=READ_AT, issue=11, since=datetime(2026, 12, 2, 9, 10, tzinfo=CET)
        ),
    )
    assert lines[2] == "no events for #11 since 09:10:00; the newest is from 09:00:07"
    # Equal times give an empty view: --since includes its moment and
    # --until leaves it out (LOG-R20).
    lines = log_view.render(
        story,
        log_view.LogView(
            project="example/shop",
            read_at=READ_AT,
            issue=11,
            since=datetime(2026, 12, 2, 9, 0, 6, tzinfo=CET),
            until=datetime(2026, 12, 2, 9, 0, 6, tzinfo=CET),
        ),
    )
    assert lines[2] == "no events for #11 since 09:00:06; the newest is from 09:00:07"
    # The day stands with the time when the newest is not today.
    yesterday = [
        _rec(
            "delivery.picked",
            {"title": "The cart total includes shipping", "priority": 1, "reason": "highest_priority"},
            issue=11,
            when="2026-12-01T08:00:05Z",
            text="The cart total includes shipping",
        )
    ]
    lines = log_view.render(
        yesterday,
        log_view.LogView(
            project="example/shop", read_at=READ_AT, issue=11, since=datetime(2026, 12, 2, 0, 0, tzinfo=CET)
        ),
    )
    assert lines[2] == "no events for #11 since 00:00:00; the newest is from 2026-12-01 09:00:05"


# -- session.usage (LOG-R24): one measured event per engine session ----------


def test_session_usage_is_journaled_and_measured_and_never_estimated(tmp_path) -> None:
    """A call that reported usage journals the fields; the writer measures speed (LOG-R24)."""
    store = FileLogStore(tmp_path)
    stored = journal_session_usage(
        store,
        "example/shop",
        model="deepseek-v4-flash",
        provider="engy",
        tokens_in=92000,
        tokens_out=8000,
        latency_ms=1000,  # 100 000 tokens over 1 second is 100 000 tokens/s
        request_id="req-123",
        issue=11,
        attempt=1,
    )
    assert stored is not None
    assert stored.event_type == "session.usage"
    assert stored.word == "usage"
    # The provider's reply is claimed; dev-org's own clock is checked (LOG-R24).
    assert stored.source == "dev-org"
    assert set(stored.claimed) == {"model", "provider", "tokens_in", "tokens_out", "request_id"}
    payload = stored.payload
    assert payload["tokens_per_s"] == 100000  # measured from tokens and latency
    assert payload["latency_ms"] == 1000
    assert payload["request_id"] == "req-123"
    # The record reached the store, one line, read back exactly.
    read = store.read_all()
    assert len(read) == 1
    assert read[0].payload == payload
    # What the provider reported and dev-org measured reads on one usage line.
    assert usage_line(payload) == (
        "92k tokens in, 8k tokens out, 100000 tok/s, in 1 s, (engy request req-123)"
    )


def test_a_call_without_usage_journals_unknown_and_never_estimates(tmp_path) -> None:
    """No usage reported means unknown fields are null, never 0 (LOG-R24)."""
    store = FileLogStore(tmp_path)
    stored = journal_session_usage(
        store,
        "example/shop",
        model="deepseek-v4-flash",
        provider="engy",
        tokens_in=None,
        tokens_out=None,
        latency_ms=None,
        request_id=None,
        issue=11,
        attempt=1,
    )
    assert stored is not None
    payload = stored.payload
    assert payload["tokens_in"] is None
    assert payload["tokens_out"] is None
    assert payload["tokens_per_s"] is None  # no tokens, no latency: no speed, never 0
    assert payload["latency_ms"] is None
    assert payload["request_id"] is None
    assert usage_line(payload).startswith("tokens in unknown")
    # Without a latency the writer cannot measure a speed even when tokens are known.
    only_tokens = journal_session_usage(
        store,
        "example/shop",
        model="deepseek-v4-flash",
        provider="engy",
        tokens_in=5000,
        tokens_out=500,
        latency_ms=None,
        request_id=None,
        issue=11,
        attempt=1,
    )
    assert only_tokens is not None
    assert only_tokens.payload["tokens_per_s"] is None


def test_usage_journaling_never_changes_delivery_behaviour(tmp_path) -> None:
    """A store that refuses the event still leaves the delivery untouched (LOG-R24, A28)."""
    store = FileLogStore(tmp_path)
    original_append = store.append

    def _refuse(record):
        del record
        _msg = "nope"
        raise InvalidRecordError(_msg)

    store.append = _refuse  # the store refuses the event: best-effort, never raised
    result = journal_session_usage(
        store,
        "example/shop",
        model="deepseek-v4-flash",
        provider="engy",
        tokens_in=1,
        tokens_out=1,
        latency_ms=100,
        request_id="req-x",
        issue=11,
        attempt=1,
    )
    assert result is None  # the failure is swallowed
    # A logging failure does not change delivery behaviour: the writer returns.
    store.append = original_append
    # Unknown fields also journal cleanly and never raise.
    empty_store = FileLogStore(tmp_path)
    nothing = journal_session_usage(
        empty_store,
        "example/shop",
        model="deepseek-v4-flash",
        provider="engy",
        tokens_in=None,
        tokens_out=None,
        latency_ms=None,
        request_id=None,
        issue=11,
        attempt=1,
    )
    assert nothing is not None
    assert empty_store.read_all()[0].payload["tokens_in"] is None


def test_session_usage_renders_a_usage_detail_line_in_the_log_view() -> None:
    """``dev-org log`` shows the speed of a delivery, not a raw stream (LOG-R24, AC)."""
    usage = _rec(
        "session.usage",
        {
            "model": "deepseek-v4-flash",
            "provider": "engy",
            "tokens_in": 92000,
            "tokens_out": 8000,
            "tokens_per_s": 50,
            "latency_ms": 2000,
            "request_id": "req-123",
        },
        issue=11,
        attempt=1,
        when="2026-12-02T08:10:00Z",
        claimed=("model", "provider", "tokens_in", "tokens_out", "request_id"),
        text="engy deepseek-v4-flash",
    )
    lines = log_view.render([usage], log_view.LogView(project="example/shop", read_at=READ_AT, issue=11))
    # Details wrap, so gather the usage line and its continuation lines together.
    usage_lines = []
    started = False
    for line in lines:
        stripped = line.strip()
        if stripped.startswith("usage: "):
            usage_lines.append(stripped)
            started = True
        elif started and stripped:
            usage_lines.append(stripped)
            started = False
    assert usage_lines
    joined = " ".join(usage_lines)
    assert "92k tokens in, 8k tokens out, 50 tok/s" in joined
    assert joined.endswith("(claimed)")


#: One broken envelope field per rule, and the exact refusal it earns (issue #2466).
_ENVELOPE_REFUSALS = [
    ({"schema": "dev-org.event.v0"}, "record schema must be 'dev-org.event.v1'"),
    ({"event_id": "ev-123"}, "event_id must be 'ev-' and 12 hex digits"),
    ({"occurred_at": "yesterday"}, "occurred_at must be a UTC time"),
    ({"recorded_at": "today"}, "recorded_at must be a UTC time or null"),
    ({"seq": 0}, "seq must be a number from 1 or null"),
    ({"seq": True}, "seq must be a number from 1 or null"),
    ({"project": "  "}, "project must name the project as owner/name"),
    ({"issue": 0}, "issue must be an issue number from 1 or null, never 0"),
    ({"attempt": -1}, "attempt must be a number from 1 or null"),
    ({"source": "robot"}, "source must be one of dev-org, engine, operator"),
    ({"causation_id": "ev-nope"}, "causation_id must name an event by its id or be null"),
]


@pytest.mark.parametrize(("broken", "message"), _ENVELOPE_REFUSALS)
def test_each_envelope_rule_refuses_with_its_own_message(broken, message):
    """Every envelope rule still refuses, word for word, so the table loses none."""
    record = dataclasses.replace(_picked(), **broken)
    with pytest.raises(InvalidRecordError) as refused:
        validate_record(record)
    assert str(refused.value) == message
