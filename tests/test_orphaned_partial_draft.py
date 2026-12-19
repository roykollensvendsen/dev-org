"""A partial draft nobody works on is released within 30 minutes (issue #1739).

Shaped on draft PR #1671 (issue #1659): partial, own, its last commit 3.5
hours old, far inside the 24-hour stale bound.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from dev_org.core.merge import MergeService, MergeState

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
