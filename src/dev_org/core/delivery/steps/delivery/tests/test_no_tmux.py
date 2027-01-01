"""A delivery goes on where tmux is not installed at all (TMUX-R28, TMUX-R30, issue #6247).

Issue #6214 proved that a delivery goes on when tmux refuses its window. These
tests take tmux off the path entirely and run the delivery entry with its real
view steps: the view at the start and the removal at the end. The delivery
reaches its pull request, and the missing tmux is written to the log once for
the whole run, however many deliveries it holds.
"""

from __future__ import annotations

import os
import pathlib
import shutil
import threading
from typing import TYPE_CHECKING

from test_delivery_entry import _entry, _RecordingRunner

from dev_org.core.run.sessions import tmux_ending
from dev_org.service import settings
from dev_org.service.delivery import delivery_wiring
from dev_org.service.journal.sinks import loop_journal
from dev_org.service.loop import tmux_view

if TYPE_CHECKING:
    import argparse

    import pytest


def _path_without_tmux(shadow: pathlib.Path) -> str:
    """The current ``PATH`` where a folder holding ``tmux`` is replaced by one without it.

    Every other tool in that folder, such as ``git``, is linked into ``shadow``,
    so the delivery still finds what it needs and only tmux is gone. Several
    folders may hold tmux (``/bin`` and ``/usr/bin`` on a merged system), and a
    tool may be a dangling link, so a name already linked is never linked again.
    """
    shadow.mkdir()
    folders = []
    for entry in os.environ.get("PATH", "").split(os.pathsep):
        folder = pathlib.Path(entry)
        if not (folder / "tmux").exists():
            folders.append(entry)
            continue
        _link_tools_but_tmux(folder, shadow)
        folders.append(str(shadow))
    return os.pathsep.join(folders)


def _link_tools_but_tmux(folder: pathlib.Path, shadow: pathlib.Path) -> None:
    """Link every tool of ``folder`` but tmux into ``shadow``, skipping names it already holds."""
    for tool in folder.iterdir():
        link = shadow / tool.name
        if tool.name == "tmux" or link.is_symlink():
            continue
        link.symlink_to(tool)


def _without_tmux(monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path) -> list[dict[str, object]]:
    """Take tmux off the path, start a fresh run, and return the log the run writes."""
    monkeypatch.setenv("PATH", _path_without_tmux(tmp_path / "bin-without-tmux"))
    monkeypatch.setenv("TMUX_TMPDIR", str(tmp_path / "tmux-sockets"))
    monkeypatch.delenv("TMUX", raising=False)
    monkeypatch.setattr(tmux_ending, "MISSING", tmux_ending.MissingReport())
    log: list[dict[str, object]] = []
    monkeypatch.setattr(loop_journal, "journal_trace_record", log.append)
    return log


def _wire_entry(monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path) -> argparse.Namespace:
    """The delivery entry with doubles for board and engine, and the real tmux steps."""
    entry = _entry(monkeypatch, tmp_path, runner=_RecordingRunner)
    args: argparse.Namespace = entry[0]
    monkeypatch.setattr(settings, "engine_model", lambda: "engy/model")
    # _entry silences the start view; put the real one back so it meets no tmux.
    monkeypatch.setattr(delivery_wiring, "apply_tmux_view", tmux_view.apply_tmux_view)
    return args


def test_a_delivery_without_tmux_reaches_its_pull_request(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """With no ``tmux`` on the path, the delivery ends with its pull request and exit 0."""
    log = _without_tmux(monkeypatch, tmp_path)
    args = _wire_entry(monkeypatch, tmp_path)
    assert shutil.which("tmux") is None

    code = delivery_wiring.deliver_issue(args, external_id="GH-6247")

    assert code == 0
    assert "GH-6247 -> PR #PR-1 on devorg-branch" in capsys.readouterr().out
    assert not [record for record in log if record["event_type"] == tmux_ending.SESSION_LEFT]


def test_a_missing_tmux_is_logged_once_for_the_whole_run(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Three deliveries in one run write one ``tmux.missing`` record, and nothing else of tmux."""
    log = _without_tmux(monkeypatch, tmp_path)
    args = _wire_entry(monkeypatch, tmp_path)

    codes = [delivery_wiring.deliver_issue(args, external_id=f"GH-{n}") for n in (6247, 6248, 6249)]

    assert codes == [0, 0, 0]
    tmux_events = [record["event_type"] for record in log if str(record["event_type"]).startswith("tmux.")]
    assert tmux_events == [tmux_ending.TMUX_MISSING]


def test_lanes_ending_together_still_log_one_missing_record(monkeypatch: pytest.MonkeyPatch) -> None:
    """Deliveries ending at once on several lanes (threads) of one run still write one record."""
    log: list[dict[str, object]] = []
    monkeypatch.setattr(tmux_ending, "MISSING", tmux_ending.MissingReport())

    def end(n: int) -> None:
        tmux_ending.remove_ended_view(
            f"t-GH-{n}", remove=lambda _name: None, journal=log.append, present=lambda: False
        )

    lanes = [threading.Thread(target=end, args=(n,)) for n in range(8)]
    for lane in lanes:
        lane.start()
    for lane in lanes:
        lane.join()

    assert [record["event_type"] for record in log] == [tmux_ending.TMUX_MISSING]


def test_two_folders_with_tmux_and_a_dangling_link_are_shadowed_once(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A merged ``/bin`` and ``/usr/bin``, each with tmux and a dangling link, as on CI."""
    for name in ("bin", "usr-bin"):
        folder = tmp_path / name
        folder.mkdir()
        (folder / "tmux").touch()
        (folder / "git").touch()
        (folder / "gone").symlink_to(tmp_path / "nowhere")
    monkeypatch.setenv("PATH", os.pathsep.join([str(tmp_path / "bin"), str(tmp_path / "usr-bin")]))

    path = _path_without_tmux(tmp_path / "shadow")

    shadow = tmp_path / "shadow"
    assert path.split(os.pathsep) == [str(shadow), str(shadow)]
    assert sorted(tool.name for tool in shadow.iterdir()) == ["git", "gone"]


def test_a_run_with_tmux_writes_no_missing_record(monkeypatch: pytest.MonkeyPatch) -> None:
    """Where tmux is installed, the removal runs and nothing says it is missing."""
    log: list[dict[str, object]] = []
    removed: list[str] = []
    report = tmux_ending.MissingReport()
    monkeypatch.setattr(tmux_ending, "MISSING", report)

    def remove(name: str) -> str | None:
        removed.append(name)
        return None

    tmux_ending.remove_ended_view("t-GH-6247", remove=remove, journal=log.append, present=lambda: True)

    assert removed == ["devorg-t-GH-6247"]
    assert log == []
    assert report.reported is False
