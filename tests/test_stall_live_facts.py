"""The stall watch names stuck pull requests from what GitHub really answers (issue #2677).

The stand-in adapter lists its pull requests through the real ``shape_open_pr``,
so a snapshot holds only what the live list holds. Checks and merge state come
from the gateway's own reads, as in the running loop. Each test runs the loop's
merge pass at the start and again an hour later, past every limit.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

import pytest

from dev_org.adapters.gateway.github.shapes import shape_open_pr
from dev_org.adapters.gateway.service import GatewayService
from dev_org.core.merge.gate import merge_pass as core_merge_pass
from dev_org.core.observe.watch.stall import watch as stall_watch
from dev_org.service import settings
from dev_org.service.loop.loop_wiring import merge_pass, stall_facts

if TYPE_CHECKING:
    from pathlib import Path

START = datetime(2026, 12, 22, 9, 0, tzinfo=UTC)
GREEN = {"tests": "success", "docs": "skipped"}
RED = {"tests": "failure", "docs": "success"}
RUNNING = {"tests": "in_progress", "docs": "success"}


class Clock(datetime):
    """The watch's clock, moved by the test."""

    instant = START

    @classmethod
    def now(cls, tz: object = None) -> datetime:
        del tz
        return cls.instant


@dataclass
class Pull:
    """One open pull request as GitHub holds it; a None fact cannot be read."""

    number: int
    checks: dict[str, str] | None = field(default_factory=lambda: dict(GREEN))
    states: list[str] | None = field(default_factory=lambda: ["blocked"])
    draft: bool = False
    labels: tuple[str, ...] = ()

    def row(self) -> dict[str, object]:
        """GitHub's own list row, before the adapter shapes it."""
        return {
            "number": self.number,
            "title": f"feat: change {self.number}",
            "body": "",
            "head": {"ref": f"devorg/{self.number}-change", "sha": f"sha-{self.number}"},
            "user": {"login": "dev-org[bot]"},
            "draft": self.draft,
            "labels": [{"name": name} for name in self.labels],
            "auto_merge": None,
            "updated_at": START.isoformat(),
        }


class StandInAdapter:
    """GitHub in memory: a shaped list, and one read each for merge state and checks."""

    def __init__(self, pulls: list[Pull]) -> None:
        self.pulls = {str(pull.number): pull for pull in pulls}
        self.armed: list[str] = []

    def list_open_prs(self) -> list[dict[str, object]]:
        return [shape_open_pr(pull.row()) for pull in self.pulls.values()]

    def branch_protection(self) -> dict[str, object]:
        return {"required_checks": True, "strict": False}

    def pr_reviews(self, *, pr: str) -> list[dict[str, object]]:
        del pr
        return [{"state": "APPROVED", "user": "reviewer", "body": ""}]

    def pr_files(self, *, pr: str) -> list[str]:
        del pr
        return ["src/dev_org/cli.py"]

    def pr_merge_status(self, *, pr: str) -> dict[str, object]:
        pull = self.pulls[pr]
        if pull.states is None:
            error = "GitHub answered 502"
            raise RuntimeError(error)
        state = pull.states.pop(0) if len(pull.states) > 1 else pull.states[0]
        failed = [name for name, end in (pull.checks or {}).items() if end in {"failure", "cancelled"}]
        return {"state": state, "failed_checks": failed}

    def check_conclusions(self, *, sha: str) -> dict[str, str]:
        checks = self.pulls[sha.removeprefix("sha-")].checks
        if checks is None:
            error = "GitHub answered 502"
            raise RuntimeError(error)
        return dict(checks)

    def arm_auto_merge(self, *, pr: str, **_context: object) -> None:
        self.armed.append(pr)

    def disarm_auto_merge(self, *, pr: str) -> None:
        del pr

    def rebase_pr(self, *, pr: str) -> bool:
        del pr
        return False

    def read_issue(self, external_id: str) -> dict[str, object]:
        return {"number": external_id, "state": "open"}

    def main_head_sha(self) -> str:
        return "main-sha"

    def pr_merged(self, *, pr: str) -> bool:
        del pr
        return False


