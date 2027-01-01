"""Writes ``delivery.quiet`` once for each silence of a running attempt (DEL-R18, issue #5477).

On every look the loop asks the caller when each running delivery last
showed a sign of life. Ten minutes without one write a single
``delivery.quiet``; the record itself is no sign of life, so it is never
written twice for one silence. The next sign of life ends the silence, and
a new one counts anew. Silence never ends or stops a delivery here: the
watch only writes the record.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from dev_org.core.observe.log.log import QUIET_S

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable

    from dev_org.model.board.board import BoardIssue

#: The trace event written once for each silence of a running attempt.
QUIET_EVENT = "delivery.quiet"


@dataclass(frozen=True)
class LastSign:
    """A delivery's newest sign of life, and the attempt that gave it, when known."""

    at: datetime
    attempt_id: str = ""


def _wall_clock() -> datetime:
    """The time now, in UTC."""
    return datetime.now(UTC)


@dataclass
class QuietWatch:
    """The caller's reader of signs of life, and the silences already written.

    ``last_sign`` returns a delivery's newest sign of life, or None when it
    has shown none yet. ``now`` is the clock, so tests need not wait.
    """

    last_sign: Callable[[BoardIssue], LastSign | None]
    now: Callable[[], datetime] = _wall_clock
    #: Issue -> the sign of life whose silence was written, one entry per silence.
    _written: dict[str, datetime] = field(default_factory=dict)

    def look(self, issues: Iterable[BoardIssue], emit: Callable[[str, dict[str, object]], None]) -> None:
        """Write ``delivery.quiet`` for each running delivery whose new silence reached ten minutes."""
        running = list(issues)
        for issue in running:
            self._look_at(issue, emit)
        ids = {issue.external_id for issue in running}
        for gone in set(self._written) - ids:
            del self._written[gone]

    def _look_at(self, issue: BoardIssue, emit: Callable[[str, dict[str, object]], None]) -> None:
        try:
            sign = self.last_sign(issue)
        except OSError, ValueError:  # an unreadable trace writes nothing, and never stops the loop
            return
        if sign is None:
            return
        silent_s = int((self.now() - sign.at).total_seconds())
        if silent_s < QUIET_S:
            self._written.pop(issue.external_id, None)  # a sign of life ended the silence
            return
        if self._written.get(issue.external_id) == sign.at:
            return  # this silence already has its record
        self._written[issue.external_id] = sign.at
        emit(QUIET_EVENT, quiet_payload(issue, sign, silent_s))


def quiet_payload(issue: BoardIssue, sign: LastSign, silent_s: int) -> dict[str, object]:
    """What ``delivery.quiet`` carries: the issue, the attempt, and how long it was silent."""
    return {
        "external_id": issue.external_id,
        "title": issue.title,
        "attempt_id": sign.attempt_id,
        "silent_s": silent_s,
        "last_sign_at": sign.at.isoformat(),
    }


__all__ = ["QUIET_EVENT", "LastSign", "QuietWatch", "quiet_payload"]
