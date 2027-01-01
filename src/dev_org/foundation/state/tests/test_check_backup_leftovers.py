"""A check killed mid-run leaves no whole copy of the progress log behind (issue #5780)."""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import time
from typing import TYPE_CHECKING

from dev_org.foundation.state import trace_file

if TYPE_CHECKING:
    import pathlib

TWO_HOURS = 2 * 3600

# Enter the check's own keeper of the log, say so, and wait to be terminated.
_RUNNING_CHECK = """
import sys, time, pathlib
from dev_org.entries.commands import check
with check._trace_kept(pathlib.Path(sys.argv[1])):
    print("ready", flush=True)
    time.sleep(60)
"""


def _aged(path: pathlib.Path, seconds: int) -> None:
    """Set ``path``'s last write back by ``seconds``."""
    then = time.time() - seconds
    os.utime(path, (then, then))


def _copies(trace: pathlib.Path) -> list[pathlib.Path]:
    return sorted(trace.parent.glob(trace.name + ".check-bak.*"))


def test_start_step_removes_an_old_prefix_copy_and_keeps_a_differing_one(tmp_path: pathlib.Path) -> None:
    trace = tmp_path / "follow.jsonl"
    trace.write_text('{"a": 1}\n{"b": 2}\n', encoding="utf-8")
    prefix = tmp_path / "follow.jsonl.check-bak.prefix"
    prefix.write_text('{"a": 1}\n', encoding="utf-8")
    differing = tmp_path / "follow.jsonl.check-bak.differs"
    differing.write_text('{"lost": 0}\n', encoding="utf-8")
    _aged(prefix, TWO_HOURS)
    _aged(differing, TWO_HOURS)

    removed = trace_file.sweep_leftovers(trace, now=time.time())

    assert removed == [prefix]
    assert _copies(trace) == [differing]


def test_start_step_keeps_a_young_prefix_copy_of_a_running_check(tmp_path: pathlib.Path) -> None:
    trace = tmp_path / "follow.jsonl"
    trace.write_text('{"a": 1}\n', encoding="utf-8")
    young = tmp_path / "follow.jsonl.check-bak.young"
    young.write_text('{"a": 1}\n', encoding="utf-8")

    assert trace_file.sweep_leftovers(trace, now=time.time()) == []
    assert _copies(trace) == [young]


def test_terminated_check_merges_its_copy_back_and_removes_it(tmp_path: pathlib.Path) -> None:
    trace = tmp_path / "follow.jsonl"
    trace.write_text('{"a": 1}\n', encoding="utf-8")
    running = subprocess.Popen(
        [sys.executable, "-c", _RUNNING_CHECK, str(trace)], stdout=subprocess.PIPE, text=True
    )
    assert running.stdout is not None
    assert running.stdout.readline().strip() == "ready"
    assert len(_copies(trace)) == 1
    with trace.open("a", encoding="utf-8") as handle:
        handle.write('{"b": 2}\n')

    running.send_signal(signal.SIGTERM)

    assert running.wait(timeout=30) == 128 + signal.SIGTERM
    assert _copies(trace) == []
    assert trace.read_text(encoding="utf-8").splitlines() == ['{"a": 1}', '{"b": 2}']
