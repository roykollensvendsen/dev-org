"""Journal records stay the same when the builder becomes a table (issue #2529).

Each followed event type the sinks turn into a log-page record is pinned here
against a fixed copy of the record the one-long-branch function gave on main
before the change; an event with no catalogue line still gives None.
"""

from __future__ import annotations

import pytest

from dev_org.core.observe.log.log import LogError
from dev_org.service.journal.sinks.record_builders import RECORD_BUILDERS
from dev_org.service.journal.sinks.records import log_record_for

AT = "2026-12-01T10:00:00+00:00"
COMMIT = "a" * 40
_USED = {"engine_s": None, "tokens": None, "money": None}


def _expected(
    event_type: str, issue: int | None, payload: dict[str, object], **over: object
) -> dict[str, object]:
    """The record main gave, from the fields that differ between events."""
    record: dict[str, object] = {
        "schema": "dev-org.event.v1",
        "seq": None,
        "event_type": event_type,
        "occurred_at": "2026-12-01T10:00:00Z",
        "recorded_at": None,
        "project": "roykollensvendsen/dev-org",
        "issue": issue,
        "attempt": None,
        "source": "dev-org",
        "claimed": [],
        "causation_id": None,
        "payload": payload,
        "ids": {"task": f"t-GH-{issue}" if issue is not None else None, "attempt": None, "session": None},
        "word": "",
        "text": "",
        "details": [],
    }
    record.update(over)
    return record


def _finished(outcome: str, reason: str) -> dict[str, object]:
    return {
        "outcome": outcome,
        "reason": reason,
        "duration_s": None,
        "used": _USED,
        "kept": None,
        "next": None,
    }


def _event(event_type: str, payload: object, task_id: str = "t-GH-7") -> dict[str, object]:
    return {"event_type": event_type, "task_id": task_id, "occurred_at": AT, "payload": payload}


CASES: dict[str, tuple[dict[str, object], dict[str, object]]] = {
    "picked": (
        _event("loop.picked", {"title": "Do it", "priority": 3}, "t-GH-12"),
        _expected(
            "delivery.picked",
            12,
            {"title": "Do it", "priority": 3, "reason": "highest_priority"},
            word="picked",
            text="Do it",
            details=["why: priority 3, ready, depends on nothing open"],
        ),
    ),
    "picked_fallbacks": (
        _event("loop.picked", {"title": 5, "priority": "high"}, "t-GH-12") | {"title": "From record"},
        _expected(
            "delivery.picked",
            12,
            {"title": "From record", "priority": 0, "reason": "highest_priority"},
            word="picked",
            text="From record",
            details=["why: priority 0, ready, depends on nothing open"],
        ),
    ),
    "failed_known": (
        _event("loop.failed", {"reason": "conflict"}),
        _expected("delivery.finished", 7, _finished("failed", "conflict"), claimed=["used"], word="FAILED"),
    ),
    "failed_unknown": (
        _event("loop.failed", {"reason": "weird"}, "x"),
        _expected(
            "delivery.finished", None, _finished("failed", "no_change"), claimed=["used"], word="FAILED"
        ),
    ),
    "refused_by_the_hub_check": (
        _event("delivery.refused", {"reason": "git: git is not installed", "detail": "install git"}),
        _expected(
            "delivery.refused",
            7,
            {
                "reason": "not_set_up",
                "detail": {"why": "git: git is not installed", "next": "install git"},
            },
            word="refused",
            text="a check of dev-org doctor fails",
        ),
    ),
    "ended_pr": (
        _event("delivery.ended", {"reason": "merged", "pr": 41, "step": "checks", "attempt": 2}),
        _expected(
            "delivery.finished",
            7,
            _finished("done", "merged"),
            attempt=2,
            claimed=["used"],
            word="PARTIAL",
            details=["pull request #41", "stopped at checks"],
        ),
    ),
    "ended_opened": (
        _event("delivery.ended", {"pr_opened": True}),
        _expected(
            "delivery.finished", 7, _finished("done", "delivery ended"), claimed=["used"], word="PARTIAL"
        ),
    ),
    "ended_bare": (
        _event("delivery.ended", "not a dict"),
        _expected(
            "delivery.finished", 7, _finished("failed", "delivery ended"), claimed=["used"], word="FAILED"
        ),
    ),
    "pr_opened": (
        _event("pr.opened", {"pr": 41, "url": "https://x/41"}),
        _expected(
            "pr.opened", 7, {"pr": 41, "url": "https://x/41", "draft": None, "labels": []}, word="PR opened"
        ),
    ),
    "pr_checks": (
        _event("pr.checks", {"pr": 41, "outcome": "green", "passed": 3, "total": 3}),
        _expected(
            "pr.checks",
            7,
            {
                "pr": 41,
                "outcome": "green",
                "passed": 3,
                "total": 3,
                "duration_s": None,
                "failed": [],
                "commit": None,
            },
            word="checks passed",
        ),
    ),
    "pr_merged_int": (
        _event("pr.merged", {"pr": 41, "merge_commit": COMMIT}),
        _expected(
            "pr.merged",
            7,
            {
                "pr": 41,
                "merge_commit": COMMIT,
                "by": "dev-org",
                "rule": "green_complete_unprotected",
                "approved_by": None,
            },
            word="merged",
        ),
    ),
    "pr_merged_text": (
        _event("pr.merged", {"pr": "GH-41", "merge_commit": COMMIT}),
        _expected(
            "pr.merged",
            7,
            {
                "pr": 41,
                "merge_commit": COMMIT,
                "by": "dev-org",
                "rule": "green_complete_unprotected",
                "approved_by": None,
            },
            word="merged",
        ),
    ),
    "branch_pushed": (
        _event("branch.pushed", {"branch": "b/7"}),
        _expected("branch.pushed", 7, {"branch": "b/7", "commit": None, "rebased_at": None}, word="pushed"),
    ),
    "cleanup_done": (
        _event(
            "cleanup.done",
            {
                "removed": [{"kind": "worktree", "name": "/w/7"}],
                "left_alone": [{"kind": "worktree", "name": "/w/8", "reason": "no record"}],
                "created_by": "@devorg",
            },
        ),
        _expected(
            "cleanup.done",
            7,
            {
                "removed": [{"kind": "worktree", "name": "/w/7"}],
                "left_alone": [{"kind": "worktree", "name": "/w/8"}],
                "created_by": "@devorg",
            },
            word="cleaned up",
            details=["removed: /w/7", "left alone: /w/8 (no record)"],
        ),
    ),
    "work": (
        _event(
            "loop.delivered",
            {
                "pr": "41",
                "pr_opened": True,
                "work": {"commits": 2, "diff": {"files": 5, "additions": 120, "deletions": 30}},
            },
        ),
        _expected(
            "delivery.work",
            7,
            {"pr": 41, "commits": 2, "files_changed": 5, "lines_added": 120, "lines_removed": 30},
            word="work",
            text="2 commits, 5 files, +120 -30 lines on PR #41",
        ),
    ),
    "quiet": (
        _event("delivery.quiet", {"silent_s": 660, "last_sign_at": AT}),
        _expected(
            "delivery.quiet",
            7,
            {"silent_s": 660, "last_sign_at": "2026-12-01T10:00:00Z", "engine_alive": None, "ends_by": None},
            word="QUIET",
            text="no sign of life for 11 min",
        ),
    ),
}

