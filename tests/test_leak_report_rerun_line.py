"""The leak report prints the command that reruns a change's suspects (DEL-R38, issue #5083)."""

from __future__ import annotations

import pathlib
import shlex
import subprocess
import sys
from typing import TYPE_CHECKING

import live_state_writes as writes
from test_rerun_suspects import _SUSPECTS

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

import pytest

_SCRIPT = pathlib.Path(__file__).parent.parent / "scripts" / "rerun_suspects.py"

#: Enough long suspect names that the command must wrap.
_MANY = tuple(f"tests/test_folder_writes_somewhere.py::test_case_number_{n}" for n in range(4))


@pytest.fixture(autouse=True)
def _fresh_records() -> Iterator[None]:
    """Each test drives the report from empty records and clears its stand-ins after.

    A clean suite records nothing, so clearing leaves the session report at none.
    """
    writes.begin_session()
    yield
    writes.begin_session()


def _rerun_block(report: str) -> list[str]:
    """The report's rerun lines: the one that starts the command and its continuations."""
    lines = report.splitlines()
    starts = [i for i, line in enumerate(lines) if line.startswith("  " + writes.RERUN_COMMAND)]
    if not starts:
        return []
    block = lines[starts[0] :]
    end = next(i for i, line in enumerate(block) if not line.endswith("\\"))
    return block[: end + 1]


def test_two_suspects_print_one_wrapped_runnable_command() -> None:
    writes.record_outside("created", "/home/op/.config/dev-org/x.json", None, suspects=_MANY)
    block = _rerun_block(writes.render())
    assert len(block) > 1
    assert all(len(line) <= 80 for line in block)
    assert all(line.endswith(" \\") for line in block[:-1])
    words = shlex.split(" ".join(line.removesuffix("\\") for line in block))
    assert words == [*writes.RERUN_COMMAND.split(), "/home/op/.config/dev-org/x.json", *sorted(_MANY)]


def test_one_named_writer_or_a_clean_report_prints_no_rerun() -> None:
    assert _rerun_block(writes.render()) == []
    writes.record_outside("created", "/home/op/x.json", None, suspects=_MANY)
    writes.name_writer("/home/op/x.json", _MANY[0], "")
    assert writes.RERUN_COMMAND not in writes.render()


def test_one_suspect_prints_no_rerun() -> None:
    writes.record_outside("created", "/home/op/x.json", "tests/test_a.py::test_one")
    assert writes.RERUN_COMMAND not in writes.render()


def test_the_printed_command_names_the_writer(tmp_path: Path) -> None:
    watched = tmp_path / "watched"
    watched.mkdir()
    (tmp_path / "test_fake.py").write_text(_SUSPECTS.format(watched=str(watched)), encoding="utf-8")
    suspects = ("test_fake.py::test_reader", "test_fake.py::test_writer")
    writes.record_outside("created", str(watched), None, suspects=suspects)
    command = shlex.split(" ".join(line.removesuffix("\\") for line in _rerun_block(writes.render())))
    assert command[:4] == ["uv", "run", "python", "scripts/rerun_suspects.py"]
    run = [sys.executable, str(_SCRIPT), *command[4:]]
    done = subprocess.run(run, cwd=tmp_path, capture_output=True, text=True, check=True, timeout=120)
    assert done.stdout.splitlines()[-1] == "changed by: test_fake.py::test_writer"
