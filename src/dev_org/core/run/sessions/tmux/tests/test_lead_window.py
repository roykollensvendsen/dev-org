"""The lead session gets one ``lead`` window above 99, and loses it with its record (TMUX-R31, issue #6347).

Each tmux test starts a throwaway server on its own ``-S`` socket (TMUX-R27)
and puts the ``devorg`` session in order the way the loop's tick does: the
frame and delivery windows first, then the lead window. The test of a missing
tmux runs the loop's real tick with an empty ``PATH`` (TMUX-R28, TMUX-R30).
"""

from __future__ import annotations

import json
import os
import pathlib
import shutil
import subprocess
import tempfile
from typing import TYPE_CHECKING

import pytest

from dev_org.core.run.sessions import tmux
from dev_org.core.run.sessions.tmux import DEVORG, TmuxSessions
from dev_org.service.journal.sinks import loop_journal
from dev_org.service.loop.loop_wiring.tmux import _lead_recorded as lead_recorded
from dev_org.service.loop.loop_wiring.tmux import _tmux_tick as tick

if TYPE_CHECKING:
    from collections.abc import Iterator

#: What every pane shows in these tests: a pane that simply waits.
_WAIT = "sleep 60"


class Server:
    """A throwaway tmux server reached only through its own ``-S`` socket."""

    def __init__(self, socket: pathlib.Path) -> None:
        """Bind to ``socket`` with an environment that cannot lead to another server."""
        self.socket = str(socket)
        self.env = {**os.environ, "TMUX_TMPDIR": str(socket.parent)}
        self.env.pop("TMUX", None)
        self.env.pop("TMUX_PANE", None)
        self.seen: list[list[str]] = []

    def tmux(self, *args: str) -> tuple[int, str]:
        """Run one tmux command on this server's socket alone, and remember it."""
        argv = ["tmux", "-S", self.socket, *args]
        self.seen.append(argv)
        done = subprocess.run(argv, capture_output=True, text=True, env=self.env, check=False)
        return done.returncode, done.stdout + done.stderr

    def sessions(self) -> TmuxSessions:
        """dev-org's session service with every command sent to this socket."""
        commands = {"status": _WAIT, "loop": _WAIT, "lead": _WAIT}
        return TmuxSessions(run=lambda command: self.tmux(*command[1:]), window_commands=commands)

    def put_in_order(self, issues: list[int], *, lead_recorded: bool) -> list[str]:
        """Put the session in order as the loop's tick does; return the diagnostics."""
        service = self.sessions()
        diagnostics = service.reconcile(issues)[1]
        return diagnostics + service.order_lead_window(lead_recorded=lead_recorded)

    def windows(self) -> list[tuple[str, str, str, str, str]]:
        """The ``devorg`` session's windows as ``(index, name, mark, role, issue)``."""
        fmt = "#{window_index}|#{window_name}|#{@devorg}|#{@devorg_view}|#{@devorg_issue}"
        code, out = self.tmux("list-windows", "-t", f"={DEVORG}", "-F", fmt)
        assert code == 0, out
        rows = [tuple(line.split("|")) for line in out.splitlines() if line]
        return [(row[0], row[1], row[2], row[3], row[4]) for row in rows]


@pytest.fixture
def server() -> Iterator[Server]:
    """A private server with a holding session, closed again when the test ends.

    The socket sits in a short folder under ``/tmp``, since a socket path has
    a short length limit.
    """
    if shutil.which("tmux") is None:
        pytest.skip("tmux is not installed")
    folder = pathlib.Path(tempfile.mkdtemp(prefix="lw-", dir="/tmp"))
    own = Server(folder / "lw.sock")
    code, out = own.tmux("new-session", "-d", "-s", "probe", "-n", "x")
    assert code == 0, f"cannot start a private tmux server: {out.strip()}"
    yield own
    own.tmux("kill-server")
    shutil.rmtree(folder, ignore_errors=True)


def _lead_rows(server: Server) -> list[tuple[str, str, str, str, str]]:
    """Only the windows named ``lead``."""
    return [row for row in server.windows() if row[1] == "lead"]


def _with_base_index(server: Server, base_index: str, issues: list[int]) -> list[str]:
    """Put the session in order twice under ``base_index``, with a lead; restore the old value."""
    found = server.tmux("show-options", "-g", "-v", "base-index")[1].strip()
    server.tmux("set-option", "-g", "base-index", base_index)
    try:
        return server.put_in_order(issues, lead_recorded=True) + server.put_in_order(
            issues, lead_recorded=True
        )
    finally:
        server.tmux("set-option", "-g", "base-index", found)


@pytest.mark.parametrize(
    ("base_index", "issues", "lead_index"),
    [("0", [100], "101"), ("1", [100], "101"), ("100", [7], "100")],
)
def test_a_recorded_lead_gets_one_marked_lead_window_at_the_first_free_index_above_99(
    server: Server, base_index: str, issues: list[int], lead_index: str
) -> None:
    """One ``lead`` window, marked ``@devorg``, at the first index above 99 no window holds."""
    assert _with_base_index(server, base_index, issues) == []
    assert _lead_rows(server) == [(lead_index, "lead", "1", "lead", "")]


def test_a_gone_lead_record_closes_the_lead_window_and_no_other(server: Server) -> None:
    """The next put-in-order after the record is gone closes ``lead`` and keeps the rest."""
    assert server.put_in_order([7], lead_recorded=True) == []
    before = [row for row in server.windows() if row[1] != "lead"]
    assert len(_lead_rows(server)) == 1
    assert server.put_in_order([7], lead_recorded=False) == []
    assert _lead_rows(server) == []
    assert server.windows() == before
    assert all(argv[1:3] == ["-S", server.socket] for argv in server.seen)


def test_a_missing_tmux_makes_the_lead_step_a_no_op_reported_once(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With a lead recorded and no tmux on the path, the tick calls nothing and says so once."""
    records: list[dict[str, object]] = []
    monkeypatch.setattr(tmux, "MISSING", tmux.MissingTmux())
    monkeypatch.setattr(loop_journal, "journal_trace_record", records.append)
    monkeypatch.setenv("TMUX_TMPDIR", str(tmp_path / "sockets"))
    monkeypatch.setenv("DEVORG_STATE_DIR", str(tmp_path / "state"))
    (tmp_path / "bin").mkdir()
    monkeypatch.setenv("PATH", str(tmp_path / "bin"))
    lead = tmp_path / "state" / "voice" / "lead.json"
    lead.parent.mkdir(parents=True)
    lead.write_text(json.dumps({"kind": "opencode", "address": "ses_1"}), encoding="utf-8")
    assert lead_recorded() is True
    tick()
    tick()
    assert [record["event_type"] for record in records] == [tmux.TMUX_MISSING]
