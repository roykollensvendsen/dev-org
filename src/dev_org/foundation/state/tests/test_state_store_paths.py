"""The state layer's store paths that had no test (issue #2429, epic #1608).

The state layer keeps every record dev-org stores: the durable store's
records, each generation's record on disk, and the follow trace. These tests
pin the paths a restart relies on: a read of a record that is not there
answers ``None`` instead of failing, a write cut off halfway leaves the old
record whole, and every folder the store opens is one ``forms`` names.
"""

from __future__ import annotations

import json
import os
import pathlib

import pytest

from dev_org.foundation.state import forms, generations, trace_file
from dev_org.foundation.state.store import InMemoryStore


def _twin(written_at: str) -> dict[str, object]:
    """A baseline generation record (GEN-E10), the smallest valid twin."""
    return {
        "schema": "dev-org.generation.v1",
        "generation": 1,
        "verdict": "baseline",
        "written_at": written_at,
        "written_by_generation": None,
        "written_from": "git history",
        "say": None,
        "built_from": None,
        "built_by": None,
        "program": None,
        "build": None,
        "budget": None,
        "judged_by": None,
        "kept_apart": None,
        "left_out": [],
        "scorecard": None,
        "needs_you": [],
    }


@pytest.fixture
def state(tmp_path, monkeypatch) -> pathlib.Path:
    """A state folder of its own, named the way ``forms`` reads it (DEL-R28)."""
    monkeypatch.delenv(forms.STATE_DIR_ENV, raising=False)
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    return forms.state_dir()


class _Interrupted(BaseException):
    """Stands in for a kill or Ctrl-C that lands halfway through a write."""


def _interrupt(*_args: object, **_kwargs: object) -> None:
    raise _Interrupted


def _no_temporary_left(folder: pathlib.Path) -> bool:
    return not [p for p in folder.iterdir() if p.name.endswith(".tmp")]


@pytest.mark.usefixtures("state")
def test_a_store_read_of_a_missing_record_returns_none():
    store = InMemoryStore()
    misses = [
        store.get_task("t-missing"),
        store.get_attempt("a-missing"),
        store.get_reservation("a-missing"),
        store.get_wait_condition("t-missing"),
        store.get_session("s-missing"),
        store.get_knowledge_record("k-missing"),
        store.get_operation("op-missing"),
        generations.read_record(None, 7),
        generations.read_current(None),
    ]
    assert misses == [None] * len(misses)
    assert generations.current_broken(None) is False
    assert generations.inspect(None).installed == []


@pytest.mark.usefixtures("state")
def test_a_record_that_is_not_an_object_reads_as_none():
    folder = generations.generations_root() / "3"
    folder.mkdir(parents=True)
    (folder / generations.RECORD_JSON).write_text("[1, 2]\n")
    assert generations.read_record(None, 3) is None


@pytest.mark.usefixtures("state")
def test_a_store_write_is_atomic_when_interrupted(monkeypatch):
    first = _twin("2026-12-04T12:00:00Z")
    generations.write_record(None, 1, first)
    folder = generations.generations_root() / "1"
    text_before = (folder / generations.RECORD_TXT).read_text()

    monkeypatch.setattr(generations.record_core, "render", _interrupt)
    with pytest.raises(_Interrupted):
        generations.write_record(None, 1, _twin("2026-12-05T12:00:00Z"))

    assert generations.read_record(None, 1) == first
    assert (folder / generations.RECORD_TXT).read_text() == text_before


def test_a_trace_rewrite_is_atomic_when_interrupted(state, monkeypatch):
    trace = state / "follow.jsonl"
    trace_file.append_record(trace, {"row": 1})
    before = trace.read_text()

    monkeypatch.setattr(os, "fsync", _interrupt)
    with pytest.raises(_Interrupted), trace_file.locked(trace, exclusive=True):
        trace_file.replace_whole(trace, ['{"row": 2}'])

    assert trace.read_text() == before
    assert _no_temporary_left(state)


def test_a_check_backup_merges_back_rows_appended_meanwhile(state):
    trace = state / "follow.jsonl"
    trace_file.append_record(trace, {"row": 1})
    backup = trace_file.back_up(trace)
    trace_file.append_record(trace, {"row": 2})

    trace_file.merge_back(backup, trace)

    rows = [json.loads(line) for line in trace.read_text().splitlines()]
    assert rows == [{"schema": "dev-org.event.v1", "row": 1}, {"schema": "dev-org.event.v1", "row": 2}]
    assert not backup.exists()


def test_a_cut_trace_keeps_its_backup_and_says_so(state):
    trace = state / "follow.jsonl"
    trace_file.append_record(trace, {"row": 1})
    trace_file.append_record(trace, {"row": 2})
    backup = trace_file.back_up(trace)
    trace.write_text("")

    trace_file.merge_back(backup, trace)

    last = json.loads(trace.read_text().splitlines()[-1])
    assert last["event_type"] == "trace.shrank"
    assert last["payload"]["backup_rows"] == 2
    assert backup.exists()


def _record_folders(monkeypatch) -> list[pathlib.Path]:
    """Every folder the code under test makes, in the order it makes them."""
    opened: list[pathlib.Path] = []
    real_mkdir = pathlib.Path.mkdir

    def mkdir(
        self: pathlib.Path, mode: int = 0o777, *, parents: bool = False, exist_ok: bool = False
    ) -> None:
        opened.append(self)
        real_mkdir(self, mode, parents=parents, exist_ok=exist_ok)

    monkeypatch.setattr(pathlib.Path, "mkdir", mkdir)
    return opened


@pytest.mark.usefixtures("state")
def test_every_folder_comes_from_forms(tmp_path, monkeypatch):
    program = tmp_path / "program"
    program.write_text("#!/bin/sh\n")
    opened = _record_folders(monkeypatch)

    generations.install_generation(None, 1, _twin("2026-12-04T12:00:00Z"))
    generations.install_candidate_program(None, 2, program)
    trace_file.append_record(forms.state_dir() / "follow.jsonl", {"row": 1})

    assert opened, "the store opened no folder"
    assert generations.generations_root() == forms.state_dir() / "generations"
    assert all(path.is_relative_to(forms.state_dir()) for path in opened), opened
