"""The watched overview still counts what the trace said rounds ago (issue #5614).

``dev-org status --watch`` reads only the new trace lines each round. A pause
written before the last round fell out of line 1, so the window and
``dev-org status`` named different counts.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

from dev_org.core.observe.views.views.needs import refusal_lines
from dev_org.entries.commands.status.standing_trace import StandingTrace
from dev_org.foundation.state.trace_records.trace import RawTraceTail

if TYPE_CHECKING:
    from pathlib import Path

_PAUSED: dict[str, object] = {
    "event_type": "loop.paused",
    "payload": {"reason": "no_credit", "error": "no credit left", "asks": "top up"},
}


def _write(trace: Path, *records: dict[str, object]) -> None:
    """Append the records to the trace, one line each."""
    with trace.open("a", encoding="utf-8") as handle:
        handle.writelines(json.dumps(record) + "\n" for record in records)


def test_a_standing_pause_is_counted_until_the_loop_resumes(tmp_path: Path) -> None:
    """The pause counts in every round after the one that read it, and ends with the resume."""
    trace = tmp_path / "follow.jsonl"
    standing = StandingTrace(RawTraceTail(trace))
    _write(trace, _PAUSED)
    assert refusal_lines(standing.read())
    _write(trace, {"event_type": "loop.skipped"})
    assert refusal_lines(standing.read())
    _write(trace, {"event_type": "loop.resumed"})
    assert refusal_lines(standing.read()) == []


def test_only_the_records_the_overview_reads_are_kept(tmp_path: Path) -> None:
    """The many records line 1 never counts are not held between the rounds."""
    trace = tmp_path / "follow.jsonl"
    stall: dict[str, object] = {"event_type": "flow.stalled", "payload": {"rule": "queue", "subject": "#7"}}
    _write(trace, {"event_type": "loop.skipped"}, stall, {"event_type": "merge.pass_timed"})
    assert StandingTrace(RawTraceTail(trace)).read() == [stall]
