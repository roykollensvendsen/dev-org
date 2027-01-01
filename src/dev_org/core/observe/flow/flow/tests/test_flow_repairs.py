"""Which merged changes a later one had to repair (issue #4480)."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

from dev_org.core.observe.flow.flow import repairs
from dev_org.core.observe.flow.flow.repairs import Change

#: 20 links drawn at random from the 127 found on 26 December 2026, each checked by reading both changes.
LINKS = Path(__file__).parent / "fixtures" / "flow" / "repair_links.json"
START = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
LATE = START + timedelta(days=30)
WROTE = ("src/a.py", "total = first + second")

FEATURE = Change(
    number=10,
    title="feat: Add the total",
    merged_at=START,
    issues=frozenset({7}),
    commits=("abcdef1234567890",),
    added=frozenset({WROTE, ("src/a.py", ")")}),
)


def _later(title: str, *, days: float = 1, says: str = "", removed: tuple[str, str] | None = None) -> Change:
    return Change(
        number=20,
        title=title,
        merged_at=START + timedelta(days=days),
        says=says,
        removed=frozenset({removed} if removed else ()),
    )


def _first(later: Change, now: datetime = LATE) -> tuple[str, int | None]:
    """How the feature held once ``later`` was merged."""
    found = repairs.judge([later, FEATURE], now)[0]
    assert found.change is FEATURE
    return found.state, found.by


def test_each_merged_change_is_repaired_maybe_or_held() -> None:
    """A revert or fix that names the change repaired it; one that only rewrites its lines is a maybe."""
    repaired = (repairs.REPAIRED, 20)
    assert _first(_later("fix: Add it right", says="PR #10 added it wrong")) == repaired
    assert _first(_later("fix: Add it right (issue #7)")) == repaired
    assert _first(_later("revert: Take the total out", says="Undoes PR #10")) == repaired
    assert _first(_later("Revert the total", says="This reverts commit abcdef1.")) == repaired
    assert _first(_later("fix: Add it right", removed=WROTE)) == (repairs.MAYBE, 20)
    assert _first(_later("fix: Something else", says="PR #100 and issue #77")) == (repairs.HELD, None)


def test_a_fix_that_delivers_the_same_issue_repaired_the_change() -> None:
    again = Change(20, "fix: Add it right", START + timedelta(days=1), issues=frozenset({7}))
    assert _first(again) == (repairs.REPAIRED, 20)


def test_only_a_fix_or_revert_repairs_and_only_a_revert_by_commit() -> None:
    held = (repairs.HELD, None)
    assert _first(_later("feat: Build on it", says="PR #10", removed=WROTE)) == held
    assert _first(_later("fixture: Build on it", says="PR #10")) == held
    assert _first(_later("fix: Add it right", says="seen at abcdef1")) == held


def test_a_repair_counts_for_seven_days_and_no_longer() -> None:
    assert _first(_later("fix: It", days=7, says="#10")) == (repairs.REPAIRED, 20)
    assert _first(_later("fix: It", days=7.01, says="#10", removed=WROTE)) == (repairs.HELD, None)
    earlier = _later("fix: It", days=-1, says="#10", removed=WROTE)
    assert [verdict.state for verdict in repairs.judge([FEATURE, earlier], LATE)] == [repairs.HELD] * 2


def test_a_change_is_too_new_to_tell_until_seven_days_have_passed() -> None:
    other = _later("docs: Something else")
    assert _first(other, START + timedelta(days=6.9)) == (repairs.TOO_NEW, None)
    assert _first(other, START + timedelta(days=7)) == (repairs.HELD, None)


def test_a_line_belongs_to_the_last_change_that_wrote_it_and_a_bracket_to_nobody() -> None:
    rewrite = Change(15, "refactor: Move it", START + timedelta(hours=1), added=frozenset({WROTE}))
    found = repairs.judge([FEATURE, rewrite, _later("fix: It", removed=WROTE)], LATE)
    assert [verdict.state for verdict in found] == [repairs.HELD, repairs.MAYBE, repairs.HELD]
    assert _first(_later("fix: It", removed=("src/a.py", ")"))) == (repairs.HELD, None)


def _recorded(side: dict[str, object]) -> Change:
    issues = side["issues"]
    assert isinstance(issues, list)
    return Change(
        number=int(str(side["number"])),
        title=str(side["title"]),
        merged_at=datetime.fromisoformat(str(side["merged_at"])),
        says=str(side.get("says", "")),
        issues=frozenset(issues),
    )


def test_twenty_links_from_the_real_history_are_found_and_judged() -> None:
    """The rule finds each recorded link; a person's reading of both changes says how many were right."""
    links = json.loads(LINKS.read_text(encoding="utf-8"))
    found = [repairs.judge([_recorded(x["change"]), _recorded(x["repair"])], LATE)[0] for x in links]
    assert [verdict.by for verdict in found] == [x["repair"]["number"] for x in links]
    assert len(links) == 20
    assert sum(x["right"] for x in links) == 5
    assert all(x["why"] for x in links)


def test_a_day_that_is_too_new_never_shows_zero_repaired() -> None:
    """While a repair can still come the count is nothing; afterwards the same day says 0."""
    fresh = repairs.per_day(repairs.judge([FEATURE], START + timedelta(days=1)), START + timedelta(days=1))
    row = {"day": "2026-12-01", "merged": 1}
    assert fresh == [{**row, "repaired": None, "maybe_repaired": None, "too_new": 1}]
    settled = repairs.per_day(repairs.judge([FEATURE], LATE), LATE)
    assert settled == [{**row, "repaired": 0, "maybe_repaired": 0, "too_new": 0}]
