"""A person's own green pull request is not called forgotten (issue #3122).

On 22 December PR #3114, on the branch ``docs/tui-numbers-line-up``, was green
for ten minutes. The merge gate rightly left it alone, because dev-org never
merges a pull request it did not open, yet the stall watch named it
``green-not-armed``. The recorded trace gives the stall's times, subject and
reason; the loop's own merge pass runs at those times over a stand-in GitHub.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest

from dev_org.adapters.gateway.service import GatewayService
from dev_org.core.merge.gate import merge_pass as core_merge_pass
from dev_org.core.observe.watch.stall import watch as stall_watch
from dev_org.service import settings
from dev_org.service.loop.loop_wiring import merge_pass

if TYPE_CHECKING:
    from collections.abc import Callable

TRACE = Path(__file__).parent / "fixtures" / "stalls" / "green_on_a_persons_branch.jsonl"
STALL: dict[str, Any] = json.loads(TRACE.read_text(encoding="utf-8"))
RULE, SUBJECT = STALL["payload"]["rule"], STALL["payload"]["subject"]
NUMBER = SUBJECT.removeprefix("PR #")
STALLED_AT = datetime.fromisoformat(STALL["occurred_at"])
GREEN_AT = STALLED_AT - timedelta(seconds=STALL["payload"]["age_seconds"])
NOT_OURS = f"#{NUMBER} (not opened by dev-org)"
#: The same skip as the recorded trace words it, before issue #5776 named the reason.
RECORDED_NOT_OURS = f"#{NUMBER} (a PR on a branch dev-org did not open is never merged)"


class _Clock:
    """The watch's clock, moved by the replay; it reads recorded times as the real one does."""

    instant = GREEN_AT
    fromisoformat = datetime.fromisoformat

    @classmethod
    def now(cls, tz: object = None) -> datetime:
        del tz
        return cls.instant


class _GitHub:
    """One green pull request on the given branch, whose auto-merge GitHub never turns on."""

    def __init__(self, branch: str) -> None:
        self.branch = branch

    def list_open_prs(self) -> list[dict[str, object]]:
        return [{"number": NUMBER, "branch": self.branch, "head_sha": "new", "title": "docs: x"}]

    def branch_protection(self) -> dict[str, object]:
        return {"required_checks": False, "strict": False}

    def pr_reviews(self, *, pr: str) -> list[dict[str, object]]:
        del pr
        return []

    def pr_files(self, *, pr: str) -> list[str]:
        del pr
        return ["docs/design/numbers.md"]

    def pr_merge_status(self, *, pr: str) -> dict[str, object]:
        del pr
        return {"state": "clean", "failed_checks": [], "unfinished_checks": []}

    def check_conclusions(self, *, sha: str) -> dict[str, str]:
        del sha
        return {"tests": "success"}

    def main_head_sha(self) -> str:
        return "main"


#: The stalls the watch recorded, by rule and subject, and the last pass's reason.
Replay = tuple[list[tuple[object, object]], str]


@pytest.fixture
def replay(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Callable[[str], Replay]:
    """Run the loop's merge pass when the checks passed and when the stall was named."""
    key = tmp_path / "app.pem"
    key.write_text("not a key", encoding="utf-8")
    monkeypatch.setattr(settings, "PEM_FILE", key)
    monkeypatch.setattr(settings, "read_key", lambda _name: "1")
    monkeypatch.setattr(stall_watch, "datetime", _Clock)
    monkeypatch.setattr("dev_org.core.observe.watch.stall_memory.STATE_PATH", tmp_path / "stalls.json")
    monkeypatch.setattr(core_merge_pass, "LIKENESS_STATE_PATH", tmp_path / "likeness.json")
    stalled: list[tuple[object, object]] = []

    def note(event: str, payload: dict[str, object]) -> None:
        if event == "flow.stalled":
            stalled.append((payload["rule"], payload["subject"]))

    monkeypatch.setattr(merge_pass, "merge_event_sink", lambda: note)

    def run(branch: str) -> Replay:
        monkeypatch.setattr(merge_pass, "GitHubAdapter", lambda **_keys: _GitHub(branch))
        one_pass = merge_pass.loop_merge_pass(
            "owner/repo", gateway_type=GatewayService, delivery_running=lambda _issue: False
        )
        reason = ""
        for instant in (GREEN_AT, STALLED_AT):
            monkeypatch.setattr(_Clock, "instant", instant)
            reason = one_pass()
        return stalled, reason

    return run


def test_the_replayed_trace_no_longer_breaks_the_rule(replay: Callable[[str], Replay]) -> None:
    """The gate still refuses the person's pull request, and the watch no longer names it."""
    stalled, reason = replay("docs/tui-numbers-line-up")
    assert RECORDED_NOT_OURS in STALL["payload"]["reason"]
    assert NOT_OURS in reason
    assert (RULE, SUBJECT) not in stalled


@pytest.mark.parametrize("branch", ["devorg/3114-numbers", "devorg-t-GH-3114-fix"])
def test_our_own_unarmed_pull_request_is_still_a_stall(replay: Callable[[str], Replay], branch: str) -> None:
    """The same wait on a branch dev-org opened is still named, so the rule keeps its bite."""
    stalled, _ = replay(branch)
    assert (RULE, SUBJECT) in stalled
