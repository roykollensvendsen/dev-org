"""A partial draft nobody works on is released within 30 minutes (issue #1739).

Shaped on draft PR #1671 (issue #1659): partial, own, its last commit 3.5
hours old, far inside the 24-hour stale bound.
"""

from __future__ import annotations

import subprocess
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, cast

import pytest

from dev_org.adapters.agents.protocol import DeliveryPartialError
from dev_org.core.delivery.steps.delivery import DeliveryError, DeliveryRunner
from dev_org.core.merge.drafts import ready_on_ci_round, stranded_drafts
from dev_org.core.merge.steps.merge import MergeService, MergeState

if TYPE_CHECKING:
    import pathlib

NOW = datetime(2026, 12, 19, 1, 10, tzinfo=UTC)
LAST_COMMIT = (NOW - timedelta(hours=3, minutes=30)).isoformat()


class FakeGateway:
    """A gateway that lists PR #1671 and can release a partial draft."""

    def __init__(self) -> None:
        self.released: list[tuple[str, str]] = []

    def list_open_prs(self) -> list[dict[str, object]]:
        return [
            {
                "number": "1671",
                "branch": "devorg-t-GH-1659-fix",
                "head_sha": "abc1671",
                "draft": True,
                "labels": ["partial"],
                "updated_at": LAST_COMMIT,
                "mergeable": "CONFLICTING",
            }
        ]

    def release_partial_pr(self, *, pr: str, branch: str, head_sha: str, issue: str) -> str:
        assert (branch, head_sha) == ("devorg-t-GH-1659-fix", "abc1671")
        self.released.append((pr, issue))
        return f"partial/GH-{issue}/20261219T011000Z"


def _service(gateway: FakeGateway, running: set[str], now: datetime = NOW) -> MergeService:
    return MergeService(
        gateway=gateway,  # type: ignore[arg-type]
        state=MergeState(enabled=True, shadow_rounds=0),
        now=lambda: now,
        delivery_running=lambda issue: issue in running,
    )


def test_an_orphaned_partial_draft_is_released_after_30_minutes() -> None:
    # Nobody works on issue #1659: the draft is released and its work tagged.
    gateway = FakeGateway()
    decision = _service(gateway, running=set()).run_once()
    assert decision.action == "release"
    assert gateway.released == [("1671", "1659")]
    assert "partial/GH-1659/" in decision.reason

    # A delivery still runs for issue #1659: the draft is left alone.
    gateway = FakeGateway()
    decision = _service(gateway, running={"1659"}).run_once()
    assert decision.action != "release"
    assert gateway.released == []


def test_a_recent_commit_keeps_an_orphaned_draft() -> None:
    gateway = FakeGateway()
    soon = datetime.fromisoformat(LAST_COMMIT) + timedelta(minutes=29)
    assert _service(gateway, running=set(), now=soon).run_once().action != "release"
    assert gateway.released == []


# Issue #2317: on 20 December the deliveries of issues #2261 and #2240 opened
# drafts #2270 and #2275, then failed on a later GitHub call. Their endings
# named no pull request, so the drafts sat green and untracked for five hours.

BRANCH = "devorg/2261-a-draft-left"


def _workspace(where: pathlib.Path) -> pathlib.Path:
    """A git working copy with one commit on main."""
    where.mkdir()
    for args in (
        ("init", "-b", "main"),
        ("config", "user.email", "test@dev-org.local"),
        ("config", "user.name", "dev-org test"),
        ("commit", "--allow-empty", "-m", "init"),
    ):
        subprocess.run(["git", *args], cwd=where, check=True, capture_output=True)
    return where


class _CutShortEngine:
    """An engine that ran out of time, so the delivery opens a draft."""

    def deliver_issue(self, task: object, attempt: object, mandate: str, budget: str, workspace: str) -> str:
        del task, attempt, mandate, budget, workspace
        message = "partial-head-sha"
        raise DeliveryPartialError(message, reason="the delivery ran out of time")


class _FailingAfterOpenGateway:
    """Opens the draft on GitHub, then fails the labels call that follows, as on 20 December."""

    def __init__(self) -> None:
        self.opened: list[str] = []

    def read_issue(self, external_id: str) -> dict[str, object]:
        return {"external_id": external_id, "title": "A draft left", "body": "Keep the draft."}

    def open_pr(self, **fields: object) -> str:
        self.opened.append(str(fields["branch"]))
        message = "POST /repos/o/r/issues/2270/labels: 502 Bad Gateway"
        raise RuntimeError(message)

    def list_open_prs(self) -> list[dict[str, object]]:
        return [{"number": "2270", "branch": b, "draft": True, "head_sha": "abc2270"} for b in self.opened]


