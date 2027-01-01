"""The leftover-process cleanup never ends tmux or its own ancestors (issue #1987).

On 15 December the ``devorg`` tmux server, which every dev-org window runs
in, was started from an engine session inside a delivery folder. It carries
the engine's owner mark and that folder as its working directory, so by
every other sign it is a leftover the delivery's cleanup would SIGKILL.
"""

from __future__ import annotations

import os
from typing import TYPE_CHECKING

from dev_org.core.delivery.workspace import processes
from dev_org.core.delivery.workspace.processes import ProcessInfo

if TYPE_CHECKING:
    import pathlib

    import pytest


def _proc(root: pathlib.Path, pid: int, *, parent: int, command: str) -> None:
    """One made-up ``/proc/<pid>`` with a command line and a parent."""
    folder = root / str(pid)
    folder.mkdir()
    (folder / "cmdline").write_bytes(command.replace(" ", "\0").encode() + b"\0")
    (folder / "stat").write_text(f"{pid} ({command.split(maxsplit=1)[0]}) S {parent} 0 0")


def _tree(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> pathlib.Path:
    """A tree: 10 is this test's parent, 20 a tmux server, 30 an engine leftover."""
    root = tmp_path / "proc"
    root.mkdir()
    me = 40
    _proc(root, 10, parent=1, command="bash -l")
    _proc(root, me, parent=10, command="python -m pytest")
    _proc(root, 20, parent=1, command="tmux new-session -d -s devorg -n status")
    _proc(root, 30, parent=1, command="uv run dev-org check")
    _proc(root, 21, parent=20, command="-bash")
    monkeypatch.setattr(processes, "_PROBE_ROOT", root)
    monkeypatch.setattr(os, "getpid", lambda: me)
    return root


def test_the_cleanup_spares_tmux_and_its_own_ancestors(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """AC1: neither the tmux server nor this process's parent is ended."""
    _tree(tmp_path, monkeypatch)
    marked = [ProcessInfo(pid=pid, command="", owner="") for pid in (10, 20, 30)]
    monkeypatch.setattr(processes, "processes_with_cwd", lambda _folder: marked)
    ended: list[int] = []
    monkeypatch.setattr(os, "kill", lambda pid, _sig: ended.append(pid))

    for info in processes.leftovers(tmp_path):
        processes.kill(info.pid)
    processes.kill(20)
    processes.kill(21)
    processes.kill(10)

    assert processes.spared(20)
    assert processes.spared(21)  # the shell in a tmux window
    assert processes.spared(10)
    assert ended == [30]


def test_a_marked_engine_process_is_still_ended(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """AC3: an ordinary leftover with the owner mark is ended, as before."""
    _tree(tmp_path, monkeypatch)
    ended: list[int] = []
    monkeypatch.setattr(os, "kill", lambda pid, _sig: ended.append(pid))

    processes.kill(30)

    assert not processes.spared(30)
    assert ended == [30]


def test_an_attempts_processes_leave_out_a_tmux_server_it_started(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Programs in a tmux window carry the attempt's mark too, but only the engine is its own (#2760)."""
    root = _tree(tmp_path, monkeypatch)
    _proc(root, 22, parent=21, command="vim notes")
    _proc(root, 31, parent=30, command="pytest")
    _proc(root, 32, parent=1, command="claude")
    marks = {20: "7.ab", 21: "7.ab", 22: "7.ab", 30: "7.ab", 31: "7.ab", 32: "8.cd"}
    for pid, mark in marks.items():
        (root / str(pid) / "environ").write_bytes(f"A=1\0DEVORG_ATTEMPT={mark}\0".encode())
    _proc(root, 33, parent=1, command="sh -c checks")
    (root / "33" / "environ").write_bytes(b"DEVORG_CHECK_ATTEMPT=7.ab\0")  # its local checks (#3004)
    assert sorted(processes.attempt_processes("a-t-GH-7-ab")) == [30, 31, 33]
    assert processes.attempt_processes("") == []
