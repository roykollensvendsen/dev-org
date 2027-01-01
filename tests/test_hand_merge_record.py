"""A merge the operator made by hand gets its ``pr.merged`` event and merged comment (GIT-R23, issue #5740).

The loop's merge door, its event sink and its saved merge state run each look
against a fake GitHub, as ``loop_merge_pass`` wires them. The operator merges
a pull request on GitHub between two looks. The follow trace, the log store
``dev-org log`` reads and the issue's comments are read after more looks.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import TYPE_CHECKING, cast

from dev_org.core.merge.steps.merge import MergeStateStore
from dev_org.core.observe.views.views import log_view
from dev_org.service import settings
from dev_org.service.journal.sinks import records
from dev_org.service.loop.loop_wiring import merge_pass
from dev_org.service.loop.loop_wiring.timed_gateway import TimedGateway

if TYPE_CHECKING:
    from pathlib import Path

    import pytest

    from dev_org.adapters.gateway.github import GitHubAdapter

_PR = "61"
_ISSUE = "610"
_COMMIT = "5740" + "a" * 36
_READ_AT = datetime(2026, 12, 30, 9, 0, tzinfo=UTC)


class FakeGitHub:
    """One open draft pull request that closes an issue, its merge facts and the issue's comments."""

    def __init__(self) -> None:
        self.open: dict[str, dict[str, object]] = {_PR: _pull(_PR)}
        self.merged: dict[str, str] = {}
        self.comments: dict[str, list[str]] = {}

    def list_open_prs(self) -> list[dict[str, object]]:
        return list(self.open.values())

    def pr_merged(self, *, pr: str) -> bool:
        return pr in self.merged

    def merged_pull_request(self, *, pr: str) -> dict[str, object] | None:
        return {"merged": True, "merge_commit": self.merged[pr]} if pr in self.merged else None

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

    def merge_by_hand(self) -> None:
        """The operator presses merge on GitHub."""
        del self.open[_PR]
        self.merged[_PR] = _COMMIT


def _pull(number: str) -> dict[str, object]:
    """A draft, which dev-org never arms, so only a hand can merge it."""
    return {
        "number": number,
        "branch": f"devorg-t-GH-{number}0-fix",
        "author": "dev-org-app[bot]",
        "draft": True,
        "body": f"Closes #{number}0",
        "updated_at": "2026-12-29T09:00:00Z",
    }


def _look(github: FakeGitHub, state: Path) -> None:
    """One look of the loop's merge pass: its door, its saved state and its event sink."""
    door = merge_pass.loop_merge_front(TimedGateway)
    adapter = cast("GitHubAdapter", github)  # the fake stands in for the GitHub adapter the door opens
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
    github.merge_by_hand()
    for _ in range(3):
        _look(github, state)
    return github


def _traced_merges(tmp_path: Path) -> list[dict[str, object]]:
    lines = (tmp_path / "follow.jsonl").read_text(encoding="utf-8").splitlines()
    rows = [json.loads(line) for line in lines]
    return [row["payload"] for row in rows if row["event_type"] == "pr.merged"]


def test_a_hand_merge_writes_one_event_naming_the_operator(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Criterion 1: the trace and the log store each hold one ``pr.merged``, by the operator."""
    _looks_around_a_hand_merge(tmp_path, monkeypatch)

    [traced] = _traced_merges(tmp_path)
    assert traced["by"] == "operator"
    assert traced["rule"] == "by_hand"
    assert traced["merge_commit"] == _COMMIT
    logged = [record for record in records.log_store().read_all() if record.event_type == "pr.merged"]
    [record] = logged
    assert record.payload["by"] == "operator"
    assert record.payload["rule"] == "by_hand"
    assert record.issue == int(_ISSUE)


def test_a_hand_merge_gets_one_merged_comment_and_nothing_twice(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Criterion 2: the issue holds one merged comment, and later looks write no event or comment again."""
    github = _looks_around_a_hand_merge(tmp_path, monkeypatch)

    [comment] = github.comments[_ISSUE]
    assert comment.startswith("Merged by the operator")
    assert "Rule: none. The operator merged by hand." in comment
    assert len(_traced_merges(tmp_path)) == 1


def test_the_log_keeps_and_shows_who_merged_the_rule_and_who_approved(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Issue #5960: the stored ``pr.merged`` holds all three facts; the log page prints the approver."""
    _looks_around_a_hand_merge(tmp_path, monkeypatch)

    [record] = [record for record in records.log_store().read_all() if record.event_type == "pr.merged"]
    assert {key: record.payload[key] for key in ("by", "rule", "approved_by")} == {
        "by": "operator",
        "rule": "by_hand",
        "approved_by": "the operator, by merging it",
    }
    page = log_view.render([record], log_view.LogView(project=record.project, read_at=_READ_AT))
    assert any(line.strip() == "approved by: the operator, by merging it" for line in page)


def test_a_restarted_loop_writes_a_hand_merge_only_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Issue #5960: the loop stops between the merge and its next look; the restart writes it once."""
    github = _looks_around_a_hand_merge(tmp_path, monkeypatch)
    state = tmp_path / "merge-state.json"
    saved = json.loads(state.read_text(encoding="utf-8"))
    saved["seen_open"] = {_PR: _ISSUE}  # a restart that came back with the state from before the merge
    state.write_text(json.dumps(saved), encoding="utf-8")

    _look(github, state)

    assert len(_traced_merges(tmp_path)) == 1
    assert len(github.comments[_ISSUE]) == 1


def test_an_older_merge_event_without_a_merger_still_reads_as_dev_org() -> None:
    """Criterion 1: an event that names no merger keeps the log's old reading, dev-org's own rule."""
    record = records.log_record_for(
        {"event_type": "pr.merged", "task_id": "t-GH-7", "payload": {"pr": "7", "merge_commit": _COMMIT}}
    )

    assert record is not None
    assert record.payload["by"] == "dev-org"
    assert record.payload["rule"] == "green_complete_unprotected"