NONE_CASES: dict[str, dict[str, object]] = {
    "unknown": {"event_type": "nope"},
    "missing": {},
    "progress": {"event_type": "task.progress", "payload": {}},
    "skipped": {"event_type": "loop.skipped", "payload": {}},
    "pr_opened_no_pr": {"event_type": "pr.opened", "payload": {"pr": "41"}},
    "pr_checks_no_outcome": {"event_type": "pr.checks", "payload": {"pr": 41}},
    "pr_merged_bad_text": {"event_type": "pr.merged", "payload": {"pr": "abc", "merge_commit": "c"}},
    "pr_merged_no_commit": {"event_type": "pr.merged", "payload": {"pr": 41}},
    "branch_no_branch": {"event_type": "branch.pushed", "payload": {}},
    "cleanup_no_lists": {"event_type": "cleanup.done", "payload": {"created_by": "@devorg"}},
    "delivered_no_pr": {"event_type": "loop.delivered", "payload": {"result": "1"}},
    "delivered_on_main": {"event_type": "loop.delivered", "payload": {"pr": "41", "pr_opened": False}},
    "quiet_no_silence": {"event_type": "delivery.quiet", "payload": {"last_sign_at": AT}},
    "paused_no_reason": {"event_type": "loop.paused", "payload": {}},
    "resumed_no_time": {"event_type": "loop.resumed", "payload": {"by": "room_back"}},
}


def test_the_builder_table_holds_every_event_the_old_branch_handled() -> None:
    assert set(RECORD_BUILDERS) == {
        "loop.picked",
        "loop.failed",
        "loop.delivered",  # how much work the delivery left (issue #5621, LOG-R27)
        "delivery.ended",
        "delivery.refused",  # the cause and the fix of a refusal (issue #5648, LOG-R28)
        "pr.opened",
        "pr.checks",
        "pr.merged",
        "branch.pushed",
        "cleanup.done",  # what a clean-up removed and left alone (issue #5832, DEL-R36)
        "session.usage",
        "delivery.quiet",
        "loop.stopped",  # who asked for the stop (issue #5553, LOG-R26)
        "loop.paused",
        "loop.resumed",
    }


@pytest.mark.parametrize("name", sorted(CASES))
def test_each_event_type_gives_the_record_main_gave(name: str) -> None:
    event, expected = CASES[name]
    record = log_record_for(event)
    assert record is not None
    got = record.to_dict()
    assert str(got.pop("event_id")).startswith("ev-")
    assert got == expected


def test_a_picked_event_without_a_moment_is_stamped_now() -> None:
    record = log_record_for({"event_type": "loop.picked", "payload": {}})
    assert record is not None
    assert record.occurred_at


@pytest.mark.parametrize("name", sorted(NONE_CASES))
def test_an_event_with_no_record_still_gives_none(name: str) -> None:
    assert log_record_for(NONE_CASES[name]) is None


def test_a_session_usage_event_is_still_refused_by_the_catalogue() -> None:
    """Main's record named no claimed fields, so the catalogue refused it; kept as is."""
    with pytest.raises(LogError):
        log_record_for(_event("session.usage", {}))
