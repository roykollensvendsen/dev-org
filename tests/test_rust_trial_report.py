"""The Rust trial report prints what each issue came to (issue #3316)."""

from __future__ import annotations

import json
import pathlib
import subprocess
import sys

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).parent.parent / "scripts"))

import rust_trial_report as report

REPO = "roykollensvendsen/devorg-rust-trial"
OTHER = "roykollensvendsen/dev-org"


def _record(
    event_type: str, issue: int | None, at: str, repo: str = REPO, **payload: object
) -> dict[str, object]:
    return {
        "event_type": event_type,
        "task_id": f"t-GH-{issue}" if issue else "",
        "occurred_at": f"2026-12-24T{at}:00+00:00",
        "repo": repo,
        "payload": payload,
    }


def _ended(
    issue: int, at: str, reason: str, pr: str | None = None, *, draft: bool = False
) -> dict[str, object]:
    return _record("delivery.ended", issue, at, reason=reason, pr=pr, pr_opened=pr is not None, draft=draft)


FIXTURE = [
    # Issue 1: one attempt, merged.
    _record("loop.picked", 1, "10:00", attempt=1),
    _record("pr.opened", 1, "10:08", pr="11", draft=False),
    _ended(1, "10:08", "opened a pull request", "11"),
    _record("pr.merged", None, "10:12", pr="11"),
    # Issue 2: two attempts, left as a draft.
    _record("loop.picked", 2, "10:00", attempt=1),
    _ended(2, "10:10", "tests failed", "12", draft=True),
    _record("loop.picked", 2, "10:20", attempt=2),
    _ended(2, "10:30", "acceptance criterion 2 has no test", "12", draft=True),
    # Issue 3: one attempt, no pull request.
    _record("loop.picked", 3, "11:00", attempt=1),
    _ended(3, "11:05", "the engine made no commit"),
    # Issue 4: picked, still running.
    _record("loop.picked", 4, "11:00", attempt=1),
    # Another repository's issue with the same number never counts.
    _record("loop.picked", 1, "09:00", repo=OTHER, attempt=1),
    _record("pr.merged", None, "10:11", repo=OTHER, pr="11"),
]


@pytest.fixture
def trace(tmp_path: pathlib.Path) -> pathlib.Path:
    path = tmp_path / "follow.jsonl"
    lines = [json.dumps(record) for record in FIXTURE]
    path.write_text("\n".join([*lines, "not json"]) + "\n", encoding="utf-8")
    return path


def _run(capsys: pytest.CaptureFixture[str], *argv: str) -> str:
    assert report.main(list(argv)) == 0
    return capsys.readouterr().out


def test_each_trial_issue_gets_one_line_with_its_end(
    trace: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    lines = _run(capsys, REPO, "--trace", str(trace)).splitlines()
    assert lines == [
        "issue #1: 1 attempt(s), merged pull request, 12 min",
        "issue #2: 2 attempt(s), draft, 30 min, reason: acceptance criterion 2 has no test",
        "issue #3: 1 attempt(s), no pull request, 5 min, reason: the engine made no commit",
        "issue #4: 1 attempt(s), still open, -",
    ]


def test_the_json_report_holds_the_same_facts(
    trace: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    document = json.loads(_run(capsys, REPO, "--json", "--trace", str(trace)))
    assert document == [
        {"issue": 1, "attempts": 1, "end": "merged pull request", "minutes": 12.0, "reason": ""},
        {
            "issue": 2,
            "attempts": 2,
            "end": "draft",
            "minutes": 30.0,
            "reason": "acceptance criterion 2 has no test",
        },
        {
            "issue": 3,
            "attempts": 1,
            "end": "no pull request",
            "minutes": 5.0,
            "reason": "the engine made no commit",
        },
        {"issue": 4, "attempts": 1, "end": "still open", "minutes": None, "reason": ""},
    ]


def test_a_repository_with_no_records_gives_an_empty_report(
    trace: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert json.loads(_run(capsys, "someone/elsewhere", "--json", "--trace", str(trace))) == []
    assert _run(capsys, "someone/elsewhere", "--trace", str(trace)) == ""
    assert json.loads(_run(capsys, REPO, "--json", "--trace", str(trace.with_name("missing.jsonl")))) == []


def test_the_report_reads_only_the_trace(
    trace: pathlib.Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    def refuse(*args: object, **_kwargs: object) -> None:
        pytest.fail(f"the report started a subprocess: {args}")

    monkeypatch.setattr(subprocess, "Popen", refuse)
    monkeypatch.setattr(subprocess, "run", refuse)
    before = trace.read_bytes()
    assert _run(capsys, REPO, "--trace", str(trace))
    assert trace.read_bytes() == before
    assert "subprocess" not in pathlib.Path(report.__file__).read_text(encoding="utf-8").split('"""', 2)[2]


def test_the_default_trace_is_in_the_config_folder(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("DEVORG_CONFIG_DIR", str(tmp_path))
    (tmp_path / "follow.jsonl").write_text(json.dumps(FIXTURE[8]) + "\n", encoding="utf-8")
    assert report.default_trace() == tmp_path / "follow.jsonl"
    assert _run(capsys, REPO).startswith("issue #3: 1 attempt(s), still open")
