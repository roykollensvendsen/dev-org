"""Name a stuck pull request or issue within minutes (issue #1606, epic #1605).

On 18 Dec the supervisor found each stall by hand: a green PR nobody armed,
a red PR nobody handed back, an issue skipped for the same reason again and
again, a lane still running for a closed issue, a green PR waiting behind
one in conflict (issue #1621). A ready PR whose required checks never finish
is named too (issue #2723), and so is one left in conflict with main (issue
#2763). This watch checks those rules on every merge
pass, over the snapshots the pass already holds, never changes a PR, and
writes ``flow.stalled`` once when a rule stays broken past its limit and
``flow.unstalled`` when it holds again. The open stalls are kept in a small
JSON memory, in ``dev_org.core.stall_memory``, that ``dev-org needs`` reads (issue #4259).
"""

from __future__ import annotations

import contextlib
import logging
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

from dev_org.core import ci_hold_text, green_draft, merge_pass, red_pr_sweep, stall_memory
from dev_org.core.branches import is_own_branch
from dev_org.core.labels import NEEDS_HUMAN_LABEL
from dev_org.core.stall import lesson as stall_lesson
from dev_org.core.stall import merged_open
from dev_org.core.stall import relief as stall_relief
from dev_org.core.stall_memory import (
    CHECKS_UNFINISHED,
    CONFLICT_LEFT,
    CONFLICT_LEFT_LIMIT,
    GREEN_BEHIND_BLOCKER,
    GREEN_NOT_ARMED,
    LANE_ON_CLOSED,
    MERGED_ISSUE_OPEN,
    RED_NOT_HANDED_BACK,
    RED_READY_PR,
    RED_READY_PR_LIMIT,
    REREVIEW_OVERDUE,
    SKIPPED_AGAIN,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence
    from pathlib import Path

_LOG = logging.getLogger(__name__)

#: How long each time rule may stay broken before it is a stall.
LIMITS = {
    CONFLICT_LEFT: CONFLICT_LEFT_LIMIT,
    # CI stops a test group after 30 minutes, so an hour is never just a slow run
    CHECKS_UNFINISHED: timedelta(minutes=60),
    RED_READY_PR: RED_READY_PR_LIMIT,
    GREEN_BEHIND_BLOCKER: timedelta(minutes=15),
    GREEN_NOT_ARMED: timedelta(minutes=10),
    RED_NOT_HANDED_BACK: timedelta(minutes=20),
    LANE_ON_CLOSED: timedelta(minutes=10),
    MERGED_ISSUE_OPEN: timedelta(minutes=15),  # counted from the merge itself (issue #5683)
    # the draft's own last commit already measured its 30 minutes (issue #1640)
    green_draft.GREEN_DRAFT_UNCHANGED: timedelta(0),
    # the merge pass already asked the reviewer again; two hours on, the supervisor is told (issue #4965)
    REREVIEW_OVERDUE: timedelta(hours=2),
}

#: How many passes in a row one issue may be skipped for the same reason.
SKIP_LIMIT = 10

_GREEN = {"SUCCESS", "PASSED", "GREEN", "CLEAN"}
_RED = {"FAILURE", "FAILED", "RED", "ERROR"}


@dataclass(frozen=True)
class Broken:
    """One broken rule: its subject, skip count, blocker, and failed check with its error."""

    rule: str
    subject: str
    count: int = 0
    blocker: str = ""
    check: str = ""
    error: str = ""
    attempt: str = ""
    started: str = ""
    #: The facts behind the rule could not be read this pass: remember, judge nothing.
    unread: bool = False
    #: The commit the rule judges, when a new one starts the wait afresh.
    head: str = ""
    #: What else the stall holds up, such as the files and issues behind it.
    detail: str = ""
    #: When the fault began, for a rule that knows; else the first pass that saw it.
    since: str = ""


@dataclass(frozen=True)
class LiveFacts:
    """What the caller knows beyond the PRs: the running attempts and, in a replay, the clock.

    Each lane names its issue, that issue's state, and the attempt. ``None``
    means the attempts or the states could not be read, which is not the same
    as no attempt running (issue #2682).
    """

    lanes: Sequence[Mapping[str, object]] | None = None
    now: datetime | None = None
    #: The drafts the merge state released in earlier passes (issue #3287).
    released: frozenset[str] = frozenset()
    #: The merge pass's own question whether an issue's delivery runs (issue #3314).
    delivery_running: Callable[[str], bool] | None = None
    #: The released drafts as the merge state holds them once the pass ran (issue #3707).
    released_since: Callable[[], frozenset[str]] | None = None
    #: Each issue a merge should have closed, as ``merged_open`` reads it; None when unread (issue #5683).
    merged: Sequence[Mapping[str, object]] | None = None


def _released(live: LiveFacts) -> frozenset[str]:
    """The drafts released before this pass, read again after it ran (issue #3707).

    On 24 Dec PR #3697 was released while the next pass read GitHub; that pass
    had loaded its state before, so the watch named the closed draft.
    """
    since = live.released_since() if live.released_since is not None else frozenset()
    return live.released | since


def _closed_running(lane: Mapping[str, object]) -> Broken | None:
    """An attempt dev-org still records as running on an issue the board has closed (issue #1657).

    On 18 Dec issue #1600 showed as running for 514 minutes after it closed.
    An attempt the caller found with no engine or check left is not named
    (issue #3987): the merge pass has nothing to end, and the delivery stops
    itself at its next look at the board.
    """
    running = str(lane.get("state") or lane.get("status") or "").lower() == "running"
    if lane.get("working") is False:
        return None
    if not running or str(lane.get("issue_state") or "").lower() != "closed":
        return None
    attempt = str(lane.get("attempt") or lane.get("attempt_id") or "")
    started = str(lane.get("started_at") or "")
    return Broken(LANE_ON_CLOSED, f"issue #{lane.get('issue')}", attempt=attempt, started=started)


def _attempt_facts(item: Broken, now: datetime) -> dict[str, object]:
    """The attempt's id and its age in seconds, for a stall that names an attempt."""
    facts: dict[str, object] = {"attempt": item.attempt}
    with contextlib.suppress(ValueError, TypeError):
        facts["attempt_age_seconds"] = int((now - datetime.fromisoformat(item.started)).total_seconds())
    return facts


def _checks(snapshot: Mapping[str, object]) -> str:
    """The PR's check verdict as an upper-case word."""
    for key in ("checks", "ci_state", "checks_state", "status"):
        value = snapshot.get(key)
        if value:
            return str(value).upper()
    return ""


def _held(snapshot: Mapping[str, object]) -> bool:
    """Whether a person or a gate holds the PR on purpose, by a flag or the ``needs:human`` label."""
    flags = (snapshot.get("needs_human"), snapshot.get("hold"), snapshot.get("protected"))
    return any(flags) or NEEDS_HUMAN_LABEL in _label_names(snapshot)


def _label_names(snapshot: Mapping[str, object]) -> set[str]:
    """The names of the PR's labels, given as strings or as GitHub's label objects."""
    labels = snapshot.get("labels")
    items = labels if isinstance(labels, list) else []
    return {str(label.get("name") if isinstance(label, dict) else label) for label in items}


def _conflicted(snapshot: Mapping[str, object]) -> bool:
    """Whether GitHub reports the PR in conflict with main."""
    return str(snapshot.get("mergeable") or "").upper() == "CONFLICTING" or bool(snapshot.get("conflict"))


def _is_draft(snapshot: Mapping[str, object]) -> bool:
    """Whether the PR is still a draft."""
    return bool(snapshot.get("draft") or snapshot.get("isDraft"))


def _pr(snapshot: Mapping[str, object]) -> str:
    """The PR's name as a stall's subject, such as ``PR #12``."""
    return f"PR #{snapshot.get('number') or snapshot.get('pr')}"


def _cannot_merge(snapshot: Mapping[str, object]) -> bool:
    """Whether the PR conflicts with main or its checks are red."""
    return _conflicted(snapshot) or _checks(snapshot) in _RED


def _waits_for_person(snapshot: Mapping[str, object]) -> bool:
    """Whether only a person can move the PR on, whatever stands ahead of it.

    On 23 Dec PR #3374 needed a review and had none, yet the red PR #3390
    ahead of it was blamed (issue #3397). A PR dev-org did not open is never
    merged by the gate, so it waits for its author.
    """
    asked = snapshot.get("review_awaited") or snapshot.get("review_asked") or snapshot.get("rereview_due")
    return bool(asked) or _persons_own(snapshot)


#: Set on a PR the pass being judged armed itself; one armed earlier carries only ``auto_merge_armed``.
ARMED_NOW = "armed_this_pass"


def _free_green(snapshot: Mapping[str, object]) -> bool:
    """Whether the PR is green and nothing but the queue keeps it waiting.

    On 26 Dec one pass armed PR #4539 and then named it as blocked for the 39
    minutes before (issue #4562). Arming ends that wait, so a PR armed just now
    is left out; one still open 15 minutes after its arming is named again.
    """
    waits = (_held(snapshot), _waits_for_person(snapshot), snapshot.get(ARMED_NOW))
    return _checks(snapshot) in _GREEN and not any(waits)


def _blocked_behind(snapshots: Sequence[Mapping[str, object]]) -> list[Broken]:
    """Each green, mergeable PR that stands behind a PR that cannot merge, with that blocker."""
    broken: list[Broken] = []
    blocker = ""
    for snap in [s for s in snapshots if not _is_draft(s)]:
        if _cannot_merge(snap):
            blocker = blocker or _pr(snap)
        elif blocker and _free_green(snap):
            broken.append(Broken(GREEN_BEHIND_BLOCKER, _pr(snap), blocker=blocker))
    return broken


_FAILED_RUNS = {"FAILURE", "FAILED", "ERROR", "TIMED_OUT", "STARTUP_FAILURE", "ACTION_REQUIRED"}


def _first_line(text: object) -> str:
    """The first non-empty line of an error text, stripped."""
    return next((line.strip() for line in str(text or "").splitlines() if line.strip()), "")


def _run_error(run: Mapping[str, object]) -> str:
    """The first line of a check run's error, from its own field or its output."""
    output = run.get("output")
    parts = [run.get("error"), run.get("summary"), run.get("text")]
    if isinstance(output, dict):
        parts += [output.get("summary"), output.get("text"), output.get("title")]
    return next((line for line in map(_first_line, parts) if line), "")


def _check_runs(snapshot: Mapping[str, object]) -> list[dict[str, object]]:
    """The PR's readable check runs, from whichever field the snapshot carries them in."""
    runs = snapshot.get("check_runs") or snapshot.get("statusCheckRollup") or []
    return [run for run in runs if isinstance(run, dict)] if isinstance(runs, list) else []


def _required(run: Mapping[str, object]) -> bool:
    """Whether a check run is not marked optional."""
    return run.get("required", run.get("isRequired", True)) is not False


def _completed_failure(run: Mapping[str, object]) -> bool:
    """Whether a check run has finished and failed; cancelled or running runs never count."""
    status = str(run.get("status") or "COMPLETED").upper()
    return status == "COMPLETED" and str(run.get("conclusion") or "").upper() in _FAILED_RUNS


def _rerunning(runs: Sequence[Mapping[str, object]]) -> bool:
    """Whether a required check run has not finished, so the PR's checks are running again (issue #3700).

    PR #3657's failed shards were rerun at 09.53 UTC on 24 December. The summary check
    ``checks (3.14)`` still showed the old failure, and the watch named it at 09.54.
    """
    return any(_required(run) and _status(run) != "COMPLETED" for run in runs)


def _status(run: Mapping[str, object]) -> str:
    """A check run's status as an upper-case word; a run that names none has finished."""
    return str(run.get("status") or "COMPLETED").upper()


def _failed_required(snapshot: Mapping[str, object]) -> Mapping[str, object] | None:
    """The first completed, required check run that failed, unless the checks run again."""
    runs = _check_runs(snapshot)
    if _rerunning(runs):
        return None
    for run in runs:
        if _required(run) and _completed_failure(run):
            return run
    return None


#: What a red head is judged as once it went back to its engine: a new wait (issue #3556).
HANDED_MARK = "@handed-back"


def _judged_head(snapshot: Mapping[str, object]) -> str:
    """The red head the rule judges, marked once it went back to its engine (issue #3556).

    PR #3345 was red from 21.33 UTC on 23 December while the loop was down. It
    went back to its engine at 00.17, and the watch named it at 00.26 with the
    old age, before any lane could take it. The hand-back starts the wait afresh.
    """
    head = str(snapshot.get("head_sha") or "")
    return f"{head}{HANDED_MARK}" if head and _sent_to_engine(snapshot) else head


def red_ready_prs(snapshots: Sequence[Mapping[str, object]]) -> list[Broken]:
    """Each ready (not draft) PR with a failed required check, naming that check and its error.

    PR #3562 was red and in conflict with main on 24 December. Only a rebase could
    move it, and the merge pass gives that longer than this rule's 30 minutes, so the
    conflict rule names such a PR instead (issue #3590).

    PR #3631 changed CI's workflow files and was red on 24 December, held for the
    operator with ``needs:human``. Only the operator could move it, yet the rule named
    it after 30 minutes, so a PR held on purpose is never named here (issue #3653).

    PR #3926 was red on 24 December on a branch dev-org did not open. The merge pass
    never merges, drafts or hands back such a PR, so only its author can move it, and
    it is not named here either (issue #3936).
    """
    broken: list[Broken] = []
    for snap in [s for s in snapshots if _judged_red_ready(s)]:
        run = _failed_required(snap)
        if run is not None:
            name, head = str(run.get("name") or run.get("context") or ""), _judged_head(snap)
            broken.append(Broken(RED_READY_PR, _pr(snap), check=name, error=_run_error(run), head=head))
    return broken


def _judged_red_ready(snapshot: Mapping[str, object]) -> bool:
    """Whether the red-ready rule judges the PR: ready, not in conflict, held by nobody, and dev-org's own."""
    waits = (_is_draft(snapshot), _conflict_named(snapshot), _held(snapshot), _persons_own(snapshot))
    return not any(waits)


def _unfinished(snapshot: Mapping[str, object]) -> Broken | None:
    """A ready PR nobody holds whose required checks have not all finished, naming those checks.

    When the checks could not be read, what is remembered of the PR is kept as it is.
    A PR in conflict with main never starts its checks, so the conflict rule names it
    instead (issue #3544: PR #3533 waited 61 minutes for checks that could not run).
    """
    if _is_draft(snapshot) or _held(snapshot) or _conflicted(snapshot):
        return None
    if snapshot.get("checks_unread"):
        return Broken(CHECKS_UNFINISHED, _pr(snapshot), unread=True)
    names = snapshot.get("unfinished_checks")
    if not isinstance(names, list) or not names:
        return None
    waiting, head = ", ".join(map(str, names)), str(snapshot.get("head_sha") or "")
    return Broken(CHECKS_UNFINISHED, _pr(snapshot), check=waiting, error="not finished", head=head)


def _left_in_conflict(snapshot: Mapping[str, object]) -> Broken | None:
    """A ready PR nobody holds that conflicts with main, with the commit that does.

    GitHub forgets whether a PR conflicts each time main moves. Until it knows
    again, what is remembered of the PR is kept as it is.
    """
    if _is_draft(snapshot) or _held(snapshot):
        return None
    if snapshot.get("conflict_unread"):
        return Broken(CONFLICT_LEFT, _pr(snapshot), unread=True)
    if not _conflicted(snapshot):
        return None
    return Broken(CONFLICT_LEFT, _pr(snapshot), head=str(snapshot.get("head_sha") or ""))


def _conflict_named(snapshot: Mapping[str, object]) -> bool:
    """Whether the conflict rule names this PR now; a merge state GitHub forgot does not count."""
    left = _left_in_conflict(snapshot)
    return left is not None and not left.unread


@dataclass(frozen=True)
class PassFacts:
    """What one merge pass knows that the rules read: its PRs, lanes, skip counts and clock."""

    snapshots: Sequence[Mapping[str, object]]
    lanes: Sequence[Mapping[str, object]]
    skips: Mapping[str, int]
    now: datetime
    merged: Sequence[Mapping[str, object]] = ()


def _persons_own(snapshot: Mapping[str, object]) -> bool:
    """Whether the PR is on a branch dev-org did not open; one that names no branch is not judged."""
    branch = str(snapshot.get("branch") or "")
    return bool(branch) and not is_own_branch(branch)


def _green_unarmed(snapshot: Mapping[str, object]) -> bool:
    """Whether a green, mergeable, ready PR that nobody holds still waits without auto-merge.

    A PR whose reviewer was asked to look again waits for that person, so the
    merge gate rightly leaves it unarmed (issue #3043). One whose reviewer
    could not be asked is still named: nobody knows it waits. A person's own PR
    is never armed by the gate (GIT-R22), so it is not named (issue #3122).
    One whose owner the merge pass told of a missing review, by a label the
    owner may since have taken off, waits for that person too: PR #3374 was
    named after 19 minutes (issue #3400).
    """
    if _checks(snapshot) not in _GREEN or _conflicted(snapshot) or _is_draft(snapshot):
        return False
    asked = snapshot.get("review_asked") or snapshot.get("review_told") or snapshot.get("rereview_due")
    waits = (_held(snapshot), snapshot.get("auto_merge_armed"), asked)
    return not any((*waits, _persons_own(snapshot)))


def _pr_verdicts(snapshot: Mapping[str, object], now: datetime) -> list[Broken]:
    """The green-not-armed and red-not-handed-back rules for one PR, in that order."""
    found: list[Broken] = []
    if _green_unarmed(snapshot):
        found.append(Broken(GREEN_NOT_ARMED, _pr(snapshot)))
    if _checks(snapshot) in _RED and not _is_draft(snapshot) and not _on_its_way(snapshot, now):
        found.append(Broken(RED_NOT_HANDED_BACK, _pr(snapshot)))
    return found


def _on_its_way(snapshot: Mapping[str, object], now: datetime) -> bool:
    """Whether the red PR went back, waits for a person, or waits for its head's rerun (issue #4418).

    PR #4408's rerun was asked at 19:37 UTC on 25 December, and the summary
    check still read failed while it ran. red-ready-pr stays the backstop.
    """
    number = str(snapshot.get("number") or snapshot.get("pr") or "")
    head = str(snapshot.get("head_sha") or "")
    return _sent_to_engine(snapshot) or red_pr_sweep.rerun_running(number, head, now.timestamp())


def _sent_to_engine(snapshot: Mapping[str, object]) -> bool:
    """Whether the PR's red head already went back to its engine, which waits for a lane (issue #3450).

    A red PR the operator holds back waits for that person instead (issue #3647),
    and so does one on a branch dev-org did not open (issue #3933).
    """
    number = str(snapshot.get("number") or snapshot.get("pr") or "")
    handed = red_pr_sweep.handed_back(number, str(snapshot.get("head_sha") or ""))
    return handed or red_pr_sweep.waits_for_operator(snapshot) or red_pr_sweep.waits_for_author(snapshot)


def _rule_blocked_behind(facts: PassFacts) -> list[Broken]:
    """Green PRs waiting behind one that cannot merge."""
    return _blocked_behind(facts.snapshots)


def _rule_red_ready(facts: PassFacts) -> list[Broken]:
    """Ready PRs with a failed required check."""
    return red_ready_prs(facts.snapshots)


def _rule_unfinished_checks(facts: PassFacts) -> list[Broken]:
    """Ready PRs whose required checks have not finished (issue #2723)."""
    return [b for b in map(_unfinished, facts.snapshots) if b is not None]


def _rule_conflict_left(facts: PassFacts) -> list[Broken]:
    """Ready PRs left in conflict with main (issue #2763)."""
    return [b for b in map(_left_in_conflict, facts.snapshots) if b is not None]


def _rule_green_drafts(facts: PassFacts) -> list[Broken]:
    """Green drafts left unchanged too long (issue #1640)."""
    running = green_draft.running_issues(facts.lanes)
    unchanged = green_draft.unchanged_green_drafts(facts.snapshots, facts.now, running)
    return [Broken(green_draft.GREEN_DRAFT_UNCHANGED, pr) for pr in unchanged]


def _rule_pr_verdicts(facts: PassFacts) -> list[Broken]:
    """Green PRs nobody armed and red PRs nobody handed back, PR by PR."""
    return [item for snap in facts.snapshots for item in _pr_verdicts(snap, facts.now)]


def _rule_closed_lanes(facts: PassFacts) -> list[Broken]:
    """Attempts still running on a closed issue."""
    return [b for b in map(_closed_running, facts.lanes) if b is not None]


def _rule_rereview_overdue(facts: PassFacts) -> list[Broken]:
    """Fixed PRs whose reviewer was asked to look again, with the files they hold and issues they block.

    PR #4679 held seven files for 17 hours after its fix (issue #4965). The
    wait counts from the first pass that saw the reviewer asked on this head.
    """
    return [_rereview(snap) for snap in facts.snapshots if isinstance(snap.get("rereview_due"), dict)]


def _rereview(snapshot: Mapping[str, object]) -> Broken:
    """The stall of one fixed PR still waiting for its reviewer."""
    due = snapshot.get("rereview_due")
    reviewer = str(due.get("reviewer") or "") if isinstance(due, dict) else ""
    files = ", ".join(str(path) for path in _listed(snapshot, "changed_paths")) or "none named"
    issues = ", ".join(f"#{issue}" for issue in _listed(snapshot, "blocks")) or "none named"
    text = f"waits for {reviewer} to look again; holds files: {files}; blocks issues: {issues}"
    return Broken(REREVIEW_OVERDUE, _pr(snapshot), head=str(snapshot.get("head_sha") or ""), detail=text)


def _listed(snapshot: Mapping[str, object], key: str) -> list[object]:
    """The snapshot's list under ``key``; empty when it holds none."""
    value = snapshot.get(key)
    return list(value) if isinstance(value, list) else []


def _rule_skipped_again(facts: PassFacts) -> list[Broken]:
    """Issues skipped for the same reason more than the limit allows."""
    return [Broken(SKIPPED_AGAIN, key, count) for key, count in facts.skips.items() if count > SKIP_LIMIT]


def _rule_merged_open(facts: PassFacts) -> list[Broken]:
    """Issues still open though dev-org's own complete PR for them merged (issue #5683)."""
    left = [merge for merge in facts.merged if merged_open.left_open(merge)]
    return [
        Broken(
            MERGED_ISSUE_OPEN,
            f"issue #{merge['issue']}",
            detail=merged_open.words(merge),
            since=str(merge["merged_at"]),
        )
        for merge in left
    ]


#: The rule table: each checker reads one pass's facts and names what it finds broken.
#: ``broken_rules`` runs each once per pass, in this order; a new rule is one more entry.
RULES: tuple[Callable[[PassFacts], list[Broken]], ...] = (
    _rule_blocked_behind,
    _rule_red_ready,
    _rule_unfinished_checks,
    _rule_conflict_left,
    _rule_green_drafts,
    _rule_pr_verdicts,
    _rule_closed_lanes,
    _rule_skipped_again,
    _rule_rereview_overdue,
    _rule_merged_open,
)


def broken_rules(
    snapshots: Sequence[Mapping[str, object]],
    lanes: Sequence[Mapping[str, object]] = (),
    skips: Mapping[str, int] | None = None,
    now: datetime | None = None,
    merged: Sequence[Mapping[str, object]] = (),
) -> list[Broken]:
    """Every rule broken in this pass's snapshots, lanes, skip counts and merges."""
    facts = PassFacts(snapshots, lanes, skips or {}, now or datetime.now(UTC), merged)
    return [item for rule in RULES for item in rule(facts)]


def _key(item: Broken) -> str:
    """The memory's key for one broken rule on one subject."""
    return f"{item.rule}|{item.subject}"


def _due(item: Broken, age: timedelta) -> bool:
    """Whether a broken rule has stayed broken past its limit."""
    if item.rule == SKIPPED_AGAIN:
        return item.count > SKIP_LIMIT
    return age >= LIMITS[item.rule]


def _follow_head(item: Broken, entry: dict[str, object], now: datetime) -> None:
    """Start the wait afresh when a new commit started new checks; a named stall stays as it is."""
    if not item.head or entry.get("stalled"):
        return
    if entry.get("head", item.head) != item.head:
        entry["since"] = now.isoformat()
    entry["head"] = item.head


def _newly_stalled(item: Broken, memory: dict[str, dict[str, object]], now: datetime) -> timedelta | None:
    """Remember a broken rule; answer its age when it has just become a stall, else None."""
    since = item.since or now.isoformat()
    fresh: dict[str, object] = {"rule": item.rule, "subject": item.subject, "since": since}
    entry = memory.setdefault(_key(item), fresh)
    if item.blocker:
        entry["blocked_by"] = item.blocker
    _follow_head(item, entry, now)
    age = now - datetime.fromisoformat(str(entry["since"]))
    if entry.get("stalled") or not _due(item, age):
        return None
    entry["stalled"] = True
    return age


def _stall_payload(item: Broken, age: timedelta, reason: str, now: datetime) -> dict[str, object]:
    """The ``flow.stalled`` event's facts: rule, subject, age, and what the rule names."""
    payload: dict[str, object] = {
        "rule": item.rule,
        "subject": item.subject,
        "age_seconds": int(age.total_seconds()),
        "reason": reason,
    }
    if item.blocker:
        payload["blocked_by"] = item.blocker
    if item.check:
        payload["check"] = item.check
        payload["error"] = item.error
    if item.attempt:
        payload.update(_attempt_facts(item, now))
    if item.detail:
        payload["detail"] = item.detail
    return payload


def _release(
    memory: dict[str, dict[str, object]], seen: set[str], record: Callable[[str, dict[str, object]], None]
) -> None:
    """Forget each rule that holds again; ``flow.unstalled`` for each that had stalled."""
    for key in [k for k in memory if k not in seen]:
        entry = memory.pop(key)
        if entry.get("stalled"):
            record("flow.unstalled", {"rule": entry["rule"], "subject": entry["subject"]})


#: The rules whose open stall a new commit closes: the new head is a new red, not the old one.
HEAD_CLOSES_STALL = frozenset({RED_READY_PR})


def _close_on_new_head(
    item: Broken, memory: dict[str, dict[str, object]], record: Callable[[str, dict[str, object]], None]
) -> None:
    """Close a red-ready-pr stall whose PR has a new head since it stalled (issue #3503).

    PR #3457 stalled red at 18.23 UTC on 23 December; its engine pushed at
    18.24 and the new head was red again at 18.28. A pass that missed the
    running checks kept the old stall open, with the old head's age.
    """
    entry = memory.get(_key(item))
    if item.rule not in HEAD_CLOSES_STALL or not item.head or entry is None or not entry.get("stalled"):
        return
    if entry.get("head", item.head) == item.head:
        return
    memory.pop(_key(item))
    record("flow.unstalled", {"rule": item.rule, "subject": item.subject})


def tend(
    broken: Sequence[Broken],
    now: datetime,
    reason: str,
    record: Callable[[str, dict[str, object]], None],
    state_path: Path | None = None,
) -> list[dict[str, object]]:
    """Record each stall once and each recovery once; answer the open stalls."""
    path = stall_memory.path(state_path)
    memory = stall_memory.load(path)
    for item in [b for b in broken if not b.unread]:
        _close_on_new_head(item, memory, record)
        age = _newly_stalled(item, memory, now)
        if age is not None:
            record("flow.stalled", _stall_payload(item, age, reason, now))
    _release(memory, {_key(item) for item in broken}, record)
    stall_memory.save(path, memory)
    return [e for e in memory.values() if e.get("stalled")]


def _unread(live: LiveFacts) -> list[Broken]:
    """What is remembered of each rule whose facts cannot be read this pass, kept as it is."""
    facts = {LANE_ON_CLOSED: live.lanes, MERGED_ISSUE_OPEN: live.merged}
    unread = {rule for rule, read in facts.items() if read is None}
    remembered = stall_memory.load(stall_memory.path(None)).values()
    entries = [entry for entry in remembered if entry.get("rule") in unread]
    return [Broken(str(entry["rule"]), str(entry.get("subject")), unread=True) for entry in entries]


def watch_pass(
    snapshots: Sequence[Mapping[str, object]],
    reason: str,
    record: Callable[[str, dict[str, object]], None],
    now: datetime | None = None,
    live: LiveFacts | None = None,
) -> str:
    """The merge pass's hook: check the rules, never fail the pass, answer its reason unchanged."""
    now, live = now or datetime.now(UTC), live or LiveFacts()
    try:
        broken = broken_rules(snapshots, live.lanes or (), now=now, merged=live.merged or ())
        tend([*broken, *_unread(live)], now, reason, record)
    except (OSError, ValueError, LookupError, TypeError, AttributeError, RuntimeError) as error:
        # a watch failure, or a sink that raises, never stops the merge pass
        _LOG.warning("stall watch failed: %s", error)
    return reason


def watched_pass(
    snapshots: Sequence[Mapping[str, object]],
    adapter: object,
    run_once: Callable[[Sequence[Mapping[str, object]]], Any],
    record: Callable[[str, dict[str, object]], None] | None,
    live: LiveFacts | None = None,
) -> str:
    """Hold terminal-view PRs, run one merge pass, then check the rules on its snapshots.

    The answer is the pass's reason with the held PRs named after it, as before.
    A merge service without an event sink still keeps the stall memory, so
    ``dev-org needs`` shows the stalls even when no event is written. ``live``
    holds the running attempts the caller read (issue #2682), and the pass's
    clock when a recorded trace is replayed (issue #2515).
    """
    live = live or LiveFacts()
    # Judged at the instant the pass began, never after its slow arming (issue #3992).
    now = live.now or datetime.now(UTC)
    shaped = merge_pass.hold_for_likeness(snapshots, adapter, record)
    # The rules are checked on the queue's own order, so a relief never hides its own stall.
    ordered = relieved(shaped, record or _no_record)
    decision = run_once(ordered)
    reason = ci_hold_text.waiting_text(decision.reason, shaped)
    open_drafts = green_draft.without_released(shaped, decision, _released(live))
    held = green_draft.with_held_deliveries(open_drafts, live.delivery_running)
    still_open = green_draft.without_queued_releases(held, decision, asked=live.delivery_running is not None)
    still_open = green_draft.without_ready_drafts(still_open)
    still_open = held_by_pass(refused_by_pass(armed_by_pass(still_open, decision), decision), decision)
    sink = record or _no_record
    stalls: list[dict[str, object]] = []

    def noting(event: str, payload: dict[str, object]) -> None:
        sink(event, payload)
        if event == "flow.stalled":
            stalls.append(payload)

    answer = watch_pass(still_open, merge_pass.waiting_text(reason, shaped), noting, now, live)
    # each new stall becomes a lesson on the board; best-effort, never fails the pass
    stall_lesson.file_lessons(stalls, adapter, sink)
    return answer


def armed_by_pass(snapshots: Sequence[Mapping[str, object]], decision: object) -> list[Mapping[str, object]]:
    """The snapshots with each PR this pass armed shown armed (issue #3901).

    On 24 Dec the pass armed PR #3894 at 20.19 UTC, and the watch, reading the
    list taken before the pass, named it as green and not armed 14 seconds later.
    """
    armed = {str(number) for number in getattr(decision, "armed_prs", ()) or ()}
    now_armed = {"auto_merge_armed": True, ARMED_NOW: True}
    return [{**snap, **now_armed} if _number(snap) in armed else snap for snap in snapshots]


def refused_by_pass(
    snapshots: Sequence[Mapping[str, object]], decision: object
) -> list[Mapping[str, object]]:
    """The snapshots with each PR whose update on main this pass was refused shown in conflict.

    On 26 Dec main refused to update green PR #4625, and the pass handed it to
    its engine to rebase. GitHub did not call it conflicting, so the watch
    named it as waiting behind a blocker (issue #4562). Only a rebase moves it.
    """
    refused = {str(number) for number in getattr(decision, "refused_prs", ()) or ()}
    return [{**snap, "conflict": True} if _number(snap) in refused else snap for snap in snapshots]


def held_by_pass(snapshots: Sequence[Mapping[str, object]], decision: object) -> list[Mapping[str, object]]:
    """The snapshots with each PR that another one's ``merge:hold-others`` holds back shown held (#6047)."""
    waiting = {str(number) for number in getattr(decision, "held_prs", ()) or ()}
    return [{**snap, "hold": True} if _number(snap) in waiting else snap for snap in snapshots]


def _number(snapshot: Mapping[str, object]) -> str:
    """The snapshot's PR number as text."""
    return str(snapshot.get("number") or snapshot.get("pr") or "")


def relieved(
    snapshots: Sequence[Mapping[str, object]],
    record: Callable[[str, dict[str, object]], None],
    state_path: Path | None = None,
) -> list[dict[str, object]]:
    """The pass's order with each stalled blocker passed over; ``flow.relieved`` once per blocker."""
    path = stall_memory.path(state_path)
    memory = stall_memory.load(path)
    blocking = [b.blocker for b in _blocked_behind(snapshots)]
    shaped, behind = stall_relief.relieve(snapshots, list(memory.values()), blocking)
    fresh = False
    for blocker, greens in behind.items():
        entries = [e for e in memory.values() if e.get("blocked_by") == blocker and e.get("stalled")]
        if all(e.get("relieved") for e in entries):
            continue
        for entry in entries:
            entry["relieved"] = fresh = True
        record("flow.relieved", {"rule": stall_relief.RULE, "blocker": blocker, "passed_over": greens})
    if fresh:
        stall_memory.save(path, memory)
    return shaped


def _no_record(_event: str, _payload: dict[str, object]) -> None:
    """Drop an event when the merge service was given no sink."""
