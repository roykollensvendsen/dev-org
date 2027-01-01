"""A green pull request waiting for its reviewer is not called forgotten (issue #3043).

On 22 December the owner asked for changes on PR #3022. A retry answered them,
and the owner was asked to look again. Eleven minutes after its checks passed
the stall watch named it ``green-not-armed``, though the merge gate was right
to wait. The recorded trace gives the stall's times, subject and reason; the
loop's own merge pass runs at those times over a stand-in GitHub.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest

from dev_org.adapters.gateway.service import GatewayService
from dev_org.core.merge.gate import merge_pass as core_merge_pass
from dev_org.core.merge.gate import stale_review
from dev_org.core.observe.watch.stall import watch as stall_watch
from dev_org.service import settings
from dev_org.service.loop.loop_wiring import merge_pass

if TYPE_CHECKING:
    from collections.abc import Callable

TRACE = Path(__file__).parent / "fixtures" / "stalls" / "green_waits_for_reviewer.jsonl"


def _stall() -> dict[str, Any]:
    """The trace's one ``flow.stalled`` record."""
    records = [json.loads(line) for line in TRACE.read_text(encoding="utf-8").splitlines()]
    (stall,) = [record for record in records if record["event_type"] == "flow.stalled"]
    return dict(stall)


STALL = _stall()
RULE, SUBJECT = STALL["payload"]["rule"], STALL["payload"]["subject"]
NUMBER = SUBJECT.removeprefix("PR #")
STALLED_AT = datetime.fromisoformat(STALL["occurred_at"])
GREEN_AT = STALLED_AT - timedelta(seconds=STALL["payload"]["age_seconds"])


class _Clock:
    """The watch's clock, moved by the replay; it reads recorded times as the real one does."""

    instant = GREEN_AT
    fromisoformat = datetime.fromisoformat

    @classmethod
    def now(cls, tz: object = None) -> datetime:
        del tz
        return cls.instant


class _GitHub:
    """The pull request as GitHub held it: green, with a review older than its head."""

    def __init__(self, *, refuses: bool) -> None:
        self.refuses = refuses
        self.asked: list[str] = []

    def list_open_prs(self) -> list[dict[str, object]]:
        return [{"number": NUMBER, "branch": "devorg/2975-risk", "head_sha": "new", "title": "feat: x"}]

    def branch_protection(self) -> dict[str, object]:
        return {"required_checks": True, "strict": False}

    def pr_reviews(self, *, pr: str) -> list[dict[str, object]]:
        del pr
        return [{"user": "owner", "state": "CHANGES_REQUESTED", "commit_id": "old"}]

    def pr_files(self, *, pr: str) -> list[str]:
        del pr
        return ["src/dev_org/cli.py"]

    def pr_merge_status(self, *, pr: str) -> dict[str, object]:
        del pr
        return {"state": "blocked", "failed_checks": [], "unfinished_checks": []}

    def check_conclusions(self, *, sha: str) -> dict[str, str]:
        del sha
        return {"tests": "success"}

    def request_reviewers(self, *, pr: str, reviewers: list[str]) -> None:
        del pr
        if self.refuses:
            raise RuntimeError
        self.asked += reviewers

    def main_head_sha(self) -> str:
        return "main"


#: The stalls the watch recorded, by rule and subject, and the last pass's reason.
Replay = tuple[list[tuple[object, object]], str]


@pytest.fixture
def replay(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Callable[[_GitHub], Replay]:
    """Run the loop's merge pass when the checks passed and when the stall was named."""
    key = tmp_path / "app.pem"
    key.write_text("not a key", encoding="utf-8")
    monkeypatch.setattr(settings, "PEM_FILE", key)
    monkeypatch.setattr(settings, "read_key", lambda _name: "1")
    monkeypatch.setattr(stall_watch, "datetime", _Clock)
    monkeypatch.setattr("dev_org.core.observe.watch.stall_memory.STATE_PATH", tmp_path / "stalls.json")
    monkeypatch.setattr(core_merge_pass, "LIKENESS_STATE_PATH", tmp_path / "likeness.json")
    monkeypatch.setattr(stale_review, "_ASKED", set())
    stalled: list[tuple[object, object]] = []

    def note(event: str, payload: dict[str, object]) -> None:
        if event == "flow.stalled":
            stalled.append((payload["rule"], payload["subject"]))

    monkeypatch.setattr(merge_pass, "merge_event_sink", lambda: note)

    def run(github: _GitHub) -> Replay:
        monkeypatch.setattr(merge_pass, "GitHubAdapter", lambda **_keys: github)
        one_pass = merge_pass.loop_merge_pass(
            "owner/repo", gateway_type=GatewayService, delivery_running=lambda _issue: False
        )
        reason = ""
        for instant in (GREEN_AT, STALLED_AT):
            monkeypatch.setattr(_Clock, "instant", instant)
            reason = one_pass()
        return stalled, reason

    return run


def test_the_replayed_trace_no_longer_breaks_the_rule(replay: Callable[[_GitHub], Replay]) -> None:
    """The reviewer was asked, so the same wait at the same times is no stall."""
    github = _GitHub(refuses=False)
    stalled, reason = replay(github)
    waits = f"passed over #{NUMBER} ({stale_review.STALE_REASON})"
    assert waits in STALL["payload"]["reason"]
    assert waits in reason
    assert github.asked == ["owner"]
    assert (RULE, SUBJECT) not in stalled


def test_a_reviewer_who_could_not_be_asked_is_still_a_stall(replay: Callable[[_GitHub], Replay]) -> None:
    """When GitHub refuses the request nobody knows the pull request waits, so it is named."""
    stalled, _ = replay(_GitHub(refuses=True))
    assert stalled == [(RULE, SUBJECT)]
