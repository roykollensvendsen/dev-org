"""The loop's tmux tick finds dev-org's own tmux server (issue #5119).

The tick asked whether a tmux server was up by looking for a file named
``default`` straight in the temporary folder. tmux keeps its sockets one level
down, in ``tmux-<uid>/``, and dev-org's views live on their own server named
``devorg-tmux``, so the check was always false and the tick never ran: the
windows of finished deliveries were never closed, 1796 of them by 27.12.
"""

from __future__ import annotations

import os
import socket
from typing import TYPE_CHECKING

from dev_org.service.loop.loop_wiring import tmux as loop_tmux

if TYPE_CHECKING:
    from pathlib import Path

    import pytest

#: The check under test; private, as the tick is its only caller.
server_up = loop_tmux._tmux_server_up  # noqa: SLF001


def _listen(path: Path, monkeypatch: pytest.MonkeyPatch) -> socket.socket:
    """Listen on a socket at ``path``, bound by its short name from inside its folder.

    A socket's full path may hold only about 108 bytes, and the checks run in
    deep temporary folders, so the socket is bound relative to its own folder.
    """
    path.parent.mkdir(parents=True)
    monkeypatch.chdir(path.parent)
    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    server.bind(path.name)
    return server


def test_the_tick_sees_the_devorg_server_socket(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A socket at ``<TMUX_TMPDIR>/tmux-<uid>/devorg-tmux`` counts as the server being up."""
    monkeypatch.setenv("TMUX_TMPDIR", str(tmp_path))
    server = _listen(tmp_path / f"tmux-{os.getuid()}" / "devorg-tmux", monkeypatch)
    try:
        assert server_up() is True
    finally:
        server.close()


def test_the_operators_default_server_does_not_count(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Only dev-org's own server counts; the operator's ``default`` server is not dev-org's."""
    monkeypatch.setenv("TMUX_TMPDIR", str(tmp_path))
    server = _listen(tmp_path / f"tmux-{os.getuid()}" / "default", monkeypatch)
    try:
        assert server_up() is False
    finally:
        server.close()


def test_no_socket_means_no_server(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """With no socket folder at all the tick leaves tmux alone and starts nothing."""
    monkeypatch.setenv("TMUX_TMPDIR", str(tmp_path))
    assert server_up() is False
