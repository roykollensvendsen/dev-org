"""Three deliveries side by side: one's start or end leaves the others alone (TMUX-R24, issue #6429).

The two-window case is proven in ``test_other_windows_untouched.py``; this
file adds a third lane and the end that the views decide from the log. A
start opens its window, draws it and writes the options its log sets, as
``dev-org start`` and its view do. An end records ``cleanup.done``, the
views call that delivery ended, and the loop's tick keeps only the issues
still running. Each test starts its own tmux server and names its socket
with ``-S`` in every call (TMUX-R27).
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING

from dev_org.core.observe.log.log import LogRecord
from dev_org.core.observe.views.views.tests.test_other_windows_untouched import (
    FIRST,
    SECOND,
    _picture,
    _running_first,
    _start,
    _tick,
    _window_ids,
    private_tmux,
)
from dev_org.core.observe.views.views.windows import delivery_ended, opens_window
from dev_org.core.run.sessions.tmux import TmuxSessions

if TYPE_CHECKING:
    from dev_org.core.observe.views.views.tests.test_other_windows_untouched import PrivateTmux

__all__ = ["private_tmux"]

#: The delivery that starts beside the two already open.
THIRD = 15

#: When the views read the log in these tests.
READ_AT = datetime(2026, 12, 31, 12, 0, tzinfo=UTC)


def _record(seq: int, issue: int, event_type: str) -> LogRecord:
    """One event of one delivery, in the shape the log keeps."""
    return LogRecord(
        schema="dev-org.event.v1",
        seq=seq,
        event_id=f"e-{seq}",
        event_type=event_type,
        occurred_at=datetime(2026, 12, 31, 11, seq % 60, tzinfo=UTC).isoformat(),
        recorded_at=None,
        project="p",
        issue=issue,
        attempt=1,
        source="loop",
        claimed=(),
        causation_id=None,
        payload={"external_id": f"GH-{issue}"},
        ids={},
        word="",
        text="",
        details=(),
    )


def _log(*steps: tuple[int, str]) -> list[LogRecord]:
    """The log of every delivery, one record per ``(issue, event)`` step."""
    return [_record(seq, issue, kind) for seq, (issue, kind) in enumerate(steps, start=1)]


def _draw(service: TmuxSessions, window_id: str, records: list[LogRecord], issue: int) -> None:
    """One redraw of a delivery's view: the options its log sets on its window."""
    assert service.apply_delivery_needs(window_id, records, issue, read_at=READ_AT) == []


def _running(records: list[LogRecord], issues: tuple[int, ...]) -> list[int]:
    """The issues whose window is open and whose delivery has not ended."""
    return [i for i in issues if opens_window(records, i) and not delivery_ended(records, i)]


def _two_running(service: TmuxSessions) -> tuple[str, str]:
    """The first two deliveries' windows, the first drawn, split and waiting on the operator."""
    first = _running_first(service)
    second = _start(service, SECOND)
    assert service.write_window_drawn(second, "running", "●", drawn_at=1_700_000_100) == []
    return first, second


def test_a_third_start_leaves_both_open_windows_as_they_were(private_tmux: PrivateTmux) -> None:
    """TMUX-R24: name, index, panes and options of both open windows stay the same."""
    service = TmuxSessions(run=private_tmux.run)
    first, second = _two_running(service)
    before = {first: _picture(service, first), second: _picture(service, second)}

    records = _log((FIRST, "delivery.started"), (SECOND, "delivery.started"), (THIRD, "delivery.started"))
    third = _start(service, THIRD)
    _draw(service, third, records, THIRD)
    _tick(service, _running(records, (FIRST, SECOND, THIRD)))

    assert third not in before
    assert {first: _picture(service, first), second: _picture(service, second)} == before


def test_ending_and_cleaning_up_one_leaves_the_other_as_it_was(private_tmux: PrivateTmux) -> None:
    """TMUX-R24: the ended delivery's last redraw and the tick after it close only its window."""
    service = TmuxSessions(run=private_tmux.run)
    first, second = _two_running(service)
    before = _picture(service, first)
    others = _window_ids(service) - {second}

    records = _log(
        (FIRST, "delivery.started"),
        (SECOND, "delivery.started"),
        (SECOND, "delivery.ended"),
        (SECOND, "cleanup.done"),
    )
    _draw(service, second, records, SECOND)
    live = _running(records, (FIRST, SECOND))
    _tick(service, live)

    assert live == [FIRST]
    assert _window_ids(service) == others
    assert _picture(service, first) == before


def test_a_start_and_an_end_beside_others_name_only_the_test_socket(private_tmux: PrivateTmux) -> None:
    """TMUX-R27: every call of a third start and of an end carries ``-S`` and this server's socket."""
    service = TmuxSessions(run=private_tmux.run)
    _first, second = _two_running(service)
    records = _log(
        (FIRST, "delivery.started"),
        (SECOND, "delivery.started"),
        (SECOND, "cleanup.done"),
        (THIRD, "delivery.started"),
    )
    third = _start(service, THIRD)
    _draw(service, third, records, THIRD)
    _draw(service, second, records, SECOND)
    _tick(service, _running(records, (FIRST, SECOND, THIRD)))

    assert len(private_tmux.sent) > 1
    wrong = [call for call in private_tmux.sent if call[:3] != ["tmux", "-S", private_tmux.socket]]
    assert wrong == []
