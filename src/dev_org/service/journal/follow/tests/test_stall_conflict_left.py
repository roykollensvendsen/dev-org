"""A ready pull request left in conflict with main is named (issue #2763, epic #1605).

Each test runs the loop's own merge pass with the real GitHub adapter, as the
tests of unfinished checks do; only GitHub's answers are stand-ins.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from tests import test_stall_unfinished_checks as shared

from dev_org.core.merge.steps.merge.conflict_give_up import DELIVERY_LIMIT, RETURN_LIMIT
from dev_org.core.observe.watch.stall import watch as stall_watch
from dev_org.core.observe.watch.stall.watch import CONFLICT_LEFT_LIMIT as LIMIT
from dev_org.model.board.board import pick, slice_reasons
from dev_org.model.slices.slice_parser import parse_slice
from dev_org.service.journal.follow import needs
from dev_org.service.loop.loop_wiring import stall_facts

if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping, Sequence

    from dev_org.adapters.gateway.github import GitHubAdapter

RULE = "conflict-left"

#: The live merge pass with its key, clock and memory files in the test's hands.
loop = shared.loop


@dataclass
class ConflictHub(shared.Hub):
    """GitHub with one ready pull request whose checks passed before main moved into its way."""

    checks: dict[str, str] | None = field(default_factory=lambda: dict(shared.DONE))
    state: str = "dirty"

    def pull(self) -> dict[str, object]:
        """The pull request with GitHub's word on whether it conflicts."""
        return {**super().pull(), "mergeable_state": self.state}

    def main_sha(self) -> str:
        """Main's head: a conflict comes or goes here only because main moved (issue #6732)."""
        return f"main-{self.state}"


@pytest.fixture
def conflicted(loop: shared.Loop, monkeypatch: pytest.MonkeyPatch) -> Iterator[shared.Loop]:
    """The merge pass over a GitHub whose one pull request conflicts with main.

    The repair and the trial rebase that finds the conflicting lines both clone
    the repository with the app's token, so their answers are stand-ins: the
    repair fails, as it does for hand-written code. Issue #3703: PR #3657 gave
    the adapter its own repair, and every test here then signed a token with a
    fake key. No test may reach the key or a token.
    """
    loop.hub = loop.adapter.hub = ConflictHub()
    monkeypatch.setattr(loop.adapter, "resolve_conflict", lambda **_pr: False, raising=False)
    monkeypatch.setattr(loop.adapter, "conflict_hunks", lambda *, pr: [f"src/a.py @@ PR #{pr}"])
    yield loop
    assert loop.adapter.touched == []


def _written(loop: shared.Loop, event: str) -> list[Mapping[str, object]]:
    """The records of one kind this rule wrote."""
    return [facts for name, facts in loop.events if name == event and facts["rule"] == RULE]


