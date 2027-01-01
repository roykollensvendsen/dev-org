"""A scenario run tells split, refused and retried cases apart (issue #2594).

Each test runs the real command with the real ``gh`` watch. Only the ``gh``
answers, the board that files the issues and the loop are stand-ins.
"""

from __future__ import annotations

import json
import subprocess
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

import pytest

from dev_org.cli import build_parser
from dev_org.core.merge.gate.comments import FAULT_WORDS, render_not_a_slice_comment
from dev_org.core.plan.slices.split.render import render_ask_split_note
from dev_org.entries.commands import scenario as scenario_cmd
from dev_org.entries.commands.scenario import scenario_run as run_cmd
from dev_org.service import settings
from dev_org.service.hosts import gh_app_run

if TYPE_CHECKING:
    import pathlib
    from collections.abc import Callable

OPEN: dict[str, Any] = {"state": "OPEN", "stateReason": None, "closedAt": None, "comments": []}
MERGED: dict[str, Any] = {
    "state": "CLOSED",
    "stateReason": "COMPLETED",
    "closedAt": "2026-12-17T10:05:00Z",
    "closedByPullRequestsReferences": [{"number": 9}],
    "comments": [],
}
PR = {"createdAt": "2026-12-17T10:01:00Z", "mergedAt": "2026-12-17T10:04:00Z"}


def _with_note(issue: dict[str, Any], body: str) -> dict[str, Any]:
    """The recorded issue with a person's comment and then dev-org's note."""
    return {**issue, "comments": [{"body": "I will look at this."}, {"body": body}]}


def _ended(attempt: str, at: datetime, number: int = 1) -> dict[str, object]:
    """The trace's record of one attempt's end."""
    return {
        "event_type": "delivery.ended",
        "task_id": f"t-GH-{number}",
        "attempt_id": attempt,
        "occurred_at": at.isoformat(),
    }


class OneIssueBoard:
    """A test project with nothing open and one prepared change; it files its one issue as number 1."""

    def open_pull_requests(self) -> list[str]:
        return []

    def open_issues(self) -> list[str]:
        return []

    def branches(self) -> list[str]:
        return ["solutions/one"]

    def file_issue(self, *, title: str, body: str, labels: tuple[str, ...]) -> str:
        assert (title, body, labels) == ("A case", "Do it.", ())
        return "1"


class IdleLoop:
    """A loop that never changes anything: the recorded answers already hold the end."""

    def look(self) -> None:
        """Nothing to do."""

    def stop(self) -> None:
        """Nothing to stop."""


Report = tuple[int, dict[str, Any], str]


@pytest.fixture
def report(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> Callable[..., Report]:
    """Run a one-case scenario against a recorded issue: exit code, JSON row, text report."""
    ticks = iter(range(1000))
    monkeypatch.setenv("DEVORG_ENGINE_SCRIPT", "script.toml")
    monkeypatch.setattr(settings, "CONFIG_DIR", tmp_path)
    monkeypatch.setattr(scenario_cmd, "BOARD_FACTORY", lambda _repo: OneIssueBoard())
    monkeypatch.setattr(run_cmd, "LOOP_FACTORY", IdleLoop)
    monkeypatch.setattr(run_cmd, "CLOCK", lambda: next(ticks))

    def _run(
        issue: dict[str, Any], outcome: str, reason: str = "", trace: tuple[dict[str, object], ...] = ()
    ) -> Report:
        def run_gh(command: list[str], **_: str) -> subprocess.CompletedProcess[str]:
            answer = issue if command[1] == "issue" else PR
            asked = {name: answer.get(name) for name in command[-1].split(",")}
            return subprocess.CompletedProcess(command, 0, json.dumps(asked), "")

        monkeypatch.setattr(gh_app_run, "run_gh", run_gh)
        (tmp_path / "follow.jsonl").write_text("".join(json.dumps(r) + "\n" for r in trace), encoding="utf-8")
        file = tmp_path / "scenario.toml"
        file.write_text(
            f'[[case]]\nkey = "one"\ntitle = "A case"\nbody = "Do it."\n'
            f'outcome = "{outcome}"\nreason = "{reason}"\n',
            encoding="utf-8",
        )
        argv = ["scenario", "run", "--repo", "me/test", "--file", str(file), "--limit", "3"]
        scenario_cmd.scenario(build_parser().parse_args([*argv, "--json"]))
        row = json.loads(capsys.readouterr().out)["cases"][0]
        code = scenario_cmd.scenario(build_parser().parse_args(argv))
        return code, row, capsys.readouterr().out

    return _run


def _split_note() -> str:
    return render_ask_split_note(1, proposal=None, first_paragraph="**Needs you: a split.** #1 is too large.")


def test_split_and_retried_cases_are_reported_as_what_they_are(report: Callable[..., Report]) -> None:
    code, row, _ = report(_with_note(OPEN, _split_note()), "split")
    assert (code, row["actual"], row["passed"]) == (0, "split", True)

    soon = datetime.now(UTC) + timedelta(hours=1)
    trace = (_ended("a-first", soon), _ended("a-second", soon))
    code, row, _ = report(MERGED, "merged-after-retry", trace=trace)
    assert (code, row["actual"], row["passed"]) == (0, "merged-after-retry", True)


def test_a_first_attempt_that_merges_is_no_retry(report: Callable[..., Report]) -> None:
    now = datetime.now(UTC)
    soon, before = now + timedelta(hours=1), now - timedelta(hours=1)
    # An older project's issue 1, another issue's attempt, and the same end told twice.
    others = (_ended("a-old", before), _ended("a-other", soon, number=2))
    trace = (*others, _ended("a-only", soon), _ended("a-only", soon))
    _, row, _ = report(MERGED, "merged-after-retry", trace=trace)
    assert (row["actual"], row["passed"]) == ("merged", False)


def _refusal(*codes: str) -> str:
    return render_not_a_slice_comment(1, [(code, FAULT_WORDS[code]) for code in codes])


def test_an_open_refused_issue_is_reported_with_its_fault(report: Callable[..., Report]) -> None:
    _, row, text = report(_with_note(OPEN, _refusal("no_files")), "refused", "no list of files")
    assert (row["actual"], row["actual_reason"]) == ("refused", "no list of files")
    assert "actual refused (no list of files)" in text


def test_a_refused_case_passes_only_for_its_own_reason(report: Callable[..., Report]) -> None:
    code, row, _ = report(_with_note(OPEN, _refusal("no_files")), "refused", "no list of files")
    assert (code, row["passed"]) == (0, True)

    code, row, text = report(_with_note(OPEN, _refusal("no_why")), "refused", "no list of files")
    assert (code, row["passed"]) == (1, False)
    assert (row["expected_reason"], row["actual_reason"]) == ("no list of files", "does not say why")
    assert "FAIL #1 one: expected refused (no list of files), actual refused (does not say why)" in text


def test_a_case_refused_for_more_or_for_nothing_fails(report: Callable[..., Report]) -> None:
    _, row, _ = report(_with_note(OPEN, _refusal("no_why", "no_files")), "refused", "no list of files")
    assert (row["passed"], row["actual_reason"]) == (False, "does not say why; no list of files")

    closed = {**OPEN, "state": "CLOSED", "stateReason": "NOT_PLANNED", "closedAt": "2026-12-17T10:05:00Z"}
    _, row, _ = report(closed, "refused", "no list of files")
    assert (row["passed"], row["actual_reason"]) == (False, "no reason named")
