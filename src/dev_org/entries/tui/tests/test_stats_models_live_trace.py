"""PRs by model read a live trace's engine and model, not dev-org's own name (issue #6905).

On the live trace every pull request stood under ``dev-org/unknown``: the
opening is written by dev-org, and a Claude Code session start says its model
is ``unknown``. The engine is the source of the attempt's ``session.started``,
and the model the one its usage records name. These tests build a trace shaped
like the live one and pin both readings.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from dev_org.entries.commands import stats as stats_cmd
from dev_org.entries.commands.stats import stats_models

if TYPE_CHECKING:
    from pathlib import Path

NOW = datetime(2027, 1, 2, 14, 0, tzinfo=UTC)
START = stats_cmd.window_start(NOW, 24)
ATTEMPT = "a-t-GH-1-r1"


def ev(
    kind: str, minutes_ago: int, source: str, attempt: str = ATTEMPT, **payload: object
) -> dict[str, object]:
    """One trace record of task ``t-GH-1`` as the live log writes it."""
    when = (NOW - timedelta(minutes=minutes_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")
    return {
        "event_type": kind,
        "occurred_at": when,
        "task_id": "t-GH-1",
        "attempt_id": attempt,
        "source": source,
        "payload": payload,
    }


def _rows(*usage_models: str) -> list[dict[str, object]]:
    """A live-shaped delivery: a start naming no model, its usage, then dev-org's opening."""
    rows = [ev("session.started", 90, "claude-code", model="unknown")]
    rows += [ev("session.usage", 80 - i, "claude-code", model=m) for i, m in enumerate(usage_models)]
    rows += [ev("pr.opened", 60, "dev-org", pr=7), ev("pr.merged", 30, "dev-org", pr=7)]
    return rows


def _per_hour(rows: list[dict[str, object]]) -> dict[str, dict[str, list[int]]]:
    prs: list[dict[str, object]] = [{"number": 7, "headRefName": "b"}]
    got = stats_models.models(rows, prs, [], start=START, hours=24)["per_hour"]
    assert isinstance(got, dict)
    return got


def test_a_live_shaped_pull_request_stands_under_its_engine_and_the_model_its_usage_names() -> None:
    """``pr.opened`` from dev-org and a start with model unknown still give claude-code/claude-opus-5-5."""
    per_hour = _per_hour(_rows("", "claude-opus-5-5", "claude-haiku-4-5"))
    assert sorted(per_hour) == ["claude-code/claude-opus-5-5"]
    assert sum(per_hour["claude-code/claude-opus-5-5"]["opened"]) == 1
    assert sum(per_hour["claude-code/claude-opus-5-5"]["merged"]) == 1


def test_a_model_the_session_start_names_comes_before_the_usage() -> None:
    """A start that names its model is read first; the usage only fills a gap."""
    rows = _rows("claude-haiku-4-5")
    rows[0] = ev("session.started", 90, "claude-code", model="claude-opus-5-5")
    assert sorted(_per_hour(rows)) == ["claude-code/claude-opus-5-5"]


def test_the_model_is_unknown_only_when_neither_the_start_nor_the_usage_names_one() -> None:
    """No model anywhere keeps the engine and counts the model as unknown."""
    assert sorted(_per_hour(_rows())) == ["claude-code/unknown"]


def test_usage_of_another_attempt_never_names_this_attempts_model() -> None:
    """Only the pull request's own attempt's usage records count."""
    rows = _rows()
    rows.insert(1, ev("session.usage", 85, "claude-code", attempt="a-other", model="claude-opus-5-5"))
    assert sorted(_per_hour(rows)) == ["claude-code/unknown"]


def test_the_trace_reader_keeps_the_usage_that_names_the_model(tmp_path: Path) -> None:
    """The stats command's own trace reader hands the usage records on, not only the charts' kinds.

    The live chart still showed ``claude-code/unknown`` after the fix above,
    because the reader kept only a fixed list of kinds and ``session.usage``
    was not on it.
    """
    trace = tmp_path / "follow.jsonl"
    trace.write_text(
        "".join(json.dumps({"schema": "dev-org.event.v1", **r}) + "\n" for r in _rows("claude-opus-5-5"))
    )
    rows = stats_cmd.read_events(trace, START)
    assert "claude-code/claude-opus-5-5" in _per_hour(rows)
