"""A reader of a voice record file sees the old file or the new one, never half of one.

The steer tools write the log while step two polls it for the yes
(issue #6704). A write that empties the file before filling it let the
poll read an empty file and fail on it.
"""

from __future__ import annotations

import json
import threading
from typing import TYPE_CHECKING

from dev_org.entries.voice.records_write import write_json

if TYPE_CHECKING:
    import pathlib

ROUNDS = 300


def _write_many(path: pathlib.Path, done: threading.Event) -> None:
    """Rewrite the file again and again, each time a little longer."""
    for count in range(ROUNDS):
        write_json(path, {"events": [{"n": n} for n in range(count)]})
    done.set()


def _torn_reads(path: pathlib.Path, done: threading.Event) -> int:
    """Read the file until the writer stops, counting reads that were not whole JSON."""
    torn = 0
    while not done.is_set():
        try:
            json.loads(path.read_text())
        except json.JSONDecodeError:
            torn += 1
    return torn


def test_a_reader_never_sees_a_half_written_record(tmp_path: pathlib.Path) -> None:
    """Issue #6704: a poll running beside the writer only ever reads whole JSON."""
    path = tmp_path / "log.json"
    write_json(path, {"events": []})
    done = threading.Event()
    writer = threading.Thread(target=_write_many, args=(path, done))
    writer.start()
    torn = _torn_reads(path, done)
    writer.join()
    assert torn == 0
    assert len(json.loads(path.read_text())["events"]) == ROUNDS - 1


def test_the_write_leaves_no_temporary_file_behind(tmp_path: pathlib.Path) -> None:
    """Issue #6704: only the record file itself stays in its folder."""
    path = tmp_path / "board.json"
    write_json(path, {"issues": []})
    assert [child.name for child in tmp_path.iterdir()] == ["board.json"]
    assert path.read_text() == '{\n  "issues": []\n}\n'
