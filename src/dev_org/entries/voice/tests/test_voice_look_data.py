"""The status and next answers stay word for word the same (issue #2240).

Splitting the two long builders into small functions must not change one
field of what the voice reads out. Each test builds a board, runs both
builders, and compares the whole answer with the one recorded before the
split: as a digest of the full object, plus the fields a listener hears.
"""

from __future__ import annotations

import hashlib
import json
import pathlib
from datetime import UTC, datetime
from typing import Any

from dev_org.adapters.agents.quality_python import PythonAdapter
from dev_org.core.observe.quality.quality.measure import measure
from dev_org.entries.voice.look.data import _next_data, _status_data

NOW = datetime(2026, 12, 20, 12, 0, tzinfo=UTC)


def _issue(number: int, state: str, **extra: Any) -> dict[str, Any]:
    return {"issue": number, "title": f"Title {number}", "short_name": f"s{number}", "state": state, **extra}


def _busy_board() -> dict[str, Any]:
    issues = [
        _issue(1, "running", since="2026-12-20T10:00:00Z", attempt=1, priority=2),
        _issue(2, "quiet", since="2026-12-20T09:00:00Z", attempt=2, failed_attempts=1),
        _issue(3, "checking", since="2026-12-20T08:00:00Z", pr={"number": 31}),
        _issue(4, "ready", priority=1),
        _issue(5, "ready", priority=3),
        _issue(6, "ready", priority=1),
        _issue(7, "waiting", waits_for=[4], waiting_reason="dependency"),
        _issue(8, "waiting", waiting_reason="loop"),
        _issue(9, "failed", since="2026-12-20T07:00:00Z", failed_attempts=3),
        _issue(10, "done", since="2026-12-20T06:00:00Z"),
        _issue(11, "done", since="2026-12-18T06:00:00Z"),
        _issue(12, "partial", since="2026-12-20T05:00:00Z"),
        _issue(13, "epic"),
        _issue(14, "waiting", needs={"kind": "question", "asks": "Which?", "since": "2026-12-19T10:00:00Z"}),
    ]
    return {
        "project": "demo",
        "issues": issues,
        "loop": {
            "state": "running",
            "since": "2026-12-20T06:00:00Z",
            "needs_operator": True,
            "needs_asks": "Go?",
        },
        "sources": {"board": {"state": "ok"}, "log": {"state": "ok"}, "engine": {"state": "ok"}},
    }


def _empty_board() -> dict[str, Any]:
    return {"project": "demo", "issues": [], "loop": {"state": "stopped"}, "sources": {}}


def _digest(data: dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps(data, sort_keys=True, default=str).encode()).hexdigest()


def test_busy_board_status_answer_is_unchanged() -> None:
    data = _status_data(_busy_board(), NOW)
    assert data["running"]["count"] == 2
    assert [item["issue"] for item in data["running"]["issues"]] == [2, 1]
    assert [item["issue"] for item in data["next"]["issues"]] == [4, 6, 5, 7, 8, 9, 14]
    assert (data["next"]["ready"], data["next"]["waiting"], data["next"]["pick"]) == (3, 4, 4)
    assert (data["today"]["merged"], data["today"]["failed"], data["today"]["partial"]) == (1, 1, 1)
    assert data["needs_you_count"] == 2
    assert _digest(data) == BUSY_STATUS


def test_busy_board_next_answer_is_unchanged() -> None:
    data = _next_data(_busy_board(), NOW)
    assert (data["pick"], data["why"], data["why_kind"], data["tied_count"]) == (
        4,
        "priority 1",
        "lowest_number",
        2,
    )
    assert data["counts"] == {
        "running": 2,
        "checking": 1,
        "ready": 2,
        "waiting": 3,
        "failed": 1,
        "needs_you": 1,
    }
    assert data["by_cause"] == {
        "in_flight": [1, 2, 3],
        "waiting": [7, 8, 14],
        "needs_you": [14],
        "epic": [13],
    }
    assert _digest(data) == BUSY_NEXT


def test_empty_board_status_answer_is_unchanged() -> None:
    data = _status_data(_empty_board(), NOW)
    assert data["running"] == {"count": 0, "limit": 2, "issues": []}
    assert data["next"] == {"ready": 0, "waiting": 0, "pick": None, "issues": []}
    assert data["today"] == {"merged": 0, "failed": 0, "partial": 0, "issues": []}
    assert data["needs_you"] == {"count": 0, "issues": []}
    assert _digest(data) == EMPTY_STATUS


def test_empty_board_next_answer_is_unchanged() -> None:
    data = _next_data(_empty_board(), NOW)
    assert (data["pick"], data["pick_issue"], data["why"], data["why_kind"]) == (None, None, None, None)
    assert data["when"] == "when the loop starts again"
    assert _digest(data) == EMPTY_NEXT


def test_the_status_and_next_builders_stay_at_complexity_ten_or_lower() -> None:
    """The two builders and every part split out of them stay under the quality limit."""
    root = pathlib.Path(__file__).resolve().parents[5] / "src" / "dev_org"
    measured = measure(root, adapter=PythonAdapter())
    over = [
        entry["function"]
        for module in measured["modules"]
        for entry in (module.get("complex") or {}).get("over_10", [])
    ]
    watched = ("voice/look/data.py:_status_data", "voice/look/data.py:_next_data", "voice/look/board.py:")
    assert [name for name in over if name.startswith(watched)] == []


#: The digests of the four answers, taken before the split.
BUSY_STATUS = "182ce45b6bfb84f008988b1c8af873eac775bbcab666f5ec788ff29aa37c8771"
BUSY_NEXT = "0c28aa7b8e33305df4cecb4a455995541508e251093f4516de176c8c297fd744"
EMPTY_STATUS = "29098b302ffbc77dab4ee4f35d164fb4ae5c7fa24c23e5512c90de923ae62d2d"
EMPTY_NEXT = "8027c21c8145ce5b94017d4c9e32aa76c3d4e490f10b178bf44f9bae0ba34a3f"
