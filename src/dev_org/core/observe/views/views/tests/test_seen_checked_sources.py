"""A delivery window's ``seen`` and ``checked`` rows never borrow from each other (issue #6455).

TMUX-R16: ``seen`` is what the engine reported, ``checked`` is what dev-org
checked itself. When only one side has happened, the other row reads the true
nothing TMUX-R15 names, ``nothing yet``, and never the other side's text. Each
test draws the whole window from log records, as the view loop does.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from dev_org.core.observe.log.log import LogRecord, make_record
from dev_org.core.observe.views.views.windows import DeliveryInput, render_delivery_window

_ISSUE = 13
_READ_AT = datetime(2026, 12, 2, 9, 40, tzinfo=timezone(timedelta(hours=1)))
_EDITED_FILE = "src/shop/prices.py"
_CHECKS_TEXT = "uv run pytest passed in 41 s"


def _record(
    event_type: str, payload: dict[str, object], *, minute: int, text: str, by_engine: bool = False
) -> LogRecord:
    """One record of attempt 1; an engine's record claims its payload."""
    return make_record(
        event_type,
        "example/shop",
        payload,
        occurred_at=f"2026-12-02T08:{minute:02d}:00Z",
        issue=_ISSUE,
        attempt=1,
        text=text,
        source="engine" if by_engine else "dev-org",
        claimed=tuple(payload) if by_engine else (),
    )


def _opening() -> list[LogRecord]:
    """The picked and started records every attempt begins with."""
    picked = _record(
        "delivery.picked", {"title": "Prices", "priority": 1, "reason": "next"}, minute=1, text="picked"
    )
    started_payload: dict[str, object] = {
        "engine": "opencode",
        "model": "qwen",
        "node": "local",
        "branch": f"devorg/{_ISSUE}-prices",
        "of": 3,
        "failures": 0,
        "ends_by": None,
        "kept": None,
        "engine_session": None,
    }
    return [picked, _record("delivery.started", started_payload, minute=2, text="attempt 1")]


def _edited() -> LogRecord:
    """The engine's own report of an edit: a claim, not a check."""
    return _record(
        "work.edited",
        {"files": [_EDITED_FILE]},
        minute=20,
        text=_EDITED_FILE,
        by_engine=True,
    )


def _checks_local() -> LogRecord:
    """Dev-org's own run of the checks on the delivery's work."""
    payload: dict[str, object] = {
        "outcome": "passed",
        "duration_s": 41,
        "command": "uv run pytest",
        "failed": [],
    }
    return _record("checks.local", payload, minute=25, text=_CHECKS_TEXT)


def _seen_and_checked(records: list[LogRecord]) -> tuple[str, str]:
    """Header rows 5 and 6, as the window draws them at a roomy size."""
    lines = render_delivery_window(
        DeliveryInput(
            records=records, issue=_ISSUE, width=80, height=40, read_at=_READ_AT, last_good_read_at=_READ_AT
        )
    )
    return lines[4].rstrip(), lines[5].rstrip()


def test_engine_report_without_checks_shows_only_under_seen() -> None:
    seen, checked = _seen_and_checked([*_opening(), _edited()])
    assert seen.startswith("seen")
    assert _EDITED_FILE in seen
    assert checked.split() == ["checked", "nothing", "yet"]


def test_local_checks_without_engine_report_show_only_under_checked() -> None:
    seen, checked = _seen_and_checked([*_opening(), _checks_local()])
    assert checked.startswith("checked")
    assert "checks passed" in checked
    assert _CHECKS_TEXT in checked
    assert seen.split() == ["seen", "nothing", "yet"]
