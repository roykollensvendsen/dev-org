"""The Stats tab's two reads, the event log and GitHub's lists, keep their answers (issue #2830)."""

from __future__ import annotations

import ast
import inspect
import json
import shutil
import subprocess
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from dev_org.adapters.agents.quality_python import complexity
from dev_org.entries.commands import stats
from dev_org.entries.commands.stats import stats_github
from dev_org.foundation.support import hub_repo
from dev_org.service.hosts import gh_app_run

if TYPE_CHECKING:
    from pathlib import Path

    import pytest

SINCE = datetime(2026, 12, 18, 3, 0, tzinfo=UTC)
NOW = SINCE + timedelta(hours=6)
PULL_REQUESTS: stats_github.Rows = [{"number": 1}]
CI_RUNS: stats_github.Rows = [{"headBranch": "b"}]


def _line(kind: str, at: datetime) -> str:
    """One event as the log writes it: its kind first, then its time."""
    return json.dumps({"event_type": kind, "occurred_at": at.isoformat(), "payload": {}})


def test_the_event_read_keeps_only_wanted_events_and_parses_no_other(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A missing log is empty; half-written, early and unwanted lines are left out, the last two unparsed."""
    trace = tmp_path / "follow.jsonl"
    assert stats.read_events(trace, SINCE) == []

    at_start = _line("pr.merged", SINCE)
    half = _line("pr.opened", NOW)[:-5]
    early = _line("pr.merged", SINCE - timedelta(seconds=1))
    unwanted = _line("engine.output", NOW)
    not_an_event = json.dumps(["pr.merged"])
    # The wanted kind is only mentioned, so the line is parsed and then refused.
    mention = json.dumps({"about": "pr.merged", "event_type": "other", "occurred_at": NOW.isoformat()})
    no_time = json.dumps({"event_type": "pr.merged"})
    last = _line("loop.picked", NOW)
    lines = [at_start, half, early, unwanted, not_an_event, mention, no_time, last]
    trace.write_text("\n".join(lines) + "\n")
    expected = [json.loads(at_start), json.loads(last)]

    parsed: list[str] = []
    loads = json.loads

    def spy(line: bytes) -> object:
        parsed.append(line.decode().rstrip("\n"))
        return loads(line)

    monkeypatch.setattr(json, "loads", spy)
    assert stats.read_events(trace, SINCE) == expected
    assert parsed == [at_start, half, not_an_event, mention, no_time, last]


def test_only_github_lists_not_kept_are_asked_and_a_failed_ask_is_empty(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A kept list is not asked for again, a new answer is kept, and a failing ``gh`` gives empty lists."""
    asked: list[str] = []

    def ask(args: list[str]) -> stats_github.Rows:
        asked.append(args[0])
        return CI_RUNS

    kept = stats_github.Kept(tmp_path / "kept", clock=lambda: 1000.0, ask=ask)
    kept.keep("pull-requests", SINCE, 1000.0, PULL_REQUESTS)
    assert stats_github.read_both(SINCE, NOW, kept) == (PULL_REQUESTS, CI_RUNS)
    assert asked == ["run"]
    assert kept.kept("ci-runs", SINCE) == CI_RUNS
    assert stats_github.read_both(SINCE, NOW, kept) == (PULL_REQUESTS, CI_RUNS)
    assert asked == ["run"]

    def refuse(args: list[str], **_: object) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(args, 1, stdout="", stderr="no answer")

    monkeypatch.setattr(hub_repo, "hub_repository", lambda: "owner/name")
    monkeypatch.setattr(shutil, "which", lambda _name: "gh")
    monkeypatch.setattr(gh_app_run, "run_gh", refuse)
    failing = stats_github.Kept(tmp_path / "failing")
    assert stats_github.read_both(SINCE, NOW, failing) == ([], [])
    assert failing.kept("ci-runs", SINCE) is None


def test_no_function_of_the_two_reads_is_too_complex() -> None:
    """Every function in the two files is within the limit, counted as ``dev-org quality`` does."""
    over: dict[str, int] = {}
    for module in (stats, stats_github):
        functions = [
            node
            for node in ast.walk(ast.parse(inspect.getsource(module)))
            if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)
        ]
        assert functions
        over |= {f"{module.__name__}.{f.name}": complexity(f) for f in functions if complexity(f) > 10}
    assert over == {}
