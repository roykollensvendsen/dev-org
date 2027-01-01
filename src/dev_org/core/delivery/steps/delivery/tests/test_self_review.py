"""A delivery's self-review round before its pull request opens (issue #4282)."""

from __future__ import annotations

import functools
import json
import pathlib
import subprocess
import threading
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from dev_org.core.delivery.steps.delivery import self_review, self_review_step
from dev_org.core.delivery.steps.delivery.open_pr import Opening, open_reviewed_pr
from dev_org.core.delivery.steps.delivery.self_review import (
    EVENT,
    FixHooks,
    SelfReviewInput,
    facts_of,
    run_self_review,
)
from dev_org.core.observe.quality.quality import self_reviews
from dev_org.core.observe.quality.quality.self_reviews import outcome_counts, outcome_line, read_rounds
from dev_org.entries.commands import quality as quality_command

if TYPE_CHECKING:
    import pytest

DIFF = (
    "diff --git a/src/dev_org/core/a.py b/src/dev_org/core/a.py\n"
    "--- a/src/dev_org/core/a.py\n+++ b/src/dev_org/core/a.py\n"
    "+from dev_org.foundation.state import forms\n+x = 1\n-y = 2\n"
)
ISSUE = "Title\n\n## Expected files\n\n- src/dev_org/core/a.py\n\n## Depends on\n"
WHERE = {"task_id": "t", "attempt_id": "a", "external_id": "GH-1"}


class Engine:
    """A fake engine: the self-review answers ``self_answer``, the text review keeps the body."""

    def __init__(self, self_answer: str, *, hang: threading.Event | None = None) -> None:
        self.self_answer, self.hang = self_answer, hang

    def review_text(self, prompt: str, cwd: str) -> str:
        del cwd
        if prompt.startswith("Look back at the code"):
            if self.hang is not None:
                self.hang.wait(5)
            return self.self_answer
        return json.dumps({"intent": [], "changed": [], "push_on": [], "findings": []})


class Gateway:
    def __init__(self, order: list[str]) -> None:
        self.order = order

    def open_pr(self, **kwargs: object) -> str:
        del kwargs
        self.order.append("pr.opened")
        return "7"


def _git(*args: str, **kwargs: object) -> str:
    del kwargs
    return DIFF if args[0] == "diff" else ""


def _open(engine: Engine) -> tuple[list[str], list[dict[str, object]], str]:
    order: list[str] = []
    events: list[dict[str, object]] = []

    def emit(event: dict[str, object]) -> None:
        events.append(event)
        order.append(str(event["event_type"]))

    opening = Opening(Gateway(order), engine, _git, emit, pathlib.Path())
    fields = {"actor": "x", "branch": "b", "title": "T", "body": "## Intent\nx", "draft": False}
    number, _ = open_reviewed_pr(opening, WHERE, {**fields, "labels": [], "issue": ISSUE})
    return order, events, number


def test_self_review_runs_beside_the_text_review_before_the_pull_request_opens() -> None:
    order, events, number = _open(Engine('{"outcome": "nothing", "reason": "simple enough"}'))
    assert number == "7"
    assert order == [EVENT, "pr.reviewed", "pr.opened"]
    payload = events[0]["payload"]
    assert isinstance(payload, dict)
    assert payload["outcome"] == "nothing"
    assert payload["added"] == 2
    assert payload["new_imports"] == ["dev_org.core.a -> dev_org.foundation.state"]


def test_a_late_self_review_still_opens_the_pull_request(monkeypatch: object) -> None:
    late = functools.partial(SelfReviewInput, limit=0.2)
    monkeypatch.setattr(self_review_step, "SelfReviewInput", late)  # type: ignore[attr-defined]
    hang = threading.Event()
    try:
        order, events, number = _open(Engine('{"outcome": "nothing"}', hang=hang))
    finally:
        hang.set()
    assert number == "7"
    assert order[-1] == "pr.opened"
    payload = events[0]["payload"]
    assert isinstance(payload, dict)
    assert payload["outcome"] == "failed"
    assert "longer than" in str(payload["error"])


def test_an_unreadable_self_review_still_opens_the_pull_request() -> None:
    order, events, _ = _open(Engine("no json here"))
    assert order[-1] == "pr.opened"
    assert events[0]["payload"]["outcome"] == "failed"  # type: ignore[index]


def _hooks(changed: list[str], *, passes: bool, kept: list[str], dropped: list[str]) -> FixHooks:
    return FixHooks(
        changed=lambda: changed,
        run_tests=lambda _files: passes,
        keep=lambda files, _message: kept.extend(files),
        drop=dropped.extend,
        open_titles=lambda: ["Split the runner"],
    )


