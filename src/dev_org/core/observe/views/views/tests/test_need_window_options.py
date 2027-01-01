"""A window that waits on the operator carries its need marks (TMUX-R6, issue #6408).

The operator's own tmux setup reads ``@waiting`` to box a window that waits
on them, and dev-org's ``@devorg_need`` names what it waits for. A mark left
after the answer sends the operator to a window with nothing to do; a count
that drifts from ``dev-org status`` makes the two surfaces disagree.

Each test starts its own tmux server and names its socket with ``-S`` in
every call (TMUX-R27). It opens the delivery's window as ``dev-org start``
does, draws the window's need options from the log as the view does, and
reads them back from tmux.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from dev_org.core.observe.log.log import LogRecord
from dev_org.core.observe.views.views.log_view import first_line
from dev_org.core.run.sessions.tmux import DEVORG, TmuxSessions
from dev_org.core.run.sessions.tmux.names import session_option_target, window_target

if TYPE_CHECKING:
    from collections.abc import Iterator

ISSUE = 42
START = datetime(2026, 12, 30, 9, 0, tzinfo=UTC)
NEED_KEYS = ("@devorg_need", "@waiting")


class PrivateTmux:
    """A tmux server this test started, reached only through its own socket."""

    def __init__(self, socket: str, env: dict[str, str]) -> None:
        """Bind to one socket and an environment without the operator's session."""
        self.socket = socket
        self.env = env

    def run(self, command: list[str]) -> tuple[int, str]:
        """Run one command on this server's own socket, whatever server was named (TMUX-R27)."""
        rest = command[3:] if command[1:2] in (["-L"], ["-S"]) else command[1:]
        full = ["tmux", "-S", self.socket, *rest]
        done = subprocess.run(full, capture_output=True, text=True, env=self.env, check=False)
        return done.returncode, done.stdout + done.stderr


@pytest.fixture
def private_tmux() -> Iterator[PrivateTmux]:
    """A throwaway tmux server, gone again when the test ends.

    The socket lies in a short folder under ``/tmp``: a socket path has a
    length limit of about 100 characters, which a pytest folder passes.
    """
    if shutil.which("tmux") is None:
        pytest.skip("tmux is not installed")
    socket_dir = Path(tempfile.mkdtemp(prefix="dnw-", dir=os.sep + "tmp"))
    env = {**os.environ, "TMUX_TMPDIR": str(socket_dir)}
    env.pop("TMUX", None)
    env.pop("TMUX_PANE", None)
    server = PrivateTmux(str(socket_dir / "needs.sock"), env)
    code, out = server.run(["tmux", "new-session", "-d", "-s", "probe", "-n", "x"])
    assert code == 0, f"cannot start a private tmux server: {out.strip()}"
    yield server
    server.run(["tmux", "kill-server"])
    shutil.rmtree(socket_dir, ignore_errors=True)


def _record(seq: int, event_type: str, payload: dict[str, object]) -> LogRecord:
    """One event of the delivery, a minute after the one before it."""
    return LogRecord(
        schema="dev-org.event.v1",
        seq=seq,
        event_id=f"e-{seq}",
        event_type=event_type,
        occurred_at=(START + timedelta(minutes=seq)).isoformat(),
        recorded_at=None,
        project="p",
        issue=ISSUE,
        attempt=1,
        source="loop",
        claimed=(),
        causation_id=None,
        payload=payload,
        ids={},
        word="",
        text="",
        details=(),
    )


def _log(*steps: tuple[str, dict[str, object]]) -> list[LogRecord]:
    """A delivery that started and is running, then the given steps."""
    opening: tuple[tuple[str, dict[str, object]], ...] = (
        ("delivery.started", {"external_id": f"GH-{ISSUE}"}),
        ("session.started", {}),
    )
    return [_record(seq, kind, payload) for seq, (kind, payload) in enumerate((*opening, *steps), start=1)]


def _open_window(service: TmuxSessions) -> str:
    """Open the delivery's window as ``dev-org start`` does; return its id."""
    assert service.ensure_devorg_frame() == []
    window_id, diagnostics = service.ensure_issue_window(ISSUE)
    assert diagnostics == []
    assert window_id is not None
    return window_id


def _draw(service: TmuxSessions, window_id: str, records: list[LogRecord]) -> dict[str, str]:
    """Draw the window's need options from the log, then read them back from tmux."""
    read_at = START + timedelta(minutes=len(records) + 1)
    assert service.apply_delivery_needs(window_id, records, ISSUE, read_at=read_at) == []
    held: dict[str, str] = {}
    for key in NEED_KEYS:
        code, out = service.run(
            ["tmux", "show-options", "-w", "-v", "-q", "-t", window_target(window_id), key]
        )
        assert code == 0, out
        if out.strip():
            held[key] = out.strip()
    return held


def test_a_window_waiting_on_a_question_carries_its_need_marks(private_tmux: PrivateTmux) -> None:
    """TMUX-R6: an open question sets ``@devorg_need`` to its kind and ``@waiting`` to ``box``."""
    service = TmuxSessions(run=private_tmux.run)
    window_id = _open_window(service)

    held = _draw(service, window_id, _log(("operator.asked", {"kind": "question"})))

    assert held == {"@devorg_need": "question", "@waiting": "box"}


def test_the_answer_clears_both_marks_at_the_next_draw(private_tmux: PrivateTmux) -> None:
    """TMUX-R6: once the question is answered, the next draw unsets both options."""
    service = TmuxSessions(run=private_tmux.run)
    window_id = _open_window(service)
    asked = _log(("operator.asked", {"kind": "question"}))
    assert _draw(service, window_id, asked) != {}

    answered = [*asked, _record(len(asked) + 1, "operator.answered", {"asked_event": asked[-1].event_id})]

    assert _draw(service, window_id, answered) == {}


def _waiting_windows(service: TmuxSessions) -> int:
    """How many windows of the ``devorg`` session carry ``@waiting`` now."""
    code, out = service.run(["tmux", "list-windows", "-t", f"={DEVORG}", "-F", "#{@waiting}"])
    assert code == 0, out
    return sum(1 for line in out.splitlines() if line.strip())


def test_the_sessions_count_is_line_one_of_status_with_two_needs_in_one_window(
    private_tmux: PrivateTmux,
) -> None:
    """TMUX-R6: the session's head says ``2 need you`` while only one window is marked."""
    service = TmuxSessions(run=private_tmux.run)
    window_id = _open_window(service)
    records = _log(("operator.asked", {"kind": "question"}), ("operator.asked", {"kind": "approval"}))
    assert _draw(service, window_id, records) != {}

    assert service.install_status_line(first_line(records)) == []
    code, head = service.run(
        ["tmux", "show-options", "-v", "-q", "-t", session_option_target(), "@devorg_head"]
    )

    assert code == 0, head
    assert head.strip() == first_line(records) == "2 need you"
    assert _waiting_windows(service) == 1  # the count is not a count of windows
