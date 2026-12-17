"""A view of an ended delivery no longer holds the restart (issue #1302).

On 17 December the delivery for issue #1250 ended at 04.34, but its view
session ``devorg-t-GH-1250`` was still running at 04.55. The process was newer
than the loop, so the watch counted it as live and held the code-advance
restart without end. A tag now counts as live only while the trace has no
``delivery.ended`` for that issue after its last ``session.started``.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

from test_night_blockage import FRESH_AGE_S, FRESH_PID, run_leftover_restart

if TYPE_CHECKING:
    import pathlib

HELD = "code-advance restart still waiting (live delivery process)"


def _trace(tmp_path: pathlib.Path, issue: int, events: list[str]) -> None:
    """Write the test's own trace: the given events for one issue, in order."""
    lines = [json.dumps({"event_type": event, "task_id": f"t-GH-{issue}"}) for event in events]
    # Another issue's end never ends this one: its task id only shares a prefix.
    lines.append(json.dumps({"event_type": "delivery.ended", "task_id": f"t-GH-{issue}0"}))
    (tmp_path / "follow.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")


def test_a_leftover_view_of_an_ended_delivery_does_not_hold_the_restart(tmp_path: pathlib.Path) -> None:
    """A view newer than the loop, whose delivery ended, is a leftover named once."""
    _trace(tmp_path, 1250, ["session.started", "delivery.ended"])
    out = run_leftover_restart(tmp_path, tag_pid=FRESH_PID, tag_age_s=FRESH_AGE_S, issue=1250)

    lines = out.splitlines()
    assert "HANDLED" in lines, out
    assert "START" in lines, out
    assert HELD not in out
    notice = f"leftover tag process {FRESH_PID} for #1250 ignored (its delivery has ended)"
    assert out.count(notice) == 1, out  # named once, though the watch looked twice


def test_a_live_delivery_view_still_holds_the_restart(tmp_path: pathlib.Path) -> None:
    """A view whose delivery started again after an earlier end is live."""
    _trace(tmp_path, 1250, ["session.started", "delivery.ended", "session.started"])
    out = run_leftover_restart(tmp_path, tag_pid=FRESH_PID, tag_age_s=FRESH_AGE_S, issue=1250)

    lines = out.splitlines()
    assert lines.count("WAITED") == 2, out
    assert "START" not in lines, out
    assert HELD in out
    assert "leftover tag process" not in out


def test_a_view_with_no_end_in_the_trace_still_holds_the_restart(tmp_path: pathlib.Path) -> None:
    """A trace that names no end for the issue keeps its view live."""
    _trace(tmp_path, 1250, ["session.started"])
    out = run_leftover_restart(tmp_path, tag_pid=FRESH_PID, tag_age_s=FRESH_AGE_S, issue=1250)

    assert HELD in out
    assert "leftover tag process" not in out
