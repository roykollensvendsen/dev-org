"""A green draft left unchanged moves on within 30 minutes (issue #1640)."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, cast

from dev_org.adapters.gateway.github_ci_handback import still_red_drafted_on
from dev_org.core.merge.ci.red_pr_sweep import RedPrSweep
from dev_org.core.merge.drafts import green_draft
from dev_org.core.merge.drafts.ready_on_ci_round import WaitingDrafts
from dev_org.core.merge.gate import merge_pass
from dev_org.core.merge.steps.merge import MergeService, MergeState
from dev_org.core.merge.steps.merge.model import MergeStateStore, _updated_at_from
from dev_org.core.observe.watch.stall import watch as stall_watch
from dev_org.service.loop.loop_wiring import merge_pass as loop_merge_pass

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path

    import pytest

    from dev_org.adapters.gateway.github_ci_handback import CiReader

NOW = datetime(2026, 12, 18, 18, 0, tzinfo=UTC)


def _ago(hours: float) -> str:
    return (NOW - timedelta(hours=hours)).isoformat()


def test_staleness_is_measured_from_the_last_commit() -> None:
    snapshot = {"number": "1599", "draft": True, "committed_at": _ago(3), "updated_at": _ago(0.01)}
    committed = _updated_at_from(snapshot)
    assert committed == _ago(3)
    assert green_draft.is_stale(committed, NOW, timedelta(hours=1))
    assert not green_draft.is_stale(_ago(0.01), NOW, timedelta(hours=1))
    assert not green_draft.is_stale("", NOW, timedelta(hours=1))


class _Gateway:
    def __init__(self) -> None:
        self.calls: list[str] = []

    def edit_pr_body(self, *, pr: str, body: str) -> None:
        self.calls.append(f"body {pr} {body}")

    def remove_pr_labels(self, pr: str, labels: tuple[str, ...]) -> None:
        self.calls.append(f"labels {pr} {labels}")

    def mark_pr_ready(self, pr: str) -> None:
        self.calls.append(f"ready {pr}")


def test_a_green_stale_draft_is_marked_ready_or_handed_back() -> None:
    gateway = _Gateway()
    handed: list[tuple[str, tuple[str, ...]]] = []

    def hand_back(pr: str, unmet: Sequence[str]) -> None:
        handed.append((pr, tuple(unmet)))

    met = green_draft.move_on(gateway, pr="1599", body="b", verdict=lambda _pr: [], hand_back=hand_back)
    assert met.action == "ready"
    assert "ready 1599" in gateway.calls
    assert handed == []

    unmet = green_draft.move_on(
        _Gateway(), pr="1600", body="b", verdict=lambda _pr: ["2. the test covers both"], hand_back=hand_back
    )
    assert unmet.action == "handed_back"
    assert handed == [("1600", ("2. the test covers both",))]
    assert "2. the test covers both" in unmet.reason


def test_the_stall_watch_names_a_green_draft_unchanged_for_30_minutes(tmp_path: Path) -> None:
    records: list[tuple[str, dict[str, object]]] = []
    snapshots = [
        {"number": "1599", "draft": True, "checks": "success", "committed_at": _ago(0.6)},
        {"number": "1601", "draft": True, "checks": "success", "committed_at": _ago(0.2)},
        {"number": "1602", "draft": True, "checks": "failure", "committed_at": _ago(3)},
    ]
    broken = stall_watch.broken_rules(snapshots, now=NOW)
    stall_watch.tend(broken, NOW, "pass", lambda e, p: records.append((e, p)), tmp_path / "s.json")
    stalled = [p["subject"] for e, p in records if e == "flow.stalled"]
    assert stalled == ["PR #1599"]
    assert records[0][1]["rule"] == green_draft.GREEN_DRAFT_UNCHANGED


#: The trace record of issue #2770, its reason cut to the parts about PR #2759 and the PR in flight.
STALLED_2759 = """{"event_type": "flow.stalled", "task_id": "", "source": "dev-org-merge",
"occurred_at": "2026-12-22T06:50:36.285450+00:00", "payload": {"rule": "green-draft-unchanged",
"subject": "PR #2759", "age_seconds": 0, "reason": "PR #2761 is merging; one PR at a time;
 passed over #2759 (a partial draft with no running delivery and no commit for 30 minutes is released;
 its work is tagged and the issue freed for a re-pick)"}}""".replace("\n", "")


class _ReleasingGateway:
    """GitHub as the pass meets it: PR #2761 waits for its checks and a partial draft can be released."""

    def __init__(self) -> None:
        self.released: list[str] = []

    def pr_merge_status(self, *, pr: str) -> dict[str, object]:
        del pr
        return {"state": "blocked"}

    def release_partial_pr(self, *, pr: str, branch: str, head_sha: str, issue: str) -> str:
        del branch, head_sha
        self.released.append(pr)
        return f"partial/{issue}/20261222T065036Z"


def test_the_stalled_draft_of_issue_2770_is_released_while_another_pr_merges(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Replay the pass of 22 Dec: the draft is released at once and never named as a stall."""
    stalled = json.loads(STALLED_2759)
    now = datetime.fromisoformat(stalled["occurred_at"])
    draft = stalled["payload"]["subject"].removeprefix("PR #")
    snapshots: list[dict[str, object]] = [
        {"number": "2761", "branch": "devorg/2714-other", "checks": "pending", "auto_merge_armed": True},
        {
            "number": draft,
            "branch": "devorg/2713-view-tests-faster",
            "draft": True,
            "labels": ["partial"],
            "checks": "success",
            "committed_at": "2026-12-22T05:59:56Z",
        },
    ]
    # Before the pass acts, the replayed facts do break the rule.
    assert stalled["payload"]["subject"] in green_draft.unchanged_green_drafts(snapshots, now)

    monkeypatch.setattr("dev_org.core.observe.watch.stall_memory.STATE_PATH", tmp_path / "stall-watch.json")
    monkeypatch.setattr(merge_pass, "LIKENESS_STATE_PATH", tmp_path / "likeness.json")
    records: list[tuple[str, dict[str, object]]] = []
    gateway = _ReleasingGateway()
    service = MergeService(
        gateway=gateway,  # type: ignore[arg-type]
        state=MergeState(enabled=True, shadow_rounds=0, armed_pr="2761"),
        now=lambda: now,
        delivery_running=lambda _issue: False,
    )
    live = stall_watch.LiveFacts(lanes=[], now=now)
    stall_watch.watched_pass(
        snapshots, gateway, service.run_once, lambda event, facts: records.append((event, facts)), live
    )
    assert gateway.released == [draft]
    assert service.state.armed_pr == "2761"  # the PR in flight keeps its place
    assert [facts for event, facts in records if event == "flow.stalled"] == []


#: The trace record of issue #3258, its reason cut to the parts about PR #3252 and the PR in flight.
STALLED_3252 = """{"event_type": "flow.stalled", "task_id": "", "source": "dev-org-merge",
"occurred_at": "2026-12-23T06:25:54.207389+00:00", "payload": {"rule": "green-draft-unchanged",
"subject": "PR #3252", "age_seconds": 0, "reason": "PR #3256 is merging; one PR at a time;
 no mergeable PR; passed over #3252 (the draft advanced inside the stale bound
 and is left for its delivery)"}}""".replace("\n", "")


def test_the_draft_of_issue_3258_left_for_its_running_delivery_is_not_a_stall(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Replay the pass of 23 Dec: a partial draft whose delivery runs is left, and never named."""
    stalled = json.loads(STALLED_3252)
    now = datetime.fromisoformat(stalled["occurred_at"])
    draft = stalled["payload"]["subject"].removeprefix("PR #")
    snapshots: list[dict[str, object]] = [
        {"number": "3256", "branch": "devorg/3240-other", "checks": "pending", "auto_merge_armed": True},
        {
            "number": draft,
            "branch": "devorg/3249-some-slice",
            "draft": True,
            "labels": ["partial"],
            "checks": "success",
            "committed_at": "2026-12-23T05:40:00Z",
        },
    ]
    lanes = [{"issue": "3249", "state": "running"}]
    # Without the lanes the replayed facts break the rule, as the watch saw them.
    assert stalled["payload"]["subject"] in green_draft.unchanged_green_drafts(snapshots, now)

    monkeypatch.setattr("dev_org.core.observe.watch.stall_memory.STATE_PATH", tmp_path / "stall-watch.json")
    monkeypatch.setattr(merge_pass, "LIKENESS_STATE_PATH", tmp_path / "likeness.json")
    records: list[tuple[str, dict[str, object]]] = []
    gateway = _ReleasingGateway()
    service = MergeService(
        gateway=gateway,  # type: ignore[arg-type]
        state=MergeState(enabled=True, shadow_rounds=0, armed_pr="3256"),
        now=lambda: now,
        delivery_running=lambda issue: issue == "3249",
    )
    live = stall_watch.LiveFacts(lanes=lanes, now=now)
    stall_watch.watched_pass(
        snapshots, gateway, service.run_once, lambda event, facts: records.append((event, facts)), live
    )
    assert gateway.released == []  # the pass leaves the draft for its delivery
    assert [facts for event, facts in records if event == "flow.stalled"] == []


#: The trace record of issue #3287: PR #3250 was released one pass before.
STALLED_3250 = """{"event_type": "flow.stalled", "task_id": "", "source": "dev-org-merge",
"occurred_at": "2026-12-23T07:47:39.806889+00:00", "payload": {"rule": "green-draft-unchanged",
"subject": "PR #3250", "age_seconds": 0,
"reason": "PR #3285 is merging; one PR at a time"}}""".replace("\n", " ")


def test_the_draft_of_issue_3287_released_a_pass_earlier_is_not_a_stall(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Replay the pass of 23 Dec: a draft released one pass before, still listed, is never named."""
    stalled = json.loads(STALLED_3250)
    now = datetime.fromisoformat(stalled["occurred_at"])
    draft = stalled["payload"]["subject"].removeprefix("PR #")
    snapshots: list[dict[str, object]] = [
        {"number": "3285", "branch": "devorg/3280-other", "checks": "pending", "auto_merge_armed": True},
        {
            "number": draft,
            "branch": "devorg/3214-some-slice",
            "draft": True,
            "labels": ["partial"],
            "checks": "success",
            "committed_at": "2026-12-23T06:40:00Z",
        },
    ]
    assert stalled["payload"]["subject"] in green_draft.unchanged_green_drafts(snapshots, now)

    monkeypatch.setattr("dev_org.core.observe.watch.stall_memory.STATE_PATH", tmp_path / "stall-watch.json")
    monkeypatch.setattr(merge_pass, "LIKENESS_STATE_PATH", tmp_path / "likeness.json")
    records: list[tuple[str, dict[str, object]]] = []
    gateway = _ReleasingGateway()
    state = MergeState(enabled=True, shadow_rounds=0, armed_pr="3285")
    state.released_drafts[draft] = "partial/3214/20261223T074637Z"
    service = MergeService(
        gateway=gateway,  # type: ignore[arg-type]
        state=state,
        now=lambda: now,
        delivery_running=lambda _issue: False,
    )
    live = stall_watch.LiveFacts(lanes=[], now=now, released=frozenset(state.released_drafts))
    stall_watch.watched_pass(
        snapshots, gateway, service.run_once, lambda event, facts: records.append((event, facts)), live
    )
    assert gateway.released == []  # released once already, never again
    assert [facts for event, facts in records if event == "flow.stalled"] == []


#: The trace record of issue #3314, its reason cut to the part about PR #3306.
STALLED_3306 = """{"event_type": "flow.stalled", "task_id": "", "source": "dev-org-merge",
"occurred_at": "2026-12-23T09:32:55.635001+00:00", "payload": {"rule": "green-draft-unchanged",
"subject": "PR #3306", "age_seconds": 0, "reason": "no mergeable PR; passed over #3306
 (the draft advanced inside the stale bound and is left for its delivery)"}}""".replace("\n", "")


def test_the_draft_of_issue_3314_held_by_a_claim_but_not_in_the_attempt_log_is_not_a_stall(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Replay the pass of 23 Dec: the claim folder says the delivery runs, the attempt log is silent."""
    stalled = json.loads(STALLED_3306)
    now = datetime.fromisoformat(stalled["occurred_at"])
    draft = stalled["payload"]["subject"].removeprefix("PR #")
    snapshots: list[dict[str, object]] = [
        {
            "number": draft,
            "branch": "devorg/3280-the-follow-module-takes-only",
            "draft": True,
            "labels": ["partial"],
            "checks": "success",
            "committed_at": "2026-12-23T09:01:03Z",
        },
    ]
    # With no lane for issue #3280 the replayed facts break the rule, as the watch saw them.
    assert stalled["payload"]["subject"] in green_draft.unchanged_green_drafts(snapshots, now)

    monkeypatch.setattr("dev_org.core.observe.watch.stall_memory.STATE_PATH", tmp_path / "stall-watch.json")
    monkeypatch.setattr(merge_pass, "LIKENESS_STATE_PATH", tmp_path / "likeness.json")
    records: list[tuple[str, dict[str, object]]] = []
    gateway = _ReleasingGateway()

    def claimed(issue: str) -> bool:
        return issue == "3280"

    service = MergeService(
        gateway=gateway,  # type: ignore[arg-type]
        state=MergeState(enabled=True, shadow_rounds=0),
        now=lambda: now,
        delivery_running=claimed,
    )
    live = stall_watch.LiveFacts(lanes=[], now=now, delivery_running=claimed)
    reason = stall_watch.watched_pass(
        snapshots, gateway, service.run_once, lambda event, facts: records.append((event, facts)), live
    )
    assert "left for its delivery" in reason  # the pass leaves it, as in the trace
    assert gateway.released == []
    assert [facts for event, facts in records if event == "flow.stalled"] == []


#: The trace record of issue #3436, its reason cut to the release and the two drafts.
STALLED_3407 = """{"event_type": "flow.stalled", "task_id": "", "source": "dev-org-merge",
"occurred_at": "2026-12-23T14:06:00.723307+00:00", "payload": {"rule": "green-draft-unchanged",
"subject": "PR #3407", "age_seconds": 0, "reason": "released stale partial PR #3425 for issue #3269:
 work tagged as partial/3269/20261223T140540Z and the draft closed; the issue is eligible again;
 PR #3425 waits for the likeness check (src/dev_org/entries/tui/quality/coverage.py);
 PR #3407 waits for the likeness check (src/dev_org/entries/tui/quality/coverage.py)"}}""".replace("\n", "")


def _partial(number: str, branch: str, committed_at: str) -> dict[str, object]:
    return {
        "number": number,
        "branch": branch,
        "draft": True,
        "labels": ["partial"],
        "checks": "success",
        "committed_at": committed_at,
    }


def test_the_draft_of_issue_3436_waiting_for_the_next_release_is_not_a_stall(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Replay the pass of 23 Dec: the pass spends its one release on PR #3425; PR #3407 is next."""
    stalled = json.loads(STALLED_3407)
    now = datetime.fromisoformat(stalled["occurred_at"])
    draft = stalled["payload"]["subject"].removeprefix("PR #")
    snapshots: list[dict[str, object]] = [
        _partial("3425", "devorg/3269-some-slice", "2026-12-23T13:20:00Z"),
        _partial(draft, "devorg/3305-the-quality-tab-shows-a-rust", "2026-12-23T13:30:00Z"),
    ]
    # Before the pass acts, the replayed facts break the rule for both drafts.
    assert stalled["payload"]["subject"] in green_draft.unchanged_green_drafts(snapshots, now)

    monkeypatch.setattr("dev_org.core.observe.watch.stall_memory.STATE_PATH", tmp_path / "stall-watch.json")
    monkeypatch.setattr(merge_pass, "LIKENESS_STATE_PATH", tmp_path / "likeness.json")
    records: list[tuple[str, dict[str, object]]] = []
    gateway = _ReleasingGateway()
    clock = [now]
    service = MergeService(
        gateway=gateway,  # type: ignore[arg-type]
        state=MergeState(enabled=True, shadow_rounds=0),
        now=lambda: clock[0],
        delivery_running=lambda _issue: False,
    )
    live = stall_watch.LiveFacts(lanes=[], now=now, delivery_running=lambda _issue: False)
    stall_watch.watched_pass(
        snapshots, gateway, service.run_once, lambda event, facts: records.append((event, facts)), live
    )
    assert gateway.released == ["3425"]  # one release per pass, as in the trace
    assert [facts for event, facts in records if event == "flow.stalled"] == []

    # The next pass releases PR #3407, so the backstop does move it on.
    clock[0] = now + timedelta(minutes=5)
    stall_watch.watched_pass(
        snapshots, gateway, service.run_once, lambda event, facts: records.append((event, facts)), live
    )
    assert gateway.released == ["3425", draft]


def test_a_partial_draft_is_still_named_when_no_release_happened() -> None:
    """Only a pass that spent its release leaves the next partial draft to the backstop."""
    snapshots = [_partial("3407", "devorg/3305-slice", "2026-12-23T13:30:00Z")]
    decision = type("Decision", (), {"action": "skip", "pr": ""})()
    assert green_draft.without_queued_releases(snapshots, decision, asked=True) == snapshots
    released = type("Decision", (), {"action": "release", "pr": "3425"})()
    assert green_draft.without_queued_releases(snapshots, released, asked=False) == snapshots
    assert green_draft.without_queued_releases(snapshots, released, asked=True) == []


#: The trace records of issue #3707: one pass released PR #3697, the next named it 41 seconds later.
RELEASED_3697 = """{"event_type": "loop.merge", "task_id": "", "title": "", "source": "dev-org-loop",
"occurred_at": "2026-12-24T10:18:52.086900+00:00", "payload": {"pass": "released stale partial PR #3697
 for issue #3679: work tagged as partial/3679/20261224T101834Z and the draft closed;
 the issue is eligible again"}}""".replace("\n", "")
STALLED_3697 = """{"event_type": "flow.stalled", "task_id": "", "source": "dev-org-merge",
"occurred_at": "2026-12-24T10:19:33.401377+00:00", "payload": {"rule": "green-draft-unchanged",
"subject": "PR #3697", "age_seconds": 0,
"reason": "PR #3704 is merging; one PR at a time"}}""".replace("\n", " ")


def test_the_draft_of_issue_3707_released_while_the_next_pass_read_github_is_not_a_stall(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Replay 24 Dec: the watching pass loaded its state, another pass released the draft, then it ran."""
    released, stalled = json.loads(RELEASED_3697), json.loads(STALLED_3697)
    now = datetime.fromisoformat(stalled["occurred_at"])
    draft = stalled["payload"]["subject"].removeprefix("PR #")
    snapshots: list[dict[str, object]] = [
        {"number": "3704", "branch": "devorg/3700-other", "checks": "pending", "auto_merge_armed": True},
        _partial(draft, "devorg/3679-some-slice", "2026-12-24T09:40:00Z"),
    ]
    assert stalled["payload"]["subject"] in green_draft.unchanged_green_drafts(snapshots, now)

    monkeypatch.setattr("dev_org.core.observe.watch.stall_memory.STATE_PATH", tmp_path / "stall-watch.json")
    monkeypatch.setattr(merge_pass, "LIKENESS_STATE_PATH", tmp_path / "likeness.json")
    store = MergeStateStore(tmp_path / "merge-state.json")
    store.save(MergeState(enabled=True, shadow_rounds=0, armed_pr="3704"))
    gateway = _ReleasingGateway()
    watching = MergeService(
        gateway=gateway,  # type: ignore[arg-type]
        store=store,
        now=lambda: now,
        delivery_running=lambda _issue: False,
    )
    # While the watching pass read GitHub, the other pass released the draft and saved its state.
    tag = released["payload"]["pass"].split("tagged as ")[1].split(" ")[0]
    other = store.load()
    other.released_drafts[draft] = tag
    store.save(other)

    records: list[tuple[str, dict[str, object]]] = []
    live = stall_watch.LiveFacts(
        lanes=[], now=now, released_since=lambda: loop_merge_pass.released_drafts(watching)
    )
    reason = stall_watch.watched_pass(
        snapshots, gateway, watching.run_once, lambda event, facts: records.append((event, facts)), live
    )
    assert "PR #3704 is armed and waits for its checks" in reason  # the pass waited on the armed PR
    assert gateway.released == []  # released once already, never again
    assert [facts for event, facts in records if event == "flow.stalled"] == []


#: The trace record of issue #3960, its reason cut to the part about PR #3931.
STALLED_3931 = """{"event_type": "flow.stalled", "task_id": "", "source": "dev-org-merge",
"occurred_at": "2026-12-24T23:18:56.353869+00:00", "payload": {"rule": "green-draft-unchanged",
"subject": "PR #3931", "age_seconds": 0, "reason": "passed over #3931 (a ready draft waits
 for its own un-draft/merge flow and is never released)"}}""".replace("\n", "")


def test_the_draft_of_issue_3960_its_delivery_still_continues_is_not_a_stall(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Replay 24 Dec: a draft without ``partial`` whose delivery continued it is left, never named."""
    stalled = json.loads(STALLED_3931)
    now = datetime.fromisoformat(stalled["occurred_at"])
    draft = stalled["payload"]["subject"].removeprefix("PR #")
    # GitHub's list was read before the delivery pushed at 23.16, so it showed the 22.47 change.
    snapshot = {
        "number": draft,
        "branch": "devorg/3920-the-service-takes-its-github",
        "draft": True,
        "checks": "success",
        "updated_at": "2026-12-24T22:47:35Z",
    }
    assert stalled["payload"]["subject"] in green_draft.unchanged_green_drafts([snapshot], now)

    monkeypatch.setattr("dev_org.core.observe.watch.stall_memory.STATE_PATH", tmp_path / "stall-watch.json")
    monkeypatch.setattr(merge_pass, "LIKENESS_STATE_PATH", tmp_path / "likeness.json")
    records: list[tuple[str, dict[str, object]]] = []
    gateway = _ReleasingGateway()

    def continuing(issue: str) -> bool:
        return issue == "3920"

    service = MergeService(
        gateway=gateway,  # type: ignore[arg-type]
        state=MergeState(enabled=True, shadow_rounds=0),
        now=lambda: now,
        delivery_running=continuing,
    )
    live = stall_watch.LiveFacts(lanes=[], now=now, delivery_running=continuing)
    reason = stall_watch.watched_pass(
        [snapshot], gateway, service.run_once, lambda event, facts: records.append((event, facts)), live
    )
    assert "un-draft/merge flow" in reason  # the pass leaves it, as in the trace
    assert gateway.released == []
    assert [facts for event, facts in records if event == "flow.stalled"] == []


#: The trace record of issue #3992, its reason cut to the part about PR #3983.
STALLED_3983 = """{"event_type": "flow.stalled", "task_id": "", "source": "dev-org-merge",
"occurred_at": "2026-12-25T00:58:15.057267+00:00", "payload": {"rule": "green-draft-unchanged",
"subject": "PR #3983", "age_seconds": 0, "reason": "armed auto-merge for PR #3988: risk low,
 required reviews satisfied, no blocking review finding; passed over #3983 (the draft advanced
 inside the stale bound and is left for its delivery)"}}""".replace("\n", "")


class _ArmingGateway(_ReleasingGateway):
    """GitHub as the pass of 25 Dec met it: arming took long enough to move the clock on."""

    def __init__(self, clock: list[datetime], took: timedelta) -> None:
        super().__init__()
        self.clock, self.took = clock, took

    def arm(self) -> None:
        self.clock[0] += self.took


def test_the_draft_of_issue_3992_left_by_a_slow_pass_is_not_a_stall(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Replay 25 Dec: the pass left PR #3983 inside 30 minutes; the watch judged it after the pass ran."""
    stalled = json.loads(STALLED_3983)
    named_at = datetime.fromisoformat(stalled["occurred_at"])
    draft = stalled["payload"]["subject"].removeprefix("PR #")
    # GitHub's list showed the draft's last update at 00.28; the pass began 30 minutes later minus 25 s.
    snapshot = _partial(draft, "devorg/3972-a-failing-split-proposal-is", "2026-12-25T00:28:03Z")
    snapshot.pop("committed_at")
    snapshot["updated_at"] = "2026-12-25T00:28:03Z"
    began = datetime(2026, 12, 25, 0, 57, 38, tzinfo=UTC)
    assert stalled["payload"]["subject"] in green_draft.unchanged_green_drafts([snapshot], named_at)
    assert green_draft.unchanged_green_drafts([snapshot], began) == []

    clock = [began]
    gateway = _ArmingGateway(clock, named_at - began)

    class _Clock(datetime):
        @classmethod
        def now(cls, tz: object = None) -> datetime:  # type: ignore[override]
            del tz
            return clock[0]

    monkeypatch.setattr(stall_watch, "datetime", _Clock)
    monkeypatch.setattr("dev_org.core.observe.watch.stall_memory.STATE_PATH", tmp_path / "stall-watch.json")
    monkeypatch.setattr(merge_pass, "LIKENESS_STATE_PATH", tmp_path / "likeness.json")
    service = MergeService(
        gateway=gateway,  # type: ignore[arg-type]
        state=MergeState(enabled=True, shadow_rounds=0),
        now=lambda: clock[0],
        delivery_running=lambda _issue: False,
    )

    def slow_pass(snapshots: Sequence[object]) -> object:
        decision = service.run_once(snapshots)  # type: ignore[arg-type]
        gateway.arm()  # arming three PRs took the pass past the 30 minutes
        return decision

    records: list[tuple[str, dict[str, object]]] = []
    live = stall_watch.LiveFacts(lanes=[], delivery_running=lambda _issue: False)
    reason = stall_watch.watched_pass(
        [snapshot], gateway, slow_pass, lambda event, facts: records.append((event, facts)), live
    )
    assert "left for its delivery" in reason  # the pass leaves it, as in the trace
    assert gateway.released == []
    assert [facts for event, facts in records if event == "flow.stalled"] == []


STALLED_4232 = (
    '{"event_type": "flow.stalled", "task_id": "", "source": "dev-org-merge",'
    ' "occurred_at": "2026-12-25T14:06:37.662767+00:00", "payload": {"rule": "green-draft-unchanged",'
    ' "subject": "PR #4232", "age_seconds": 0, "reason": "PR #4257 is armed and waits for its checks;'
    " PR #4183 changes CI's workflow files and waits for the operator\"}}"
)
_OLD_HEAD_4232 = "23a80b937963d3957a23f8d72c5d0527d3bd21df"
_NEW_HEAD_4232 = "f80dbf88a4cfef749c6781bd38143b8f310fb085"


class _Github4232:
    """PR #4232 on GitHub: red on its old head, then a new head whose checks run and pass."""

    def __init__(self) -> None:
        self.head = _OLD_HEAD_4232
        self.running = False
        self.drafted: list[str] = []

    def list_open_prs(self) -> list[dict[str, object]]:
        return [{"number": "4232", "branch": "devorg/4228-lesson-attempts-run-out-of", "head_sha": self.head}]

    def checks_in_progress(self, *, pr: str) -> bool:
        del pr
        return self.running

    def failed_check_jobs(self, *, pr: str) -> list[dict[str, object]]:
        del pr
        return [{"name": "checks (3.14)", "head_sha": _OLD_HEAD_4232, "run_id": "51786978145"}]

    def mark_pr_draft(self, pr: str) -> None:
        self.drafted.append(pr)


def _swept_4232(github: _Github4232, *, pushed: bool) -> list[str]:
    """Replay the sweep: red first seen at 12.52 UTC, drafted 2167 s later at 13.28 UTC."""
    drafted_at = datetime(2026, 12, 25, 13, 28, 31, tzinfo=UTC)
    now = [drafted_at - timedelta(seconds=2167)]
    sweep = RedPrSweep(
        lambda: [("4228", "4232")],  # the verdict the sweep read before the new head landed
        lambda _event, _payload: None,
        register=WaitingDrafts(),
        clock=lambda: float(now[0].timestamp()),
        draft=still_red_drafted_on(lambda: cast("CiReader", github)),
    )
    sweep()
    if pushed:  # the delivery pushed at 13.24 UTC; one test group still ran at 13.28
        github.head, github.running = _NEW_HEAD_4232, True
    now[0] = drafted_at
    sweep()
    return github.drafted


def test_the_pr_of_issue_4228_given_a_green_head_is_never_drafted_so_never_a_stall() -> None:
    """Replay 25 Dec: PR #4232 went green on a new head; the sweep no longer drafts it."""
    stalled = json.loads(STALLED_4232)
    named_at = datetime.fromisoformat(stalled["occurred_at"])
    assert _swept_4232(_Github4232(), pushed=False) == ["4232"]  # still red on its head: drafted
    assert _swept_4232(_Github4232(), pushed=True) == []
    snapshot: dict[str, object] = {
        "number": "4232",
        "branch": "devorg/4228-lesson-attempts-run-out-of",
        "draft": False,
        "checks": "success",
        "committed_at": "2026-12-25T13:23:40Z",
    }
    as_drafted = {**snapshot, "draft": True}
    assert stalled["payload"]["subject"] in green_draft.unchanged_green_drafts([as_drafted], named_at)
    broken = stall_watch.broken_rules([snapshot], now=named_at)
    rule = stalled["payload"]["rule"]
    assert [b for b in broken if b.rule == rule] == []


#: The trace record of 25 Dec, its reason cut to the part about PR #4232: a ready draft
#: that the merge pass leaves for its own un-draft/merge flow and never releases (GIT-R20).
STALLED_4232_READY = """{"event_type": "flow.stalled", "task_id": "", "source": "dev-org-merge",
"occurred_at": "2026-12-25T17:07:46.667894+00:00", "payload": {"rule": "green-draft-unchanged",
"subject": "PR #4232", "age_seconds": 0, "reason": "PR #4350 is armed and waits for its checks;
 no mergeable PR; passed over #4232 (a ready draft waits for its own un-draft/merge flow
 and is never released)"}}""".replace("\n", "")


def test_the_ready_draft_left_for_its_own_un_draft_flow_is_not_a_stall(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Replay 25 Dec: PR #4232, a ready draft, is left for its own un-draft/merge flow, never named."""
    stalled = json.loads(STALLED_4232_READY)
    now = datetime.fromisoformat(stalled["occurred_at"])
    draft = stalled["payload"]["subject"].removeprefix("PR #")
    snapshot = {
        "number": draft,
        "branch": "devorg/4228-lesson-attempts-run-out-of",
        "draft": True,
        "checks": "success",
        "committed_at": "2026-12-25T16:35:00Z",
    }
    # Without the ready-draft relief the replayed facts break the rule, as the watch saw them.
    assert stalled["payload"]["subject"] in green_draft.unchanged_green_drafts([snapshot], now)

    monkeypatch.setattr("dev_org.core.observe.watch.stall_memory.STATE_PATH", tmp_path / "stall-watch.json")
    monkeypatch.setattr(merge_pass, "LIKENESS_STATE_PATH", tmp_path / "likeness.json")
    records: list[tuple[str, dict[str, object]]] = []
    gateway = _ReleasingGateway()
    service = MergeService(
        gateway=gateway,  # type: ignore[arg-type]
        state=MergeState(enabled=True, shadow_rounds=0),
        now=lambda: now,
        delivery_running=lambda _issue: False,
    )
    live = stall_watch.LiveFacts(lanes=[], now=now, delivery_running=lambda _issue: False)
    reason = stall_watch.watched_pass(
        [snapshot], gateway, service.run_once, lambda event, facts: records.append((event, facts)), live
    )
    assert "un-draft/merge flow" in reason  # the pass leaves it, as in the trace
    assert gateway.released == []  # a ready draft is never released
    assert [facts for event, facts in records if event == "flow.stalled"] == []


def test_only_an_own_ready_draft_is_left_out_of_the_stall_list() -> None:
    """The ready-draft relief takes own non-partial drafts and keeps every other snapshot."""
    ready = {"number": "4232", "branch": "devorg/4228-lesson", "draft": True}
    partial = {"number": "4233", "branch": "devorg/4229-x", "draft": True, "labels": ["partial"]}
    persons = {"number": "4234", "branch": "roy/try-it", "draft": True}
    opened = {"number": "4235", "branch": "devorg/4230-y", "draft": False}
    kept = green_draft.without_ready_drafts([ready, partial, persons, opened])
    assert [snap["number"] for snap in kept] == ["4233", "4234", "4235"]