@pytest.fixture
def register(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> ready_on_ci_round.WaitingDrafts:
    """A ready-on-CI list in a throwaway file, standing in for the state folder's one."""
    waiting = ready_on_ci_round.WaitingDrafts(tmp_path / "waiting.json")
    monkeypatch.setattr(ready_on_ci_round, "WAITING", waiting)
    return waiting


def test_a_failure_after_the_opening_names_the_draft_in_the_ending(
    tmp_path: pathlib.Path, register: ready_on_ci_round.WaitingDrafts
) -> None:
    workspace = _workspace(tmp_path / "work")
    events: list[dict[str, object]] = []
    gateway = _FailingAfterOpenGateway()
    runner = DeliveryRunner(
        workspace=workspace,
        gateway=gateway,
        engine=_CutShortEngine(),  # type: ignore[arg-type]
        engine_budget_s=30,
        event_sink=events.append,
    )
    with pytest.raises(DeliveryError, match="ended without a completed PR"):
        runner.deliver(external_id="GH-2261")
    ended = [
        cast("dict[str, object]", e["payload"]) for e in events if e.get("event_type") == "delivery.ended"
    ]
    assert len(ended) == 1
    assert ended[0]["pr"] == "2270"
    assert ended[0]["draft"] is True
    waiting = register.get("2270")
    assert waiting is not None
    assert waiting.head == "abc2270"
    assert waiting.closing_line == "Closes #2261"


def test_a_failure_before_the_opening_names_no_pull_request(
    register: ready_on_ci_round.WaitingDrafts,
) -> None:
    gateway = _FailingAfterOpenGateway()
    gateway.opened.append(BRANCH)
    assert stranded_drafts.ending(gateway, BRANCH, "work") == {"pr": None}
    assert register.all() == ()


class _OpenDrafts:
    """A gateway listing one untracked dev-org draft and one draft of a person."""

    def __init__(self, updated_at: str) -> None:
        self.updated_at = updated_at

    def list_open_prs(self) -> list[dict[str, object]]:
        row = {"number": "2275", "branch": "devorg/2240-a-read", "draft": True, "head_sha": "abc2275"}
        person = {"number": "2276", "branch": "roy/notes", "draft": True, "head_sha": "abc2276"}
        return [{**row, "updated_at": self.updated_at}, {**person, "updated_at": self.updated_at}]


def test_an_untracked_draft_is_adopted_after_an_hour(register: ready_on_ci_round.WaitingDrafts) -> None:
    now = datetime(2026, 12, 20, 18, 0, tzinfo=UTC)
    said: list[tuple[str, dict[str, object]]] = []

    def emit(name: str, data: dict[str, object]) -> None:
        said.append((name, data))

    fresh = _OpenDrafts((now - timedelta(minutes=59)).isoformat())
    assert stranded_drafts.adopt_orphans(fresh, emit, register, now) == []

    stale = _OpenDrafts((now - timedelta(hours=1)).isoformat())
    assert stranded_drafts.adopt_orphans(stale, emit, register, now) == ["2275"]
    payload = {"pr": "2275", "branch": "devorg/2240-a-read", "action": "waiting_on_ci"}
    assert said == [(stranded_drafts.ADOPTED_EVENT, payload)]
    assert [draft.pr for draft in register.all()] == ["2275"]
    # A draft the list already names is not adopted twice.
    assert stranded_drafts.adopt_orphans(stale, emit, register, now) == []


def test_the_loop_sweep_adopts_after_the_red_sweep(register: ready_on_ci_round.WaitingDrafts) -> None:
    said: list[str] = []
    stale = _OpenDrafts("2026-12-20T05:00:00Z")
    sweep = stranded_drafts.adopting(
        lambda: said.append("red sweep"), lambda: stale, lambda name, _: said.append(name)
    )
    sweep()
    assert said == ["red sweep", stranded_drafts.ADOPTED_EVENT]
    assert register.get("2275") is not None


def test_a_draft_handed_on_for_its_conflict_is_not_adopted(register: ready_on_ci_round.WaitingDrafts) -> None:
    """The same head would only wait for a CI run that never comes (issue #2920)."""
    now = datetime(2026, 12, 20, 18, 0, tzinfo=UTC)
    register.keep_conflict("2275", "abc2275")
    stale = _OpenDrafts((now - timedelta(hours=2)).isoformat())
    assert stranded_drafts.adopt_orphans(stale, lambda *_: None, register, now) == []
