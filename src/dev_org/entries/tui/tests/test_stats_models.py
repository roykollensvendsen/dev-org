"""Per model, the pull requests dev-org opened and merged (issue #4469).

The ``dev-org stats --json`` document carries a ``models`` part: for each
engine and model, the pull requests opened and merged hour by hour, plus per
model how many passed CI on the first run, out of those with a verdict, and
the median picks per merged pull request. A pull request whose model was not
recorded counts under ``unknown``. These tests pin that the three come out of
what the trace recorded, never guessed.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from dev_org.entries.commands import stats as stats_cmd
from dev_org.entries.commands.stats import stats_checks, stats_models, stats_series

if TYPE_CHECKING:
    import pathlib

NOW = datetime(2026, 12, 25, 14, 0, tzinfo=UTC)
START = stats_cmd.window_start(NOW, 24)


def at(minutes_ago: int) -> str:
    return (NOW - timedelta(minutes=minutes_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")


def ev(
    kind: str,
    minutes_ago: int,
    task: str,
    source: str = "claude-code",
    attempt: str = "a1",
    **payload: object,
) -> dict[str, object]:
    """One trace record as the log writes it: its kind, its time, and who ran it."""
    return {
        "event_type": kind,
        "occurred_at": at(minutes_ago),
        "task_id": task,
        "attempt_id": attempt,
        "source": source,
        "payload": payload,
    }


# Model A (claude-code/a-model): picked twice, its PR 1 passed CI first try.
# Model B (opencode/b-model): picked once, its PR 2 failed CI first try.
# The third PR has no session start recorded, so it counts under unknown/unknown.
ROWS = [
    ev("loop.picked", 135, "a"),
    ev("session.started", 133, "a", model="a-model"),
    ev("pr.opened", 120, "a", pr=1),
    ev("loop.picked", 90, "a"),
    ev("pr.merged", 60, "a", pr=1),
    ev("loop.picked", 100, "b", source="opencode"),
    ev("session.started", 98, "b", source="opencode", model="b-model"),
    ev("pr.opened", 80, "b", source="opencode", pr=2),
    ev("pr.merged", 45, "b", source="opencode", pr=2),
    ev("loop.picked", 70, "c"),
    ev("pr.opened", 60, "c", pr=3),
    ev("pr.merged", 30, "c", pr=3),
]
PRS: list[dict[str, object]] = [
    {"number": 1, "mergedAt": at(60), "headRefName": "a"},
    {"number": 2, "mergedAt": at(45), "headRefName": "b"},
    {"number": 3, "mergedAt": at(30), "headRefName": "c"},
]


def run(branch: str, minutes_ago: int, minutes: int, conclusion: str = "success") -> dict[str, object]:
    return {
        "headBranch": branch,
        "status": "completed",
        "conclusion": conclusion,
        "createdAt": at(minutes_ago),
        "startedAt": at(minutes_ago),
        "updatedAt": at(minutes_ago - minutes),
    }


RUNS: tuple[dict[str, object], ...] = (
    run("a", 100, 5),  # model A's PR 1: first run passed
    run("b", 70, 6, "failure"),  # model B's PR 2: first run failed
)


def _models() -> dict[str, object]:
    return stats_models.models(ROWS, PRS, stats_checks.ci_runs(RUNS), start=START, hours=24)


def _doc(tmp_path: pathlib.Path) -> dict[str, object]:
    trace = tmp_path / "follow.jsonl"
    trace.write_text("".join(json.dumps(r) + "\n" for r in ROWS))
    events = stats_cmd.read_events(trace, START - timedelta(days=1))
    recorded = stats_series.Recorded(events, 0, RUNS)
    return stats_cmd.stats_document([], PRS, now=NOW, window="24h", recorded=recorded)


def test_the_models_part_lists_every_engine_and_model_hour_by_hour(
    tmp_path: pathlib.Path,
) -> None:
    """The ``--json`` document carries the models part, opened and merged per hour."""
    doc = _doc(tmp_path)
    models = doc["models"]
    assert isinstance(models, dict)
    assert "per_hour" in models
    per_hour = models["per_hour"]
    assert isinstance(per_hour, dict)
    assert "claude-code/a-model" in per_hour
    assert "opencode/b-model" in per_hour
    assert "unknown/unknown" in per_hour
    for row in per_hour.values():
        assert len(row["opened"]) == 24
        assert len(row["merged"]) == 24


def test_the_models_merged_counts_add_up_to_the_documents_merges(
    tmp_path: pathlib.Path,
) -> None:
    """Every model's merged PRs, the unrecorded ones under unknown, sum to the merges."""
    doc = _doc(tmp_path)
    per_hour = doc["models"]["per_hour"]
    merged = [sum(row["merged"]) for row in per_hour.values()]
    assert merged == [1, 1, 1]
    assert sum(merged) == sum(doc["merges"]["per_hour"])


def test_each_model_gives_first_run_ci_and_the_median_picks_per_merged_pull_request() -> None:
    """Passed first run out of verdicts, and the median picks of the merged PRs."""
    stats = _models()["stats"]
    assert stats["a-model"] == {"passed_first_run": 1, "with_verdict": 1, "attempts_median": 2.0}
    assert stats["b-model"] == {"passed_first_run": 0, "with_verdict": 1, "attempts_median": 1.0}
    assert stats["unknown"] == {"passed_first_run": 0, "with_verdict": 0, "attempts_median": 1.0}


def test_a_model_without_a_merged_pull_request_shows_null_not_zero() -> None:
    """A model that only opened shows no median attempts, never 0."""
    rows = [*ROWS, ev("session.started", 40, "d", source="opencode", model="d-model")]
    rows.append(ev("pr.opened", 30, "d", source="opencode", pr=4))
    stats = stats_models.models(rows, PRS, stats_checks.ci_runs(RUNS), start=START, hours=24)["stats"]
    assert "d-model" in stats
    assert stats["d-model"]["attempts_median"] is None


def test_a_pull_request_whose_model_was_not_recorded_counts_under_unknown() -> None:
    """Two recorded models and one unrecorded pull request pin all three rows."""
    per_hour = _models()["per_hour"]
    rows = sorted(per_hour)
    assert rows == ["claude-code/a-model", "opencode/b-model", "unknown/unknown"]
    # The unrecorded PR is the one that merged at 30 minutes ago; with no session
    # start its engine is unknown too, whatever wrote its opening (issue #6905).
    assert sum(per_hour["unknown/unknown"]["merged"]) == 1
