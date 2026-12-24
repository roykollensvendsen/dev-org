"""Three idle spells a supervisor found by hand, kept as trace excerpts (issue #3621, epic #3611).

Each excerpt was cut from the loop's own follow trace on its day, down to the
records a flow watch reads: the pick pass's skips with their reasons, its
picks, its empty passes, and the groomer's and review retry's records. These
tests show each excerpt holds the stall it is named for. Replaying them
through the flow watch waits for that watch (issue #3613) and its relief
record (issue #3622).
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path

import pytest

SPELLS = Path(__file__).parent / "fixtures" / "idle_spells"

#: Each excerpt: its file, its day, and a skip reason that names the item blocking the spell.
CASES = {
    "3534_split_keeps_failing.jsonl": ("2026-12-23", "it must be split first"),
    "3541_rework_behind_split.jsonl": ("2026-12-23", "it is not labelled ready"),
    "3606_waits_on_3325.jsonl": ("2026-12-24", "waits for #3325 to merge"),
}


def _records(name: str) -> list[dict[str, object]]:
    """The excerpt's records, in their order."""
    lines = (SPELLS / name).read_text(encoding="utf-8").splitlines()
    return [json.loads(line) for line in lines if line.strip()]


def _reasons(records: list[dict[str, object]]) -> list[str]:
    """The skip reasons of the excerpt, one per skip."""
    skips = [r for r in records if r["event_type"] == "loop.skipped"]
    return [str(dict(r["payload"]).get("reason")) for r in skips]  # type: ignore[call-overload]


@pytest.mark.parametrize("name", sorted(CASES))
def test_each_excerpt_comes_from_its_day_and_names_its_blocker(name: str) -> None:
    """Each excerpt is from its stall's day, spans at most half an hour, and repeats its blocker's skip."""
    day, reason = CASES[name]
    records = _records(name)
    times = [datetime.fromisoformat(str(r["occurred_at"])) for r in records]
    assert {t.date().isoformat() for t in times} == {day}
    assert max(times) - min(times) <= timedelta(minutes=31)
    assert _reasons(records).count(reason) >= 3


def test_excerpts_hold_only_the_records_a_flow_watch_reads() -> None:
    """No excerpt carries a record kind or a field beyond the pick pass's, the groomer's and the retry's."""
    kinds = {"loop.skipped", "loop.picked", "loop.no_eligible", "loop.retry_after_review"}
    kinds.add("loop.split_proposal")
    for name in CASES:
        for record in _records(name):
            kind = str(record["event_type"])
            assert kind in kinds or kind.startswith("backlog.groom"), (name, kind)
            assert set(record) == {"event_type", "occurred_at", "payload"}


def test_the_split_excerpt_holds_the_failing_proposal_for_issue_863() -> None:
    """The evening of 23 December holds issue #863's split proposal failing while others wait for a split."""
    records = _records("3534_split_keeps_failing.jsonl")
    failed = [r for r in records if r["event_type"] == "backlog.groom_failed"]
    assert failed
    assert {dict(r["payload"]).get("external_id") for r in failed} == {"863"}  # type: ignore[call-overload]


def test_the_rework_excerpt_holds_the_retry_its_pick_then_skipped() -> None:
    """On 23 December the review retry released issue #3303's rework, and the picker skipped it."""
    records = _records("3541_rework_behind_split.jsonl")
    kinds = [str(r["event_type"]) for r in records]
    picked = [dict(r["payload"]).get("external_id") for r in records if r["event_type"] == "loop.picked"]  # type: ignore[call-overload]
    assert "loop.retry_after_review" in kinds
    assert "3303" not in picked
