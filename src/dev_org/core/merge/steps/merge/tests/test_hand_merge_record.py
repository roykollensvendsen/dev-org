"""A merge the operator made by hand names the operator's login (GIT-R23, issue #6557).

The loop's merge door, event sink and saved merge state run each look against
a fake GitHub that answers as the real adapter does: the merged pull request
names the login that pressed merge. The operator merges a pull request dev-org
opened between two looks; the trace and the issue's comments are read after.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, cast

from dev_org.core.merge.steps.merge import MergeStateStore
from dev_org.service import settings
from dev_org.service.loop.loop_wiring import merge_pass
from dev_org.service.loop.loop_wiring.merged_issues import MergedIssues
from dev_org.service.loop.loop_wiring.timed_gateway import TimedGateway

if TYPE_CHECKING:
    from pathlib import Path

    import pytest

    from dev_org.adapters.gateway.github import GitHubAdapter

_PR = "71"
_ISSUE = "710"
_LOGIN = "roykollensvendsen"
_COMMIT = "6557" + "b" * 36


class FakeGitHub:
    """One open draft dev-org opened, closing an issue; its merge facts and the issue's comments."""

    def __init__(self) -> None:
        self.open: dict[str, dict[str, object]] = {
            _PR: {
                "number": _PR,
                "branch": f"devorg-t-GH-{_ISSUE}-fix",
                "author": "dev-org-app[bot]",
                "draft": True,  # dev-org never arms a draft, so only a hand merges it
                "body": f"Closes #{_ISSUE}",
                "updated_at": "2026-12-31T09:00:00Z",
            }
        }
        self.merged: dict[str, str] = {}
        self.comments: dict[str, list[str]] = {}

    def list_open_prs(self) -> list[dict[str, object]]:
        return list(self.open.values())

    def pr_merged(self, *, pr: str) -> bool:
        return pr in self.merged

    def merged_pull_request(self, *, pr: str) -> dict[str, object] | None:
        if pr not in self.merged:
            return None
        return {"merged": True, "merge_commit": self.merged[pr], "merged_by": _LOGIN}

    def pr_merge_status(self, *, pr: str) -> dict[str, object]:
        del pr
        return {"state": "blocked", "failed_checks": []}

    def main_head_sha(self) -> str:
        return "main"

    def read_issue(self, external_id: str) -> dict[str, object]:
        del external_id
        return {"state": "open"}

    def issue_comments(self, external_id: str) -> list[str]:
        return list(self.comments.get(external_id, []))

    def add_issue_comment(self, external_id: str, body: str) -> None:
        self.comments.setdefault(external_id, []).append(body)


def _look(github: FakeGitHub, state: Path) -> None:
    """One look of the loop's merge pass, wired as ``loop_merge_pass`` wires it."""
    door = merge_pass.loop_merge_front(TimedGateway)
    adapter = cast("GitHubAdapter", github)  # the fake stands in for the adapter the door opens
    service = door.service(adapter, MergeStateStore(state), on_event=merge_pass.merge_event_sink())
    service.run_once(github.list_open_prs())


def _looks_around_a_hand_merge(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> FakeGitHub:
    """A look before the operator's merge, then three after it."""
    monkeypatch.setattr(settings, "CONFIG_DIR", tmp_path)
    monkeypatch.setenv("DEVORG_LOG_DIR", str(tmp_path / "log"))
    state = tmp_path / "merge-state.json"
    state.write_text(json.dumps({"enabled": True, "shadow_rounds": 0}), encoding="utf-8")
    github = FakeGitHub()
    _look(github, state)
    del github.open[_PR]
    github.merged[_PR] = _COMMIT
    for _ in range(3):
        _look(github, state)
    return github


def _traced_merges(tmp_path: Path) -> list[dict[str, object]]:
    rows = [json.loads(line) for line in (tmp_path / "follow.jsonl").read_text(encoding="utf-8").splitlines()]
    return [row["payload"] for row in rows if row["event_type"] == "pr.merged"]


def test_a_hand_merge_event_names_the_operators_login_and_the_rule_by_hand(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Criterion 1: the next look writes one ``pr.merged`` by the operator's login, rule by hand."""
    _looks_around_a_hand_merge(tmp_path, monkeypatch)

    [traced] = _traced_merges(tmp_path)
    assert traced["by"] == _LOGIN
    assert traced["rule"] == "by_hand"
    assert traced["approved_by"] == "the operator, by merging it"
    assert traced["merge_commit"] == _COMMIT


def test_a_hand_merge_leaves_one_merged_comment_in_the_usual_form(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Criterion 2: one merged comment, laid out as dev-org's own merges lay theirs, naming the login."""
    github = _looks_around_a_hand_merge(tmp_path, monkeypatch)

    [comment] = github.comments[_ISSUE]
    lines = comment.splitlines()
    assert lines[0].startswith(f"Merged by the operator ({_LOGIN}) on ")
    for line in ("Rule: none. The operator merged by hand.", "Approved by: the operator, by merging it."):
        assert line in lines
    assert "Needs you: nothing." in lines
    assert lines[-1] == f"<!-- devorg:merged pr={_PR} -->"


def test_later_looks_write_no_second_event_or_comment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Criterion 3: three looks after the merge leave one event and one comment."""
    github = _looks_around_a_hand_merge(tmp_path, monkeypatch)

    assert len(_traced_merges(tmp_path)) == 1
    assert len(github.comments[_ISSUE]) == 1


def test_the_stall_watch_still_reads_a_login_merge_as_made_by_hand(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A merge by hand naming a login is not counted as dev-org's own merge."""
    _looks_around_a_hand_merge(tmp_path, monkeypatch)

    [row] = MergedIssues(tmp_path / "follow.jsonl").rows({_ISSUE: ""}) or []
    assert row["pr"] == _PR
    assert row["own"] is False
