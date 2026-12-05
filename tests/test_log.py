"""The log store and the one record shape (t-GH-388; LOG-R2, R3, R4, R9, R22).

These tests prove the store slice of the log surface: every event reaches
one store as a ``dev-org.event.v1`` record, the store numbers each event
as it arrives and reads oldest first, a name outside the closed catalogue
cannot be written while programs accept unknown fields, events and codes
when reading, and a writer running under a test refuses the operator's
place while a test sets a place of its own.
"""

from __future__ import annotations

import importlib.util
import json
import pathlib
import re
import sys

import pytest

from dev_org import service
from dev_org.core.log import (
    LOG_DIR_ENV,
    FileLogStore,
    InvalidRecordError,
    LogRecord,
    OperatorLogWriteRefusedError,
    UnknownEventError,
    make_record,
    operator_place,
    validate_record,
    word_for,
)
from dev_org.core.log_catalogue import EVENT_CATALOGUE

ROOT = pathlib.Path(__file__).parent.parent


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
        },
        issue=11,
        attempt=1,
        text="PR #21 by dev-org",
        details=["rule: checks green, complete, not protected"],
        **overrides,
    )


def _finished(outcome, *, criteria=None):
    """One finished attempt record, with criteria only when given."""
    payload = {
        "outcome": outcome,
        "reason": "out_of_time",
        "duration_s": 60,
        "used": {"engine_s": 50, "tokens": 100, "money": None},
        "kept": None,
        "next": None,
    }
    if criteria is not None:
        payload["criteria"] = criteria
    return make_record("delivery.finished", "example/shop", payload, issue=11, attempt=1)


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


def test_the_catalogue_on_the_page_and_the_generated_file_agree() -> None:
    """The 28 names, words and required payloads match in either direction (LOG-R3)."""
    page = _page_catalogue()
    assert len(page) == 28
    assert page == EVENT_CATALOGUE  # neither side may drift from the other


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
            {"pr": 21, "merge_commit": "abc", "by": "dev-org", "rule": "green_complete_unprotected"},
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
    store = service.log_store()
    assert store.place == tmp_path / "service-log"
    assert store.append(_picked()).seq == 1
    assert service.log_store(tmp_path / "elsewhere").place == tmp_path / "elsewhere"
