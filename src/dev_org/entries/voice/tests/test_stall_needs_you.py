"""An open merge-side stall shows in Needs you, with its rule and age (issue #4814, epic #1605)."""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace
from typing import TYPE_CHECKING, cast

from dev_org.core.observe.views.views import needs as core_needs
from dev_org.entries.commands.status.render import stall_needs_lines
from dev_org.entries.voice.say import needs as voice_needs
from dev_org.entries.voice.say.common import _Opts
from dev_org.entries.voice.say.status import _needs_me_say

if TYPE_CHECKING:
    from dev_org.entries.commands.status.gather import Overview

NOW = datetime(2026, 12, 26, 12, 0, tzinfo=UTC)
RULE = "green-unarmed"


def _record(kind: str, when: str, **payload: object) -> dict[str, object]:
    """One trace record of the given kind."""
    return {"event_type": kind, "occurred_at": when, "payload": payload}


def _overview(records: list[dict[str, object]]) -> Overview:
    """The fields of an overview the stall lines read, with an empty stall watch memory."""
    return cast("Overview", SimpleNamespace(trace_records=records, now=NOW, remembered_stalls=list))


def _stalled(subject: str = "PR #12", blocker: str = "") -> dict[str, object]:
    """A stall opened 95 minutes before NOW."""
    return _record(
        "flow.stalled", "2026-12-26T10:25:00+00:00", rule=RULE, subject=subject, blocked_by=blocker
    )


def test_an_open_stall_is_listed_in_needs_you() -> None:
    lines = stall_needs_lines(_overview([_stalled()]))
    assert lines == ["  1 stall waits on you", "  PR #12  stalled: green-unarmed, 95 min"]


def test_a_relieved_stall_leaves_needs_you() -> None:
    relieved = [
        _stalled("PR #12", blocker="PR #11"),
        _record("flow.relieved", "2026-12-26T11:00:00+00:00", blocked_by="PR #11"),
    ]
    cleared = [
        _stalled(),
        _record("flow.unstalled", "2026-12-26T11:00:00+00:00", rule=RULE, subject="PR #12"),
    ]
    assert stall_needs_lines(_overview(relieved)) == []
    assert stall_needs_lines(_overview(cleared)) == []
    assert stall_needs_lines(_overview([])) == []


def test_a_stall_reads_the_same_on_status_and_voice() -> None:
    stalls = core_needs.open_stalls([_stalled(), _stalled("PR #13")], NOW)
    shown = [line.strip() for line in stall_needs_lines(_overview([_stalled(), _stalled("PR #13")]))]
    spoken = _needs_me_say({"issue": None, "items": [], "stalls": stalls}, {"now": NOW}, _Opts())
    assert spoken == " ".join(f"{line[0].upper()}{line[1:]}." for line in shown)
    for count in (1, 2):
        assert core_needs.stall_count_words(count) == voice_needs.stall_count_words(count)
    assert core_needs.stall_need_line(stalls[0]) == voice_needs.stall_need_line(stalls[0])
