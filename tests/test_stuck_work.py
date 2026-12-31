from dev_org.core import stuck_work
from dev_org.core.board_loop import give_way


def test_issue_failed_twice_is_picked_after_others() -> None:
    order = give_way.give_way_order(["a", "b", "c"], {"a": 2, "b": 1})
    assert order == ["b", "c", "a"]


def test_idle_lane_picks_oldest_set_aside_issue() -> None:
    since = {"x": 50.0, "y": 10.0}
    assert stuck_work.idle_pick(since, 600, already_back=False) == "y"
    assert stuck_work.idle_pick(since, 599, already_back=False) is None
    assert stuck_work.idle_pick(since, 900, already_back=True) is None


def test_repeated_approach_is_refused() -> None:
    earlier = ["Fix the test by changing the fixture."]
    assert stuck_work.repeated("fix the test by  changing the fixture", earlier) == "repeated approach"
    assert stuck_work.repeated("Split the change in two", earlier) is None
    assert "different approach" in stuck_work.approach_prompt(earlier)