def _ages(loop: shared.Loop) -> list[int]:
    """How long each named conflict had lasted, in minutes."""
    return [int(str(facts["age_seconds"])) // 60 for facts in _written(loop, "flow.stalled")]


def test_issue_3703_a_repair_that_clones_reaches_for_the_app_token(
    loop: shared.Loop, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The cause: a conflict repair clones from a remote that carries a freshly minted app token.

    PR #3657 gave the adapter that repair, and every test here then signed a
    token with the fixture's fake key and failed on it. Main's own repair of
    generated files clones the same way; now the adapter refuses either.
    """
    loop.hub = loop.adapter.hub = ConflictHub()

    def clone_and_repair(*, pr: str) -> bool:
        branch = "devorg/7-change"
        return bool(loop.adapter.regenerate_conflict_pr(pr=pr, branch=branch, paths=(), commands=()))

    monkeypatch.setattr(loop.adapter, "resolve_conflict", clone_and_repair, raising=False)
    with pytest.raises(shared.CredentialTouchedError):
        loop.at(0)
    assert loop.adapter.touched == ["token"]


def test_the_conflict_passes_reach_the_conflict_step_without_a_credential(conflicted: shared.Loop) -> None:
    """The guard: the conflict goes through the repair and back to its engine, yet no key or token is read."""
    for minutes in (0, 30, 121, 240):
        conflicted.at(minutes)
    assert "merge.conflict_returned" in [name for name, _facts in conflicted.events]
    assert conflicted.adapter.touched == []


def test_a_conflict_left_past_the_limit_is_named_once(conflicted: shared.Loop) -> None:
    """Nothing before two hours, then one record with the pull request, however long it lasts."""
    conflicted.at(0)
    conflicted.at(119)
    assert _ages(conflicted) == []
    conflicted.at(121)
    conflicted.at(240)
    (stall,) = _written(conflicted, "flow.stalled")
    assert (stall["subject"], stall["age_seconds"]) == ("PR #7", 121 * 60)


def test_the_replayed_pr_3255_conflict_is_not_named_while_the_merge_pass_still_works_it(
    conflicted: shared.Loop,
) -> None:
    """Issue #3271: PR #3255 was named at 60 minutes while its engine still had the conflict.

    The merge pass sends a conflict back up to three times, half an hour apart,
    then closes the PR; the watch now waits past that before it names a stall.
    """
    for minutes in (0, 30, 60, 61, 90):
        conflicted.at(minutes)
    assert _ages(conflicted) == []
    assert LIMIT > RETURN_LIMIT * DELIVERY_LIMIT


@pytest.mark.parametrize(
    "hub",
    # Other files come with another head; the merge pass judges a PR again only on a change (issue #6683).
    [{"draft": True}, {"labels": ("needs:human",)}, {"paths": ("dev-org-specification.md",), "head": "spec"}],
    ids=["draft", "held", "protected"],
)
def test_a_draft_or_held_pull_request_is_not_named(conflicted: shared.Loop, hub: dict[str, object]) -> None:
    """None is named after three hours; the same one is, once nothing excuses it."""
    for minutes in (0, 90, 180):
        conflicted.at(minutes, **hub)
    assert _ages(conflicted) == []
    conflicted.at(200, **vars(ConflictHub()))
    conflicted.at(321)
    assert _ages(conflicted) == [121]


def test_a_conflict_gone_before_the_limit_is_not_named(conflicted: shared.Loop) -> None:
    """A conflict that ends in time leaves no record, and a later one gets its own wait."""
    conflicted.at(0)
    conflicted.at(110, state="blocked")
    conflicted.at(115, state="dirty")
    conflicted.at(220)
    assert _ages(conflicted) == []
    assert _written(conflicted, "flow.unstalled") == []


def test_the_stall_ends_with_the_conflict_and_a_new_commit_restarts_the_wait(
    conflicted: shared.Loop,
) -> None:
    """A second commit gets its own wait; once the conflict is gone the stall closes, once."""
    conflicted.at(0)
    conflicted.at(110, head="second")
    conflicted.at(220)
    assert _ages(conflicted) == []
    conflicted.at(231)
    assert _ages(conflicted) == [121]
    assert _written(conflicted, "flow.unstalled") == []
    conflicted.at(240, state="blocked")
    conflicted.at(245)
    assert _written(conflicted, "flow.unstalled") == [{"rule": RULE, "subject": "PR #7"}]


def test_an_unknown_merge_state_neither_ends_the_stall_nor_restarts_the_wait(conflicted: shared.Loop) -> None:
    """GitHub forgets the merge state when main moves; the watch keeps what it remembers."""
    conflicted.at(0)
    conflicted.at(30, state="unknown")
    conflicted.at(121, state="dirty")
    conflicted.at(123, state="unknown")
    conflicted.at(125, state="dirty")
    assert _ages(conflicted) == [121]
    assert _written(conflicted, "flow.unstalled") == []


def test_needs_you_says_it_plainly_and_the_lesson_can_be_taken(conflicted: shared.Loop) -> None:
    """The row has no rule name in it, and the loop's own ready-check and pick accept the lesson."""
    conflicted.at(0)
    conflicted.at(121)
    stalls = needs.read_open_stalls(shared.START + timedelta(minutes=130))
    rows = needs.stall_rows(stalls, project="dev-org")
    assert rows == [("dev-org", "PR #7", "stalled: left in conflict with main", 130)]
    (issue,) = [filed for filed in conflicted.adapter.filed if RULE in filed.title]
    files = parse_slice(issue.body).expected_files
    assert files
    assert [path for path in files if not (shared.ROOT / path).is_file()] == []
    assert slice_reasons(issue, [issue]) == []
    assert pick([issue]) == issue


# Issue #3590: PR #3562 (issue #3558) was red and in conflict with main on 24 December. It waited
# for its rebase, which the merge pass had timed, yet red-ready-pr named it after 32 minutes.
_RED_TRACE = (
    (Path(__file__).resolve().parents[6] / "tests") / "fixtures" / "stalls" / "red_ready_in_conflict.jsonl"
)
_RED = {"docs": "success", "tests": "failure"}


def _stalled_rules(loop: shared.Loop) -> list[object]:
    """The rules named so far, oldest first."""
    return [facts["rule"] for name, facts in loop.events if name == "flow.stalled"]


def _replayed(tmp_path: Path, mergeable: str) -> list[tuple[str, object, object]]:
    """The stall records the trace's looks give for PR #3562 when GitHub answers ``mergeable``."""
    *skips, stall = map(json.loads, _RED_TRACE.read_text(encoding="utf-8").splitlines())
    facts = stall["payload"]
    named = datetime.fromisoformat(stall["occurred_at"])
    looks = [named - timedelta(seconds=facts["age_seconds"])]
    looks += [datetime.fromisoformat(skip["occurred_at"]) for skip in skips]
    run = {"name": facts["check"], "status": "COMPLETED", "conclusion": "FAILURE"}
    number = int(facts["subject"].removeprefix("PR #"))
    snapshot = {"number": number, "head_sha": "8ee9cabb", "check_runs": [run], "mergeable": mergeable}
    written: list[tuple[str, object, object]] = []

    def record(event: str, payload: dict[str, object]) -> None:
        written.append((event, payload["rule"], payload["subject"]))

    for now in [*looks, named]:
        broken = stall_watch.broken_rules([snapshot], now=now)
        stall_watch.tend(broken, now, "pass", record, tmp_path / mergeable)
    return written


def test_trace_3590_red_pr_3562_in_conflict_is_no_red_ready_stall(tmp_path: Path) -> None:
    """Replay: the red PR waits for its rebase, so no rule names it; without the conflict one does."""
    assert _replayed(tmp_path, "CONFLICTING") == []
    assert ("flow.stalled", "red-ready-pr", "PR #3562") in _replayed(tmp_path, "MERGEABLE")


def test_a_red_pull_request_in_conflict_is_named_by_the_conflict_rule_alone(conflicted: shared.Loop) -> None:
    """The live merge pass still names it, once, when the conflict outlasts its two hours."""
    for minutes in (0, 31, 119):
        conflicted.at(minutes, checks=_RED)
    assert "red-ready-pr" not in _stalled_rules(conflicted)
    assert RULE not in _stalled_rules(conflicted)
    conflicted.at(121)
    assert _ages(conflicted) == [121]
    assert "red-ready-pr" not in _stalled_rules(conflicted)


def test_a_red_pull_request_is_named_once_its_conflict_is_gone(conflicted: shared.Loop) -> None:
    """The red rule's own wait starts when the conflict ends, so a red PR is never forgotten."""
    conflicted.at(0, checks=_RED)
    conflicted.at(40, state="blocked")
    conflicted.at(69)
    assert "red-ready-pr" not in _stalled_rules(conflicted)
    conflicted.at(71)
    assert "red-ready-pr" in _stalled_rules(conflicted)


@pytest.fixture
def reads(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """How many pull requests the stall watch read from GitHub in each pass."""
    counts: list[int] = []
    read = stall_facts.with_stall_facts

    def counted(snapshots: Sequence[Mapping[str, object]], adapter: GitHubAdapter) -> list[dict[str, object]]:
        counts.append(len(snapshots))
        return read(snapshots, adapter)

    monkeypatch.setattr(stall_facts, "with_stall_facts", counted)
    return counts


@pytest.mark.parametrize(
    ("before", "change"),
    [
        ({}, {"head": "second"}),
        ({"labels": ("needs:human",)}, {"labels": ()}),
        ({}, {"state": "blocked"}),
        ({"checks": _RED}, {"state": "blocked"}),
    ],
    ids=["new-commit", "hold-lifted", "conflict-gone", "red-conflict-gone"],
)
def test_issue_6742_a_change_on_the_stand_in_github_is_read_again(
    conflicted: shared.Loop, reads: list[int], before: dict[str, object], change: dict[str, object]
) -> None:
    """The cause of the red main: the watch keeps settled facts until GitHub shows a change.

    The stand-in changed without moving the pull request's last update or main's
    head, so the merge pass never read it again and the rules judged old facts.
    """
    conflicted.at(0, **before)
    conflicted.at(1)
    conflicted.at(2, **change)
    assert reads == [1, 0, 1]
