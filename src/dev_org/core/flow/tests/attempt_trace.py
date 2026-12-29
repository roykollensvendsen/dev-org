"""Trace lines of made-up attempts, shared by the tests that replay late runs."""

from __future__ import annotations

import json


def attempt_events(issue: int, attempt: str, start: str, end: str, *, pr: bool) -> list[str]:
    """A started attempt and its end, as two trace lines."""
    started = {"event_type": "delivery.started", "attempt_id": attempt, "occurred_at": start}
    payload = {"external_id": f"GH-{issue}", "pr_opened": pr, "draft": pr}
    ended = {"event_type": "delivery.ended", "attempt_id": attempt, "occurred_at": end, "payload": payload}
    return [json.dumps(started), json.dumps(ended)]
