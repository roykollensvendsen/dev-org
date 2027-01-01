"""An idle spell names the item most waiting issues wait on (issue #3613, epic #3611)."""

from __future__ import annotations

from tests.test_board_loop import issue

from dev_org.core.board.loop.board_loop import BoardLoop
from dev_org.core.observe.watch.idle_watch.idle import IDLE_LIMIT_S, Event, IdleWatch, blocker_of

#: The skip reasons of 24 December 06.30-06.52 Oslo time: seven issues wait for #3325.
REPLAY_24_DEC = {
    **{str(n): "waits for #3325 to merge" for n in (3330, 3331, 3334, 3338, 3340, 3341, 3343)},
    "3346": "PR #3345's review was already sent back",
    "3347": "PR #3345's review was already sent back",
    "3350": "not labelled ready",
}

#: One pass a minute, 06.30 to 06.52.
PASSES = range(23)


class _Recorded(IdleWatch):
    """The watch, keeping every event it hands back."""

    def __init__(self) -> None:
        super().__init__()
        self.events: list[Event] = []

    def pass_ended(self, now: float, *, free_lanes: int, ready: set[str]) -> list[Event]:
        sent = super().pass_ended(now, free_lanes=free_lanes, ready=ready)
        self.events.extend(sent)
        return sent


def _watch() -> tuple[_Recorded, list[Event]]:
    watch = _Recorded()
    return watch, watch.events


def _skip_all(watch: IdleWatch, reasons: dict[str, str]) -> None:
    for external_id, reason in reasons.items():
        watch.note("loop.skipped", {"external_id": external_id, "reason": reason})


def _names(events: list[tuple[str, dict[str, object]]]) -> list[str]:
    return [event_type for event_type, _ in events]


def test_a_skip_reason_names_the_issue_or_pr_it_waits_on() -> None:
    """A PR number wins over an issue number; a reason with neither is its own item."""
    assert blocker_of("waits for #3325 to merge") == "#3325"
    assert blocker_of("PR #3345's review was already sent back") == "PR #3345"
    assert blocker_of("the local checks are broken") == "the local checks are broken"


def test_free_lanes_with_ready_issues_waiting_15_minutes_record_one_flow_idle() -> None:
    """Before the limit nothing is said; at it one ``flow.idle`` groups the waits, largest first."""
    watch, events = _watch()
    ready = {"1", "2", "3", "9"}
    for minute in range(16):
        _skip_all(watch, {"1": "depends on #7", "2": "depends on #7", "3": "PR #8 is red", "4": "not ready"})
        watch.pass_ended(minute * 60.0, free_lanes=1, ready=ready)
        assert _names(events) == ([] if minute < 15 else ["flow.idle"])
    payload = events[0][1]
    assert payload["free_lanes"] == 1
    assert payload["waiting"] == ["1", "2", "3"]
    assert payload["groups"] == [
        {"item": "#7", "count": 2, "issues": ["1", "2"], "reasons": ["depends on #7"]},
        {"item": "PR #8", "count": 1, "issues": ["3"], "reasons": ["PR #8 is red"]},
    ]


def test_full_lanes_are_no_idle_spell() -> None:
    """No lane free: the issues wait, but the lanes are working, so nothing is named."""
    watch, events = _watch()
    for minute in range(30):
        _skip_all(watch, {"1": "depends on #7"})
        watch.pass_ended(minute * 60.0, free_lanes=0, ready={"1"})
    assert events == []


def test_a_pick_ends_the_spell_once_and_flow_idle_is_never_repeated() -> None:
    """One ``flow.idle`` per spell, one ``flow.idle_ended`` after a pick, then a new spell may start."""
    watch, events = _watch()
    for minute in range(40):
        _skip_all(watch, {"1": "depends on #7"})
        watch.pass_ended(minute * 60.0, free_lanes=2, ready={"1"})
    watch.note("loop.picked", {"external_id": "7"})
    watch.pass_ended(40 * 60.0, free_lanes=1, ready={"1"})
    watch.pass_ended(41 * 60.0, free_lanes=1, ready={"1"})
    assert _names(events) == ["flow.idle", "flow.idle_ended"]
    assert events[1][1] == {"idle_s": 2400.0, "ended_by": "picked", "blocker": "#7"}


