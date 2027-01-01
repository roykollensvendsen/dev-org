"""``dev-org doctor`` names a loop that runs from a development checkout (issue #6167, DEL-R35).

Each test writes the loop's start records into the follow trace of a
temporary config folder and runs the real ``doctor`` command, its other
rows held by the doctor story, so nothing reads the operator's own folders
(DEL-R38).
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

from dev_org import cli
from dev_org.entries.commands.doctor import loop_copy
from dev_org.entries.commands.status.tests import test_cli_show as story
from dev_org.service import settings

if TYPE_CHECKING:
    from pathlib import Path

    import pytest


def _start(trace: Path, kind: str, path: str) -> None:
    """Append one ``loop.started`` record naming the copy the loop ran from."""
    payload = {"install_kind": kind, "install_path": path, "install_commit": None}
    with trace.open("a", encoding="utf-8") as out:
        out.write(json.dumps({"event_type": "loop.started", "payload": payload}) + "\n")


def _doctor(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> tuple[int, list[str]]:
    """Run ``dev-org doctor`` on the held story with the trace in ``tmp_path``; its code and lines."""
    story.hold_story(monkeypatch)
    monkeypatch.setattr(story.doctor_module, "loop_copy_row", loop_copy.loop_copy_row)
    monkeypatch.setattr(settings, "CONFIG_DIR", tmp_path)
    code = cli.main(["doctor"])
    return code, capsys.readouterr().out.splitlines()


def _copy_lines(lines: list[str]) -> list[str]:
    """The copy row's own line and the three after it: its wrapped text, fix and command."""
    start = [line.startswith("  copy ") for line in lines].index(True)
    return lines[start : start + 4]


def _words(lines: list[str]) -> str:
    """The lines' words joined by single spaces, so a wrapped row reads as one."""
    return " ".join(" ".join(lines).split())


def test_a_loop_from_a_checkout_fails_with_its_folder_and_the_install_command(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    trace = tmp_path / "follow.jsonl"
    _start(trace, "installed", "/opt/dev-org/old")
    _start(trace, "checkout", "/home/op/dev-org")
    code, lines = _doctor(monkeypatch, capsys, tmp_path)
    block = _copy_lines(lines)
    assert block[0].split()[:2] == ["copy", "FAIL"]
    assert "FAIL the loop runs from a development checkout at /home/op/dev-org" in _words(block)
    assert f"  {loop_copy.INSTALL_COMMAND}" in block
    assert sum(line.startswith("  copy ") for line in lines) == 1
    assert lines[0] == "all 14 in place, 1 note, 1 failing"
    assert code == 0


def test_a_loop_from_an_installed_copy_is_ok_and_keeps_the_exit_code(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    trace = tmp_path / "follow.jsonl"
    _start(trace, "checkout", "/home/op/dev-org")
    _start(trace, "installed", "/opt/dev-org/lib/dev_org")
    code, lines = _doctor(monkeypatch, capsys, tmp_path)
    assert _words(_copy_lines(lines)[:2]).startswith(
        "copy ok the loop runs an installed version at /opt/dev-org/lib/dev_org"
    )
    assert lines[0] == "all 14 in place, 1 note"
    assert code == 0


def test_no_loop_started_says_so_and_keeps_the_exit_code(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    code, lines = _doctor(monkeypatch, capsys, tmp_path)
    assert "  copy        ok    no loop has started yet" in lines
    assert lines[0] == "all 14 in place, 1 note"
    assert code == 0


def test_the_trace_read_is_the_temporary_one(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    """The row reads the trace under the config folder the test set, never the operator's (DEL-R38)."""
    read: list[Path] = []
    monkeypatch.setattr(loop_copy.service, "records_of", lambda path, _kinds: read.append(path) or [])
    monkeypatch.setattr(loop_copy.service, "iter_trace", lambda path: read.append(path) or iter(()))
    _doctor(monkeypatch, capsys, tmp_path)
    assert read
    assert set(read) == {tmp_path / "follow.jsonl"}
