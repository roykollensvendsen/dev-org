"""A relief that leaves the same blocker on top files a lesson (issue #4072).

The flow watch relieves the item idle lanes wait on most and records
``flow.relieved``. When the next round still finds lanes free and the same
top blocker, the relief did not help: one ``flow.relief_ineffective`` is
recorded and one lesson filed, or the open one commented on. The last test
runs the work command's own event sink.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from dev_org.core.observe.flow.flow.relief_effect import ReliefEffect, relief_marker
from dev_org.core.observe.flow.flow.unexplained_idle import UnexplainedIdle as IdleLesson
from dev_org.service.loop.loop_wiring.stall_facts import unexplained_idle_sink

T0 = datetime(2026, 12, 24, 9, 0, tzinfo=UTC)
ROUND = timedelta(minutes=15)
RULE = "release-rework"


class _Board:
    def __init__(self, issues: list[dict[str, object]] | None = None) -> None:
        self.issues = issues or []
        self.created: list[dict[str, object]] = []
        self.comments: list[tuple[str, str]] = []

    def fetch_changes(self) -> list[dict[str, object]]:
        return self.issues

    def create_issue(self, *, title: str, body: str, labels: tuple[str, ...], milestone: str | None) -> str:
        self.created.append({"title": title, "body": body, "labels": labels, "milestone": milestone})
        return str(900 + len(self.created))

    def add_issue_comment(self, external_id: str, body: str) -> None:
        self.comments.append((external_id, body))


def _idle(top: str = "#863", free: int = 2) -> dict[str, object]:
    return {"blocker": top, "free_lanes": free, "idle_s": 900.0, "top_blocker": {"item": top}}


def _relieved(item: str = "863") -> dict[str, object]:
    return {"rule": RULE, "item": item, "spell": {"blocker": item}, "frees": [item], "evidence": {}}


def test_a_relief_that_leaves_the_same_blocker_is_marked_ineffective() -> None:
    effect = ReliefEffect()
    assert effect.on_event("flow.idle", _idle(), T0) is None
    assert effect.on_event("flow.relieved", _relieved(), T0) is None
    record = effect.on_event("flow.idle", _idle(), T0 + ROUND)
    assert record is not None
    assert record["rule"] == RULE
    assert record["blocker"] == "863"
    assert record["relieved_at"] == T0.isoformat()
    assert record["found_at"] == (T0 + ROUND).isoformat()
    assert not effect.allows(RULE, "#863")
    assert effect.allows("groom_held", "#863")
    effect.on_event("flow.idle_ended", {"blocker": "#863"}, T0 + 2 * ROUND)
    assert effect.allows(RULE, "#863")


def test_an_ineffective_relief_files_one_lesson_or_comments() -> None:
    board = _Board()
    lesson = IdleLesson(board=board)
    lesson.on_event("flow.idle", _idle(), T0 - ROUND)
    lesson.on_event("flow.relieved", _relieved(), T0)
    number = lesson.on_event("flow.idle", _idle(), T0 + ROUND)
    assert number == "901"
    assert len(board.created) == 1
    created = board.created[0]
    assert "prio:1" in created["labels"]
    assert relief_marker(RULE) in str(created["body"])
    assert "flow.relieved" in str(created["body"])
    assert [kind for kind, _ in lesson.records] == ["flow.relief_ineffective"]

    open_lesson = _Board([{"number": "901", "body": str(created["body"])}])
    again = IdleLesson(board=open_lesson)
    again.on_event("flow.idle", _idle("#870"), T0 - ROUND)
    again.on_event("flow.relieved", _relieved("870"), T0)
    assert again.on_event("flow.idle", _idle("#870"), T0 + ROUND) == "901"
    assert open_lesson.created == []
    assert [number for number, _ in open_lesson.comments] == ["901"]


def _relieved_in_spell() -> ReliefEffect:
    """A tracker that saw the spell named, then a relief act on its top blocker."""
    effect = ReliefEffect()
    effect.on_event("flow.idle", _idle(), T0 - ROUND)
    effect.on_event("flow.relieved", _relieved(), T0)
    return effect


def test_a_relief_that_lifts_the_spell_records_nothing_extra() -> None:
    other_top = _relieved_in_spell()
    assert other_top.on_event("flow.idle", _idle("#999"), T0 + ROUND) is None

    picked = _relieved_in_spell()
    picked.on_event("loop.picked", {"external_id": "GH-1"}, T0 + ROUND / 2)
    assert picked.on_event("flow.idle", _idle(), T0 + ROUND) is None

    busy = _relieved_in_spell()
    assert busy.on_event("flow.idle", _idle(free=0), T0 + ROUND) is None
    assert busy.allows(RULE, "863")


def test_a_relief_before_the_spell_is_named_is_not_judged() -> None:
    """A relief that came before the round naming the spell has no earlier round to compare."""
    early = ReliefEffect()
    early.on_event("flow.relieved", _relieved(), T0)
    assert early.on_event("flow.idle", _idle(), T0 + ROUND / 15) is None
    assert early.allows(RULE, "863")


def test_the_work_sink_records_the_ineffective_relief_and_its_lesson() -> None:
    board = _Board()
    events: list[tuple[str, dict[str, object]]] = []
    times = iter([T0, T0, T0 + ROUND])
    sink = unexplained_idle_sink(
        lambda kind, payload: events.append((kind, payload)), lambda: board, lambda: next(times)
    )
    sink("flow.idle", _idle())
    sink("flow.relieved", _relieved())
    sink("flow.idle", _idle())
    kinds = [kind for kind, _ in events]
    assert "flow.relief_ineffective" in kinds
    filed = [payload for kind, payload in events if kind == "flow.lesson_filed"]
    assert filed == [{"rule": RULE, "subject": "863", "issue": "issue #901"}]