def _round(answer: str, hooks: FixHooks) -> str:
    given = SelfReviewInput(DIFF, facts_of(DIFF), ("src/dev_org/core/a.py",))
    return run_self_review(Engine(answer), given, hooks, emit=lambda _event: None, where=WHERE).outcome


def test_a_fix_is_kept_only_inside_the_expected_files_when_the_tests_pass() -> None:
    kept: list[str] = []
    dropped: list[str] = []
    fix = '{"outcome": "fix", "message": "refactor: x"}'
    assert _round(fix, _hooks(["src/dev_org/core/a.py"], passes=True, kept=kept, dropped=dropped)) == "fix"
    assert kept == ["src/dev_org/core/a.py"]
    failing = _hooks(["src/dev_org/core/a.py"], passes=False, kept=kept, dropped=dropped)
    assert _round(fix, failing) == "fix_dropped"
    outside = _hooks(["src/other.py"], passes=True, kept=kept, dropped=dropped)
    assert _round(fix, outside) == "fix_dropped"
    assert dropped == ["src/dev_org/core/a.py", "src/other.py"]


def test_a_cleanup_an_open_issue_covers_is_not_proposed_again() -> None:
    hooks = _hooks([], passes=True, kept=[], dropped=[])
    assert _round('{"outcome": "cleanup", "title": "Split the runner"}', hooks) == "cleanup_covered"
    assert _round('{"outcome": "cleanup", "title": "Reuse the parser"}', hooks) == "cleanup"


def test_outcome_counts_cover_the_last_fourteen_days() -> None:
    now = datetime(2026, 12, 25, tzinfo=UTC)

    def event(outcome: str, days_ago: int) -> dict[str, object]:
        at = (now - timedelta(days=days_ago)).isoformat()
        return {"event_type": EVENT, "occurred_at": at, "payload": {"outcome": outcome}}

    events = [event("nothing", 1), event("nothing", 3), event("fix", 13), event("failed", 20)]
    counts = outcome_counts(events, now)
    assert counts["nothing"] == 2
    assert counts["fix"] == 1
    assert counts["failed"] == 0


def test_the_trace_reader_counts_the_self_review_outcomes_of_fourteen_days(tmp_path: pathlib.Path) -> None:
    now = datetime(2026, 12, 25, tzinfo=UTC)
    recent = {
        "event_type": EVENT,
        "occurred_at": (now - timedelta(days=2)).isoformat(),
        "payload": {"outcome": "fix"},
    }
    old = {**recent, "occurred_at": (now - timedelta(days=30)).isoformat()}
    trace = tmp_path / "follow.jsonl"
    trace.write_text(
        "\n".join([json.dumps(recent), json.dumps(old), "not json", '{"event_type": "x"}']) + "\n"
    )
    line = outcome_line(read_rounds(trace), now)
    assert line.startswith("self-review 14d")
    assert "fix 1" in line
    assert "nothing 0" in line
    assert read_rounds(tmp_path / "missing.jsonl") == []


def test_a_fix_is_tested_again_in_the_sandbox_without_credentials(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: dict[str, object] = {}

    def run(command: str, **kwargs: object) -> subprocess.CompletedProcess[str]:
        seen["command"], seen["env"] = command, kwargs["env"]
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setenv("GH_TOKEN", "secret")
    monkeypatch.setattr(self_review_step, "run_check", run)
    assert self_review_step.sandboxed_tests(tmp_path)(["tests/test_a.py"])
    assert seen["command"] == "uv run pytest -q -x tests/test_a.py"
    env = seen["env"]
    assert isinstance(env, dict)
    assert "GH_TOKEN" not in env
    assert str(tmp_path) in env["HOME"]


def test_a_fix_whose_tests_run_too_long_is_dropped(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def run(command: str, **kwargs: object) -> subprocess.CompletedProcess[str]:
        raise subprocess.TimeoutExpired(command, float(str(kwargs["timeout"])))

    monkeypatch.setattr(self_review_step, "run_check", run)
    assert not self_review_step.sandboxed_tests(tmp_path, limit=1)(["tests/test_a.py"])


def test_dev_org_quality_prints_how_the_self_reviews_of_fourteen_days_ended(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    now = datetime(2026, 12, 25, tzinfo=UTC)
    rounds = [
        {"event_type": EVENT, "occurred_at": (now - timedelta(days=d)).isoformat(), "payload": {"outcome": o}}
        for o, d in (("nothing", 1), ("cleanup", 4), ("failed", 40))
    ]
    (tmp_path / "follow.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rounds))
    monkeypatch.setenv("DEVORG_CONFIG_DIR", str(tmp_path))
    line = quality_command.self_review_line(now)
    assert "nothing 1" in line
    assert "cleanup 1" in line
    assert "failed 0" in line


def test_the_counter_reads_the_event_the_round_writes() -> None:
    assert self_reviews.EVENT == self_review.EVENT
