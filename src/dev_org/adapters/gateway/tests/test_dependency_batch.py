"""The dependencies are asked of GitHub in one query, not one call each (issue #6750)."""

from __future__ import annotations

import json
import subprocess

from dev_org.adapters.gateway import dependency_reads

_ANSWER = {
    "data": {
        "repository": {
            "n4": {"__typename": "Issue", "state": "CLOSED", "stateReason": "COMPLETED"},
            "n5": {"__typename": "Issue", "state": "CLOSED", "stateReason": "NOT_PLANNED"},
            "n6": {"__typename": "PullRequest", "state": "MERGED"},
            "n7": {"__typename": "PullRequest", "state": "OPEN"},
            "n8": None,
            "n9": None,
            "n3": {"__typename": "Issue", "state": "CLOSED", "stateReason": "COMPLETED"},
        }
    },
    "errors": [{"type": "NOT_FOUND", "path": ["repository", "n8"]}],
}


def _result(returncode: int, stdout: str) -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess([], returncode, stdout, "")


def _runner(calls: list[list[str]], graphql: subprocess.CompletedProcess[str]):
    def run(cmd: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        del kwargs
        calls.append(cmd)
        if "list" in cmd:
            return _result(0, json.dumps([{"number": 3, "stateReason": "COMPLETED"}]))
        if "graphql" in cmd:
            return graphql
        return _result(1, "")

    return run


def test_every_dependency_is_read_in_one_query() -> None:
    calls: list[list[str]] = []
    run = _runner(calls, _result(1, json.dumps(_ANSWER)))
    numbers = {"3", "4", "5", "6", "7", "8", "9"}
    states = dependency_reads.closed_dependency_states("gh", "o/r", numbers, run=run)
    assert states == {
        "3": "completed",
        "4": "completed",
        "5": "not_planned",
        "6": "completed",
        "7": "open",
        "8": "not_found",
    }
    assert calls == [["gh", "api", "graphql", "-f", calls[0][4]]]


def test_a_failed_query_falls_back_to_one_read_each() -> None:
    calls: list[list[str]] = []
    run = _runner(calls, _result(1, "gh: boom"))
    states = dependency_reads.closed_dependency_states("gh", "o/r", {"4", "5"}, run=run)
    assert states == {}
    assert "list" in calls[1]
    assert len([cmd for cmd in calls if "view" in cmd]) == 2
