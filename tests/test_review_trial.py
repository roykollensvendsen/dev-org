"""The review trial gives a fresh session the issue and diff only (issue #4483)."""

from __future__ import annotations

import json
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).parent.parent / "scripts"))

import review_trial as trial


def _change() -> trial.Change:
    return trial.Change(number=7, base="abc123", issue="Count the repairs", diff="+def count(): ...")


def test_brief_holds_issue_and_diff_and_asks_for_three_faults_with_a_way_to_show_them() -> None:
    brief = trial.prompt(_change())
    assert "Count the repairs" in brief
    assert "+def count(): ..." in brief
    assert "at most 3 faults" in brief
    assert "way to show it" in brief


def test_reviewer_answer_keeps_at_most_three_faults() -> None:
    listed = [{"fault": f"f{n}", "where": "a.py:1", "show": "run it"} for n in range(5)]
    answer = "Here: " + json.dumps({"faults": listed})
    assert [fault["fault"] for fault in trial.faults(answer)] == ["f0", "f1", "f2"]


def test_unreadable_answer_has_no_faults() -> None:
    assert trial.faults("no json here") == []
    assert trial.faults("{not json}") == []


def test_engine_result_gives_faults_tokens_and_price() -> None:
    answer = {
        "result": json.dumps({"faults": [{"fault": "off by one", "where": "x.py:3", "show": "count([])"}]}),
        "usage": {"input_tokens": 10, "cache_read_input_tokens": 90, "output_tokens": 5},
        "total_cost_usd": 0.25,
    }
    result = trial.review_from(7, answer, 12.34)
    assert result.faults[0]["fault"] == "off by one"
    assert (result.input_tokens, result.output_tokens) == (100, 5)
    assert (result.cost_usd, result.seconds) == (0.25, 12.3)


def test_engine_may_only_read() -> None:
    command = trial.engine_command("sonnet")
    assert "Edit,Write,NotebookEdit" in command
    assert all("gh" not in tool for tool in trial.READ_TOOLS.split(","))


def test_reading_a_change_only_reads_github_and_leaves_out_the_writers_text(monkeypatch) -> None:
    calls: list[list[str]] = []
    answers = {
        "view": json.dumps({"baseRefOid": "abc123", "closingIssuesReferences": [{"number": 4480}]}),
        "issue": "Count the repairs\n\nCriteria",
        "diff": "+line",
    }

    def run(command: list[str], timeout: float = 120) -> str:
        del timeout
        calls.append(command)
        return answers["view" if command[1:3] == ["pr", "view"] else command[2]]

    monkeypatch.setattr(trial, "_run", run)
    change = trial.read_change(3540)
    assert change == trial.Change(3540, "abc123", "Count the repairs\n\nCriteria", "+line")
    assert all(command[2] in {"view", "diff"} for command in calls)
    assert "body" not in calls[0][-1]


def test_review_checks_out_the_base_asks_a_fresh_session_and_removes_the_checkout(
    monkeypatch, tmp_path
) -> None:
    calls: list[list[str]] = []
    engine = {"result": '{"faults": []}', "usage": {}, "total_cost_usd": 0.1}

    def run(command: list[str], timeout: float = 120) -> str:
        del timeout
        calls.append(command)
        return json.dumps(engine) if "claude" in command else ""

    monkeypatch.setattr(trial, "_run", run)
    result = trial.review(_change(), tmp_path, "sonnet", 60)
    assert result.cost_usd == 0.1
    assert calls[0][3:6] == ["worktree", "add", "--detach"]
    assert calls[0][-1] == "abc123"
    assert calls[1][:3] == ["env", "-u", "CLAUDECODE"]
    assert calls[1][-1] == trial.prompt(_change())
    assert calls[2][3:5] == ["worktree", "remove"]
