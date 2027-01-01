"""A live ``follow --watch`` reads only the journal lines written since its last look (issue #6400).

Each look of the live view used to read and parse the whole journal again,
once a second; even a 7 MB journal kept a third of a core busy. These tests run
the real command over a large journal and count the lines each look parses.
"""

from __future__ import annotations

import itertools
import json
import time
from pathlib import Path
from typing import TYPE_CHECKING

from dev_org import cli
from dev_org.core.observe.log.log import LOG_DIR_ENV, FileLogStore, LogRecord, LogTail
from dev_org.core.observe.log.log import tail as tail_module

if TYPE_CHECKING:
    import pytest

#: One delivery's stored course, from picked to merged.
FIXTURE = Path(__file__).resolve().parents[6] / "tests" / "fixtures" / "follow_until" / "merged.jsonl"

#: How many lines the large journal holds before the follow starts.
LINES = 20_000


def _large_journal(place: Path) -> dict[str, object]:
    """Write a journal of :data:`LINES` lines into ``place``; give the record kept back to append."""
    stored = [json.loads(line) for line in FIXTURE.read_text(encoding="utf-8").splitlines()]
    *course, merged = stored
    assert isinstance(merged, dict)
    place.mkdir(parents=True, exist_ok=True)
    with (place / "events.jsonl").open("w", encoding="utf-8") as out:
        for seq in range(1, LINES + 1):
            record = dict(course[seq % len(course)], seq=seq, event_id=f"ev-{seq:012d}")
            out.write(json.dumps(record) + "\n")
    return merged


def _count_parses(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """Count every journal line the tail parses, in a list of one number."""
    parsed = [0]
    # The one place a journal line is parsed.
    real = vars(tail_module)["_record"]

    def counted(line: bytes) -> LogRecord:
        parsed[0] += 1
        record: LogRecord = real(line)
        return record

    monkeypatch.setattr(tail_module, "_record", counted)
    return parsed


def test_a_look_with_no_new_lines_parses_no_line(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    """The first read is the only whole one: an idle look parses nothing, a new line parses one."""
    place = tmp_path / "log"
    merged = _large_journal(place)
    monkeypatch.setenv(LOG_DIR_ENV, str(place))
    parsed = _count_parses(monkeypatch)
    whole_reads = [0]
    real_read_all = FileLogStore.read_all

    def read_all(store: FileLogStore) -> list[LogRecord]:
        whole_reads[0] += 1
        return real_read_all(store)

    monkeypatch.setattr(FileLogStore, "read_all", read_all)
    before_each_look: list[int] = []

    def look_later(_seconds: float) -> None:
        before_each_look.append(parsed[0])
        if len(before_each_look) == 2:
            # The stored merge predates a payload field; write its line as a writer would.
            with (place / "events.jsonl").open("a", encoding="utf-8") as out:
                out.write(json.dumps({**merged, "seq": LINES + 1}) + "\n")
        if len(before_each_look) == 4:
            raise KeyboardInterrupt

    monkeypatch.setattr(time, "sleep", look_later)
    code = cli.main(["follow", "--watch", "5"])
    # ``follow --watch`` is ``log --follow``: Ctrl-C ends it with 130 (LOG-R19, CLI-R42).
    assert code == 130
    # The start reads every line once; no look reads the whole store again.
    assert before_each_look[0] == LINES
    assert whole_reads[0] == 0
    # Look 1 found nothing new, look 2 the one merge, look 3 nothing again.
    assert [b - a for a, b in itertools.pairwise(before_each_look)] == [0, 1, 0]
    assert "merged" in capsys.readouterr().out.splitlines()[-1]


def test_a_line_still_being_written_waits_for_the_next_look(tmp_path: Path) -> None:
    """A torn tail is not read yet; once its newline lands, the next look reads it alone."""
    journal = tmp_path / "events.jsonl"
    lines = FIXTURE.read_text(encoding="utf-8").splitlines()
    journal.write_text(f"{lines[0]}\n{lines[1][:40]}", encoding="utf-8")
    tail = LogTail(journal)
    assert [record.seq for record in tail.read()] == [1]
    journal.write_text(f"{lines[0]}\n{lines[1]}\n", encoding="utf-8")
    assert [record.seq for record in tail.read()] == [2]
    assert [record.seq for record in tail.records] == [1, 2]
    assert tail.read() == []
    assert tail.parsed == 2


def test_a_journal_that_shrank_is_read_again_from_the_top(tmp_path: Path) -> None:
    """A journal cut short or replaced is read whole once more, as a fresh start."""
    journal = tmp_path / "events.jsonl"
    lines = FIXTURE.read_text(encoding="utf-8").splitlines()
    journal.write_text("".join(f"{line}\n" for line in lines), encoding="utf-8")
    tail = LogTail(journal)
    assert len(tail.read()) == len(lines)
    version = tail.version
    journal.write_text(f"{lines[0]}\n", encoding="utf-8")
    assert [record.seq for record in tail.read()] == [1]
    assert [record.seq for record in tail.records] == [1]
    assert tail.version > version