def test_no_ready_issue_waiting_ends_the_spell() -> None:
    """Once no ready issue is skipped, the spell ends with ``nothing_waiting``."""
    watch, events = _watch()
    for minute in range(16):
        _skip_all(watch, {"1": "depends on #7"})
        watch.pass_ended(minute * 60.0, free_lanes=1, ready={"1"})
    watch.pass_ended(16 * 60.0, free_lanes=1, ready=set())
    assert _names(events) == ["flow.idle", "flow.idle_ended"]
    assert events[1][1]["ended_by"] == "nothing_waiting"


def test_the_24_december_replay_names_3325_with_seven_issues_first() -> None:
    """Replaying 06.30-06.52 Oslo time gives one ``flow.idle`` whose first group is #3325 with seven."""
    watch, events = _watch()
    ready = set(REPLAY_24_DEC) - {"3350"}
    for minute in PASSES:
        _skip_all(watch, REPLAY_24_DEC)
        watch.pass_ended(minute * 60.0, free_lanes=1, ready=ready)
    assert _names(events) == ["flow.idle"]
    groups = events[0][1]["groups"]
    assert isinstance(groups, list)
    assert [(g["item"], g["count"]) for g in groups] == [("#3325", 7), ("PR #3345", 2)]
    assert events[0][1]["blocker"] == "#3325"


def test_the_board_loop_records_flow_idle_from_its_own_pick_passes() -> None:
    """The real loop feeds the watch: issues blocked on an open #3325 bring one ``flow.idle``."""
    events: list[tuple[str, dict[str, object]]] = []
    now = [0.0]
    waiting = [
        issue(str(n), depends=[3325], body=f"- src/f{n}.py\n", dependencies={"3325": "open"})
        for n in range(3600, 3607)
    ]
    loop = BoardLoop(
        fetch=lambda: waiting,
        deliver=lambda _issue: None,
        on_event=lambda event_type, payload: events.append((event_type, payload)),
        clock=lambda: now[0],
    )
    loop.run(
        max_cycles=5, sleep=lambda seconds: now.__setitem__(0, now[0] + seconds), interval_s=IDLE_LIMIT_S / 3
    )
    idle = [payload for event_type, payload in events if event_type == "flow.idle"]
    assert len(idle) == 1
    first = idle[0]["groups"][0]  # type: ignore[index]
    assert first["item"] == "#3325"
    assert first["count"] == 7


def _first_idle_minute(looks: list[float]) -> float | None:
    """The minute of the look that records ``flow.idle``, for looks at the given minutes."""
    watch, events = _watch()
    for minute in looks:
        _skip_all(watch, {"1": "depends on #7"})
        if watch.pass_ended(minute * 60.0, free_lanes=1, ready={"1"}):
            return minute
    assert events == []
    return None


def test_looks_one_minute_apart_record_nothing_before_minute_15() -> None:
    """Acceptance 3 of issue #4725: with a look each minute, ``flow.idle`` comes at minute 15, not before."""
    assert _first_idle_minute([float(m) for m in range(30)]) == 15.0


def test_one_long_gap_never_makes_the_watch_act_more_than_two_minutes_early() -> None:
    """Acceptance 3 of issue #4725: a long gap acts early only inside the last two minutes."""
    assert _first_idle_minute([0.0, 1.0, 2.0, 13.0, 14.0, 15.0]) == 13.0
    assert _first_idle_minute([0.0, 12.5, 15.0]) == 15.0
    assert _first_idle_minute([0.0, 1.0, 11.0, 12.0, 13.0, 14.0, 15.0]) == 15.0


def test_the_last_look_inside_the_limit_acts_when_the_next_would_be_late() -> None:
    """Looks 86 seconds apart, the longest gap of December, record ``flow.idle`` before the limit."""
    looks = [n * 86 / 60 for n in range(20)]
    first = _first_idle_minute(looks)
    assert first is not None
    assert 13.0 <= first <= 15.0
