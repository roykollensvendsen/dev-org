"""Three idle spells a supervisor found by hand, kept as trace excerpts (issue #3621, epic #3611).

Each excerpt was cut from the loop's own follow trace on its day, down to the
records a flow watch reads: the pick pass's skips with their reasons, its
picks, its empty passes, and the groomer's and review retry's records. These
tests show each excerpt holds the stall it is named for, and replay each one
through the idle watch (issue #3613). The replay that must name and relieve
each spell in time is marked as an expected failure. The replay passes on the
``flow.relieved`` records the watch's ``note`` returns (issue #3622), yet on
24 December only the split excerpt is named at all, by its skip reason rather
than issue #863, and no excerpt yields a relief: the watch ends a spell at any
lane's pick, and the days' traces hold no relief event, because no relief
rule acted then (the rework relief is issue #3620).
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from dev_org.core.stall.idle import IdleWatch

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


#: Each excerpt: the item a relief should act on, as the watch names a blocker.
BLOCKERS = {
    "3534_split_keeps_failing.jsonl": "#863",
    "3541_rework_behind_split.jsonl": "#3303",
    "3606_waits_on_3325.jsonl": "#3325",
}

#: The latest trace time, after the spell's first record, by which it is named and relieved.
RELIEF_LIMIT = timedelta(minutes=15)

#: The records a replay may yield: none of them files a lesson or writes a Needs you line.
WATCH_KINDS = {"flow.idle", "flow.idle_ended", "flow.relieved"}


def _replay(name: str) -> list[tuple[datetime, str, dict[str, object]]]:
    """The watch's records for an excerpt, each at the trace time of the pass that closed it.

    A pass closes at its pick or its empty pass. The excerpts hold no lane count,
    so one lane is taken to stand free; every issue the excerpt names counts as ready.
    """
    watch, seen, out = IdleWatch(), set(), []
    for record in _records(name):
        kind, payload = str(record["event_type"]), dict(record["payload"])  # type: ignore[call-overload]
        at = datetime.fromisoformat(str(record["occurred_at"]))
        out += [(at, e, p) for e, p in watch.note(kind, payload)]
        seen.add(str(payload.get("external_id") or ""))
        if kind in ("loop.no_eligible", "loop.picked"):
            out += [(at, e, p) for e, p in watch.pass_ended(at.timestamp(), free_lanes=1, ready=seen)]
    return out


def _first(events: list[tuple[datetime, str, dict[str, object]]], kind: str, blocker: str) -> datetime | None:
    """When the replay first yields the given record for the given blocker, if ever."""
    return next((at for at, e, p in events if e == kind and p.get("blocker") == blocker), None)


@pytest.mark.xfail(
    strict=True,
    reason="a spell ends at any lane's pick, is named by a reason, and no relief acts (issue #3620)",
)
@pytest.mark.parametrize("name", sorted(BLOCKERS))
def test_replay_names_each_spell_and_its_relief_in_time(name: str) -> None:
    """Replayed, each excerpt yields flow.idle, then flow.relieved, for its blocker within 15 minutes."""
    began = min(datetime.fromisoformat(str(r["occurred_at"])) for r in _records(name))
    events = _replay(name)
    idle = _first(events, "flow.idle", BLOCKERS[name])
    relieved = _first(events, "flow.relieved", BLOCKERS[name])
    assert idle is not None
    assert relieved is not None
    assert idle <= relieved <= began + RELIEF_LIMIT


@pytest.mark.parametrize("name", sorted(BLOCKERS))
def test_replay_files_no_lesson_and_no_needs_you_line(name: str) -> None:
    """A replay yields only the watch's own spell records, never a lesson issue or a Needs you line."""
    assert {kind for _, kind, _ in _replay(name)} <= WATCH_KINDS
