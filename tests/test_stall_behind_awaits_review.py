"""A green pull request waiting for its own review is not called blocked (issue #3397).

On 23 December PR #3374 was green, but its risk class needed a review and none
existed. The stall watch blamed the red PR #3390 ahead of it and named the rule
``green-behind-blocker``, though fixing PR #3390 would not have moved it. The
recorded trace gives the stall's times, subjects and reason; the loop's own
merge pass runs at those times over a stand-in GitHub.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest

from dev_org.adapters.gateway.service import GatewayService
from dev_org.core.merge.gate import ci_hold
from dev_org.core.merge.gate import merge_pass as core_merge_pass
from dev_org.core.observe.watch.stall import relief as stall_relief
from dev_org.core.observe.watch.stall import watch as stall_watch
from dev_org.service import settings
from dev_org.service.loop.loop_wiring import merge_pass

if TYPE_CHECKING:
    from collections.abc import Callable

TRACE = Path(__file__).parent / "fixtures" / "stalls" / "green_waits_for_review_behind_red.jsonl"


def _stall() -> dict[str, Any]:
    """The trace's one ``flow.stalled`` record for the rule this lesson is about."""
    records = [json.loads(line) for line in TRACE.read_text(encoding="utf-8").splitlines()]
    (stall,) = [r for r in records if r["payload"].get("rule") == stall_relief.RULE]
    return dict(stall)


STALL = _stall()
RULE, SUBJECT = STALL["payload"]["rule"], STALL["payload"]["subject"]
NUMBER, BLOCKER = (STALL["payload"][key].removeprefix("PR #") for key in ("subject", "blocked_by"))
STALLED_AT = datetime.fromisoformat(STALL["occurred_at"])
GREEN_AT = STALLED_AT - timedelta(seconds=STALL["payload"]["age_seconds"])
HEAD = "836415c65b4b"
WAITS = f"#{NUMBER} (risk class high requires 1 review(s), and no review exists)"
WORKFLOW = ".github/workflows/checks.yml"


class _Clock:
    """The watch's clock, moved by the replay; it reads recorded times as the real one does."""

    instant = GREEN_AT
    fromisoformat = datetime.fromisoformat

    @classmethod
    def now(cls, tz: object = None) -> datetime:
        del tz
        return cls.instant


class _GitHub:
    """A red pull request ahead of a green one that changes ``path``; no review on either."""

    def __init__(self, path: str) -> None:
        self.path = path
        self.head = HEAD

    def list_open_prs(self) -> list[dict[str, object]]:
        return [
            {"number": BLOCKER, "branch": "devorg/3390-x", "head_sha": "red", "title": "fix: x"},
            {"number": NUMBER, "branch": "devorg/3374-y", "head_sha": self.head, "title": "fix: y"},
        ]

    def branch_protection(self) -> dict[str, object]:
        return {"required_checks": True, "strict": False}

    def pr_reviews(self, *, pr: str) -> list[dict[str, object]]:
        del pr
        return []

    def pr_files(self, *, pr: str) -> list[str]:
        return [self.path] if pr == NUMBER else ["docs/x.md"]

    def pr_merge_status(self, *, pr: str) -> dict[str, object]:
        failed = ["checks (3.14)"] if pr == BLOCKER else []
        return {"state": "blocked", "failed_checks": failed, "unfinished_checks": []}

    def check_conclusions(self, *, sha: str) -> dict[str, str]:
        return {"checks (3.14)": "failure" if sha == "red" else "success"}

    def arm_auto_merge(self, *, pr: str) -> None:
        """Accepted, yet GitHub's list never shows it: the wait the rule is there to name."""

    def main_head_sha(self) -> str:
        return "main"


#: Runs the merge pass at each instant; answers the stalls named and the last pass's reason.
Replay = tuple[list[tuple[object, object]], str]


@pytest.fixture
def replay(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Callable[..., Replay]:
    """Run the loop's merge pass from when the checks passed until the stall was named."""
    key = tmp_path / "app.pem"
    key.write_text("not a key", encoding="utf-8")
    monkeypatch.setattr(settings, "PEM_FILE", key)
    monkeypatch.setattr(settings, "read_key", lambda _name: "1")
    monkeypatch.setenv("DEVORG_MERGE_STATE", str(tmp_path / "merge.json"))
    monkeypatch.setattr(stall_watch, "datetime", _Clock)
    monkeypatch.setattr("dev_org.core.observe.watch.stall_memory.STATE_PATH", tmp_path / "stalls.json")
    monkeypatch.setattr(core_merge_pass, "LIKENESS_STATE_PATH", tmp_path / "likeness.json")
    ci_hold.HoldMemory().release(NUMBER, HEAD)  # the owner had let the workflow change go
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
        for instant in (GREEN_AT, GREEN_AT + timedelta(minutes=3), STALLED_AT):
            monkeypatch.setattr(_Clock, "instant", instant)
            reason = one_pass()
        return stalled, reason

    return run


def test_the_replayed_trace_no_longer_breaks_the_rule(replay: Callable[..., Replay]) -> None:
    """The gate still waits for the review, and the red pull request is no longer blamed."""
    stalled, reason = replay(_GitHub(WORKFLOW))
    assert WAITS in STALL["payload"]["reason"]
    assert WAITS in reason
    assert (RULE, SUBJECT) not in stalled


def test_a_wait_for_review_stays_visible(replay: Callable[..., Replay]) -> None:
    """A review nobody could be asked for on the board is still named, by the rule that fits."""
    stalled, _ = replay(_GitHub(WORKFLOW))
    assert (stall_watch.GREEN_NOT_ARMED, SUBJECT) in stalled


def test_a_green_pull_request_that_needs_no_review_is_still_named(replay: Callable[..., Replay]) -> None:
    """The same wait without a missing review still breaks the rule, so it keeps its bite."""
    stalled, reason = replay(_GitHub("docs/y.md"))
    assert WAITS not in reason
    assert (RULE, SUBJECT) in stalled


def _named(facts: dict[str, object]) -> bool:
    """Whether a green pull request with ``facts`` is named as blocked by the red one ahead of it."""
    red = {"number": 1, "checks": "FAILURE"}
    green = {"number": 2, "checks": "SUCCESS", **facts}
    return any(b.rule == RULE for b in stall_watch.broken_rules([red, green]))


@pytest.mark.parametrize(
    "facts", [{"review_awaited": True}, {"review_asked": True}, {"branch": "docs/by-hand"}]
)
def test_one_that_waits_for_a_person_is_not_behind_the_blocker(facts: dict[str, object]) -> None:
    """Whatever stands ahead of it, only the person can move it."""
    assert _named({})
    assert not _named(facts)
