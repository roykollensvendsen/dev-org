"""A pull request red only from main is brought up to date, not handed back (issue #1816).

On 19 December PR #1800 (issue #1789) was rebased onto a red main and failed
with main's own errors; the sweep handed it back anyway. Here the same shape
runs with stand-ins: PR #1800 fails only where main fails, PR #1801 has a
failure of its own.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.core.merge.ci.red_pr_sweep import FROM_MAIN_EVENT, SWEPT_EVENT, RedPrSweep
from dev_org.core.merge.drafts.ready_on_ci_round import WaitingDrafts

if TYPE_CHECKING:
    from pathlib import Path

MAIN_FAILURES = {"tests/test_a.py::test_one", "tests/test_b.py::test_two"}
PR_FAILURES = {
    "1800": set(MAIN_FAILURES),
    "1801": {"tests/test_a.py::test_one", "tests/test_own.py::test_mine"},
}


Events = list[tuple[str, dict[str, object]]]


def _sweep(events: Events, updated: list[str], register: WaitingDrafts) -> RedPrSweep:
    return RedPrSweep(
        source=lambda: [("1789", "1800"), ("1790", "1801")],
        emit=lambda event, payload: events.append((event, payload)),
        register=register,
        from_main=lambda _issue, pr: PR_FAILURES[pr] <= MAIN_FAILURES,
        update=lambda _issue, pr: updated.append(pr),
    )


def test_a_pr_red_only_from_main_is_updated_and_not_handed_back(tmp_path: Path) -> None:
    events: Events = []
    updated: list[str] = []
    register = WaitingDrafts(tmp_path / "waiting.json")

    held = _sweep(events, updated, register)()

    assert updated == ["1800"]
    assert (FROM_MAIN_EVENT, {"issue": "1789", "pr": "1800"}) in events
    assert ("1789", "1800") not in held
    assert "1789" not in register.handback_issues()


def test_a_pr_with_a_failure_of_its_own_is_still_handed_back(tmp_path: Path) -> None:
    events: Events = []
    updated: list[str] = []
    register = WaitingDrafts(tmp_path / "waiting.json")

    held = _sweep(events, updated, register)()

    assert held == [("1790", "1801")]
    assert (SWEPT_EVENT, {"issue": "1790", "pr": "1801"}) in events
    assert "1801" not in updated


def test_without_the_callables_every_red_pr_is_handed_back_as_before(tmp_path: Path) -> None:
    events: Events = []
    sweep = RedPrSweep(
        source=lambda: [("1789", "1800")],
        emit=lambda event, payload: events.append((event, payload)),
        register=WaitingDrafts(tmp_path / "waiting.json"),
    )

    assert sweep() == [("1789", "1800")]
    assert [event for event, _ in events] == [SWEPT_EVENT]


def test_a_failed_question_hands_the_pr_back(tmp_path: Path) -> None:
    events: Events = []

    def broken(_issue: str, _pr: str) -> bool:
        reason = "GitHub is down"
        raise RuntimeError(reason)

    sweep = RedPrSweep(
        source=lambda: [("1789", "1800")],
        emit=lambda event, payload: events.append((event, payload)),
        register=WaitingDrafts(tmp_path / "waiting.json"),
        from_main=broken,
        update=lambda _issue, _pr: None,
    )

    assert sweep() == [("1789", "1800")]
    assert SWEPT_EVENT in [event for event, _ in events]
