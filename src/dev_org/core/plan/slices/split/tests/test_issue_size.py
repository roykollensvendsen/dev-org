"""The size measure and the issue check's warning on a small recorded trace (issue #4441)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from dev_org.core.plan.slices.split import size
from dev_org.entries.cli import issue_size

_SINCE = datetime(2026, 12, 20, tzinfo=UTC)


def _body(criteria: int, files: list[str]) -> str:
    crits = "\n".join(f"- [ ] {n}. thing" for n in range(1, criteria + 1))
    listed = "\n".join(f"- {path}" for path in files)
    return f"## Acceptance criteria\n\n{crits}\n\n## Expected files\n\n{listed}\n"


def _trace() -> list[dict[str, object]]:
    """Eight deliveries: four on the big module run long and end unfinished, four small ones do not."""
    records: list[dict[str, object]] = []
    start = datetime(2026, 12, 24, 10, tzinfo=UTC)
    for n in range(8):
        big = n < 4
        attempt = f"a-{n}"
        begun = start + timedelta(hours=n)
        ended = begun + timedelta(minutes=30 if big else 10)
        records.append(
            {"attempt_id": attempt, "event_type": "delivery.started", "occurred_at": begun.isoformat()}
        )
        payload = {"pr": str(100 + n), "partial": big and n != 3}
        records.append({
            "attempt_id": attempt, "external_id": f"GH-{n}", "event_type": "delivery.ended",
            "occurred_at": ended.isoformat(), "payload": payload,
        })  # fmt: skip
    return records


def _history() -> list[size.Delivery]:
    bodies = {str(n): _body(3, ["src/dev_org/core/big/a.py"]) for n in range(4)}
    bodies |= {str(n): _body(1, ["src/dev_org/entries/tui/small.py"]) for n in range(4, 8)}
    files: dict[str, tuple[str, ...]] = {
        str(100 + n): ("src/dev_org/core/big/a.py", "src/dev_org/core/big/b.py") for n in range(4)
    }
    files |= {str(100 + n): ("src/dev_org/entries/tui/small.py",) for n in range(4, 8)}
    return issue_size.deliveries(_trace(), files, bodies, _SINCE)


def test_measure_reports_unfinished_share_and_minutes_per_trait() -> None:
    history = _history()
    figures = {f.trait: f for f in size.measure(history, {"dev_org.core.big": 30, "dev_org.entries.tui": 0})}
    criteria = figures["3 or more criteria"]
    assert (criteria.share_with, criteria.minutes_with, criteria.issues_with) == (0.75, 30.0, 4)
    assert (criteria.share_without, criteria.minutes_without, criteria.issues_without) == (0.0, 10.0, 4)
    assert figures["a change reaching over 20 modules"].issues_with == 4
    assert (
        "3 or more criteria: with 75% unfinished, 30 min, 4 issues"
        in issue_size.render(list(figures.values()))[1]
    )


def test_issue_check_warns_on_estimate_and_worst_trait() -> None:
    history = _history()
    reach = {"dev_org.core.big": 30}
    lines = size.advice(_body(3, ["src/dev_org/core/big/c.py"]), history, reach)
    assert lines[0] == "  size: estimated 30 minutes from 4 past issues"
    assert any("over 20" in line for line in lines)
    assert any("ended unfinished, against 0% of 4 without" in line for line in lines)
    assert size.advice(_body(1, ["src/dev_org/entries/tui/x.py"]), history, reach) == [
        "  size: estimated 10 minutes from 4 past issues"
    ]