class Loop:
    """The loop's own merge pass over a stand-in GitHub, with the events it recorded."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.patch = monkeypatch
        self.events: list[tuple[str, dict[str, object]]] = []
        self.reasons: list[str] = []
        self.adapter = StandInAdapter([])

    def note(self, event: str, payload: dict[str, object]) -> None:
        """Keep one event the pass wrote."""
        self.events.append((event, payload))

    def stalled(self, *pulls: Pull) -> dict[tuple[object, object], dict[str, object]]:
        """Two passes an hour apart; each ``flow.stalled`` by its rule and pull request."""
        self.adapter = StandInAdapter(list(pulls))
        self.patch.setattr(merge_pass, "GitHubAdapter", lambda **_keys: self.adapter)
        run = merge_pass.loop_merge_pass(
            "owner/repo", gateway_type=GatewayService, delivery_running=lambda _issue: False
        )
        for instant in (START, START + timedelta(hours=1)):
            self.patch.setattr(Clock, "instant", instant)
            self.reasons.append(run())
        return {(p["rule"], p["subject"]): p for event, p in self.events if event == "flow.stalled"}


@pytest.fixture
def loop(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Loop:
    """The live merge pass with its key, clock and memory files in the test's hands."""
    made = Loop(monkeypatch)
    key = tmp_path / "app.pem"
    key.write_text("not a key", encoding="utf-8")
    monkeypatch.setattr(settings, "PEM_FILE", key)
    monkeypatch.setattr(settings, "read_key", lambda _name: "1")
    monkeypatch.setattr(stall_watch, "datetime", Clock)
    monkeypatch.setattr("dev_org.core.observe.watch.stall_memory.STATE_PATH", tmp_path / "stalls.json")
    monkeypatch.setattr(core_merge_pass, "LIKENESS_STATE_PATH", tmp_path / "likeness.json")
    monkeypatch.setattr(merge_pass, "merge_event_sink", lambda: made.note)
    return made


def test_live_rows_name_a_waiting_green_and_a_red_ready_pull_request(loop: Loop) -> None:
    """A green one behind a conflict, and a ready one with a failed required check, are both named."""
    found = loop.stalled(Pull(1, states=["dirty"]), Pull(2), Pull(3, checks=RED))
    behind = found[stall_watch.GREEN_BEHIND_BLOCKER, "PR #2"]
    red = found[stall_watch.RED_READY_PR, "PR #3"]
    assert (behind["blocked_by"], red["check"]) == ("PR #1", "tests")
    assert (stall_watch.GREEN_NOT_ARMED, "PR #1") not in found


def test_an_unreadable_pull_request_is_not_judged_and_the_others_are(loop: Loop) -> None:
    """Neither a missing merge state nor missing checks is guessed, and the pass gives its answer."""
    found = loop.stalled(Pull(1, states=None), Pull(2, checks=None), Pull(3), Pull(4, checks=RED))
    assert set(found) == {
        (stall_watch.GREEN_NOT_ARMED, "PR #3"),
        (stall_watch.RED_READY_PR, "PR #4"),
        (stall_watch.RED_NOT_HANDED_BACK, "PR #4"),
    }
    assert all(reason and "skipped" not in reason for reason in loop.reasons)


def test_a_conflict_is_still_seen_when_the_checks_cannot_be_read(loop: Loop) -> None:
    """Only the missing fact is left out: the conflict that was read still names the blocker."""
    found = loop.stalled(Pull(1, checks=None, states=["dirty"]), Pull(2))
    assert found[stall_watch.GREEN_BEHIND_BLOCKER, "PR #2"]["blocked_by"] == "PR #1"


def test_a_merge_state_github_has_not_worked_out_is_asked_for_again() -> None:
    """The second answer counts; one that stays unknown is never called green."""
    adapter = StandInAdapter([Pull(1, states=["unknown", "dirty"]), Pull(2, states=["unknown"])])
    first, second = stall_facts.with_stall_facts(adapter.list_open_prs(), adapter)
    assert first["conflict"] is True
    assert not {"checks", "conflict"} & set(second)


@pytest.mark.parametrize(
    "pull",
    [
        Pull(1, draft=True),
        Pull(1, draft=True, checks=RED),
        Pull(1, checks=RUNNING),
        Pull(1, checks={"tests": "failure", "docs": "queued"}),
        Pull(1, labels=("needs:human",)),
    ],
    ids=["green-draft", "red-draft", "running", "running-with-a-failure", "needs-human"],
)
def test_a_draft_running_or_held_pull_request_is_not_named(loop: Loop, pull: Pull) -> None:
    """None of them is named by either rule, while an ordinary green one beside them is."""
    found = loop.stalled(pull, Pull(2))
    named = {subject for rule, subject in found if rule in {"green-not-armed", "red-ready-pr"}}
    assert named == {"PR #2"}


def test_the_added_facts_do_not_change_what_the_gates_decide(
    loop: Loop, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The same passes arm the same pull requests for the same reasons, with and without the facts."""

    def decided(state: str) -> tuple[list[str], list[str]]:
        path = tmp_path / state
        path.write_text('{"rounds_completed": 3}', encoding="utf-8")  # past the merge service's trial
        monkeypatch.setenv("DEVORG_MERGE_STATE", str(path))
        loop.reasons = []
        loop.stalled(Pull(1, labels=("needs:human",)), Pull(2, draft=True), Pull(3), Pull(4, checks=RED))
        return loop.adapter.armed, loop.reasons

    with_facts = decided("with.json")
    monkeypatch.setattr(stall_facts, "with_stall_facts", lambda snapshots, _adapter: snapshots)
    assert decided("without.json") == with_facts
    assert set(with_facts[0]) == {"3"}
