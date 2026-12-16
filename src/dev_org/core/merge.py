"""Automatic PR merging behind gates, one at a time (t-GH-266).

The merge step is a separate promotion boundary, never the implementer:
the delivery engine opens a PR, and this module decides whether that PR may
be armed for GitHub auto-merge. The decision is deterministic policy, not a
model opinion, and it is the same whether the caller is the CLI, a scheduled
watch, or a test double.

The gates mirror the acceptance criteria:

- a draft or partial PR is never armed;
- a stale partial PR that can be released is tagged and closed on origin, so
  its own issue and the work behind it never stay unpickable (t-GH-488, the
  "The queue cannot deadlock" section of the specification): after a partial
  draft has shown no advancement for the configurable stale bound (t-GH-829),
  its work is preserved under a stable tag and the issue's open-PR claim is
  released (BH3), while a draft still advancing is left for its delivery and a
  ready draft is left for its own un-draft/merge flow (GIT-R20);
- the risk class's required reviews must exist and no blocking review finding
  may be present;
- required checks and strict up-to-date branch protection are relied on, so
  GitHub itself only merges the tested, current head;
- exactly one PR is armed at a time, and the next PR is rebased after a merge
  before it is armed;
- the merge identity is a service identity that is never an implementer.

Shadow mode runs the same decisions for N rounds and logs ``would merge``
without arming anything, so the gates can prove themselves before they are
allowed to act (section 9.2: shadow, then canary). One command turns the
service off; the state is durable, so a restart cannot forget it.

The core owns the decision and the one-at-a-time rhythm. It knows only the
``MergeGateway`` contract; the GitHub implementation (auto-merge through
``gh pr merge --auto --rebase``, branch updates, PR reads) lives in the
gateway layer (ADR-DEV-011/012).
"""

from __future__ import annotations

import fcntl
import inspect
import json
import logging
import os
import re
from collections.abc import Callable, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Literal, Protocol, cast, runtime_checkable

from dev_org.core.ci_rerun import rerun_setup_failure
from dev_org.core.labels import NEEDS_SPLIT_LABEL, PARTIAL_LABEL
from dev_org.policy.engine import MERGE, PolicyEngine, Rule
from dev_org.state import forms

if TYPE_CHECKING:
    from collections.abc import Iterator

_LOG = logging.getLogger(__name__)

#: The service identity that arms auto-merge. It is deliberately not any
#: implementer identity (the delivery uses ``worker-1``).
MERGE_IDENTITY = "promotion-service"

#: Identities that implement deliveries. The merge identity may never be one
#: of these; the service checks this at construction.
IMPLEMENTER_IDENTITIES = frozenset({"worker-1"})

#: Labels that mark a PR as partial work, which must never merge as finished.
PARTIAL_LABELS = frozenset({PARTIAL_LABEL, NEEDS_SPLIT_LABEL})

#: Default shadow rounds before the service may arm anything (HANDOVER §4.3).
DEFAULT_SHADOW_ROUNDS = 3

#: Risk classes, low to high, used for required-review policy and comparisons.
RiskClass = Literal["low", "medium", "high"]
RISK_ORDER: dict[str, int] = {"low": 0, "medium": 1, "high": 2}

#: Every action a merge decision can carry, the repair actions of t-GH-868
#: included, so the decision's literal names every way a pass can end.
DecisionAction = Literal[
    "arm", "would_arm", "wait", "skip", "release", "disabled", "regenerate", "close_removed"
]

#: Labels that mark a change high risk when the risk classifier (t-GH-262) is
#: not available to the caller. This is a fallback for the merge input, not a
#: competing classifier: the caller may supply any decided class.
HIGH_RISK_LABELS = ("identity", "secret", "policy", "migration", "ci", "activation")

#: Where the durable on/off and shadow state lives.
DEFAULT_STATE_PATH = forms.config_dir() / "merge-state.json"


@dataclass(frozen=True)
class MergedPullRequest:
    """Whether a PR the service armed has merged, and its merge commit.

    Read at the adapter edge when a previously armed PR has left the open
    list, so the pass can tell a merge from a closure. ``merged`` is what the
    gateway positively confirms: only that is written down as ``pr.merged``.
    ``merge_commit`` is the merge commit's SHA, for the event the catalogue
    names.
    """

    merged: bool = False
    merge_commit: str = ""


@dataclass(frozen=True)
class MergeStatus:
    """Whether GitHub can still merge one PR, read at the adapter edge.

    ``state`` is GitHub's merge state in lower case (``behind``, ``dirty``,
    ``clean``, ``blocked``, ``unstable``, ``unknown``). ``failed_checks``
    names the required checks whose latest run on the head failed. A PR
    that is behind needs a branch update before GitHub merges it under
    strict protection; a dirty PR or one with a failed required check never
    merges by itself, so the pass must not keep waiting on it.
    """

    state: str = "unknown"
    failed_checks: tuple[str, ...] = ()

    @property
    def behind(self) -> bool:
        """The base moved on: GitHub waits for a branch update."""
        return self.state == "behind"

    @property
    def stuck(self) -> str:
        """Why the PR can never merge as it stands, or empty when it can."""
        if self.state == "dirty":
            return "it has a rebase conflict"
        if self.failed_checks:
            return "required check(s) failed: " + ", ".join(self.failed_checks)
        return ""


@dataclass(frozen=True)
class PullRequest:
    """The PR facts the merge decision needs, shaped at the adapter edge.

    ``required_checks`` and ``strict_up_to_date`` describe the branch
    protection the auto-merge relies on; ``review_*`` describe the
    independent review when one exists. ``risk`` is the class decided by the
    caller's risk classifier (or the label fallback below). ``needs_human``
    stands for the ``needs:human`` label — the operator's way to hold a
    pull request back (GIT-R29) — and holds whatever the labels say.
    ``protected`` says whether the change touches a protected class
    (DEL-R22); such a PR waits for the operator and is never armed here.
    ``updated_at`` is GitHub's last-mutation instant of the PR (any commit on
    the head, an un-draft, a new pick's push, a label change); the stale-draft
    bound measures "no advancement" from it (t-GH-829).
    """

    number: str
    title: str = ""
    branch: str = ""
    author: str = ""
    implementer: str = ""
    draft: bool = False
    partial: bool = False
    protected: bool = False
    updated_at: str = ""

    #: The protected class name the change lands in (DEL-R22), e.g.
    #: ``specification``; ``None`` when the change is not protected. The
    #: operator grants a class autonomous merging through
    #: DEV_ORG_AUTONOMOUS_MERGE, and the gate needs the name to honour it.
    protected_class: str | None = None
    labels: frozenset[str] = frozenset()
    needs_human: bool = False
    risk: str = "low"
    review_present: bool = False
    review_required: bool = False
    approvals: int = 0
    required_reviews: int = 0
    blocking_findings: int = 0
    auto_merge_armed: bool = False
    merged: bool = False
    required_checks: bool = True
    strict_up_to_date: bool = True
    head_sha: str = ""
    main_sha: str = ""

    def __post_init__(self) -> None:
        """Normalise the identifier and labels so callers may pass either form."""
        object.__setattr__(self, "number", str(self.number))
        object.__setattr__(self, "labels", frozenset(str(label) for label in self.labels))
        object.__setattr__(self, "risk", str(self.risk).strip().lower())
        # needs:human is the operator's hand (GIT-R29); it must block a merge
        # whether the caller passed the clipped bool or the label itself.
        object.__setattr__(
            self,
            "needs_human",
            bool(self.needs_human)
            or any(str(label).strip().lower() == "needs:human" for label in self.labels),
        )

    @property
    def is_held(self) -> bool:
        """Whether the operator holds this pull request back with needs:human.

        GIT-R29: dev-org never merges a pull request labelled ``needs:human``.
        This is the operator's way to hold a green pull request back on
        GitHub, and dev-org never takes it off itself.
        """
        return self.needs_human

    @property
    def is_own(self) -> bool:
        """Whether this pull request is one dev-org's own record opened.

        GIT-R22: dev-org merges, one at a time, only a pull request its own
        record opened. An own delivery runs on a ``devorg-`` branch (the
        delivery branch pattern), so a pull request on any other branch is a
        person's and must never be merged by dev-org.
        """
        return _is_own_delivery_branch(self.branch)

    @property
    def is_draft(self) -> bool:
        """Alias used by GitHub's PR shape."""
        return self.draft

    @property
    def is_partial(self) -> bool:
        """Whether this PR carries partial/unfinished work."""
        if self.partial:
            return True
        labels = {label.lower() for label in self.labels}
        if labels & PARTIAL_LABELS:
            return True
        return "partial delivery" in self.title.lower()

    @property
    def risk_class(self) -> str:
        """Alias used by the risk classifier and the PR body."""
        return self.risk

    @property
    def review_exists(self) -> bool:
        """Alias: a review has run when one is present."""
        return self.review_present

    @property
    def review_blocking(self) -> bool:
        """Whether a review has a blocking finding."""
        return self.blocking_findings > 0

    @property
    def is_auto_merge_armed(self) -> bool:
        """Alias used by the GitHub PR shape."""
        return self.auto_merge_armed


@dataclass(frozen=True)
class MergePolicy:
    """The standing mandate for automatic merges.

    ``required_reviews`` is the number of approving reviews each risk class
    needs. ``merge_identity`` is the only actor that may arm auto-merge; it
    must not appear in ``implementers``. ``require_branch_protection`` makes
    the service refuse to arm when the adapter reports that required checks
    are missing; strict up-to-date is no longer required (owner, 14.12).
    """

    required_reviews: Mapping[str, int] = field(default_factory=lambda: {"low": 0, "medium": 0, "high": 1})
    merge_identity: str = MERGE_IDENTITY

    #: Protected class names the automaton may merge on its own (DEL-R22
    #: exemption, 2026-12-12): a protected PR whose class is listed here is
    #: armed like a common PR when every other gate passes. Empty default
    #: keeps the rule's force; DEV_ORG_AUTONOMOUS_MERGE fills it.
    autonomous_classes: frozenset[str] = frozenset()
    implementers: frozenset[str] = IMPLEMENTER_IDENTITIES
    shadow_rounds: int = DEFAULT_SHADOW_ROUNDS
    require_branch_protection: bool = True

    #: How many seconds a draft or partial PR must show no advancement before
    #: the backstop releases it (t-GH-829). The bound names the policy, not an
    #: implementation detail: a partial draft older than this with an
    #: unchanged ``updated_at`` has been abandoned and its issue must become
    #: pickable again; a draft that moved inside the bound is still live and
    #: is left alone. Suggested by the mandate at 24 h; configurable per rig.
    stale_draft_bound_s: int = 24 * 60 * 60

    def required_reviews_for(self, risk: str) -> int:
        """How many approving reviews this risk class requires."""
        return int(self.required_reviews.get(risk, 0))

    def identity_is_separate(self) -> bool:
        """Whether the merge identity is distinct from every implementer."""
        return self.merge_identity not in self.implementers


def autonomous_classes_from_env() -> frozenset[str]:
    """The protected-class names the operator grants autonomous merging.

    Read from the comma-separated ``DEV_ORG_AUTONOMOUS_MERGE`` variable; empty
    or unset keeps DEL-R22's default (every protected class waits for the
    operator). One rig or container can turn a class on and off by changing
    the variable, so the experimental first generation of dev-org can let the
    loop merge specification changes itself and still flip back to manual
    merging of a class at any time (2026-12-12).
    """
    raw = os.environ.get("DEV_ORG_AUTONOMOUS_MERGE", "")
    return frozenset(name.strip().lower() for name in raw.split(",") if name.strip())


def default_merge_policy() -> MergePolicy:
    """The policy a merge service builds when the caller hands none in."""
    return MergePolicy(
        autonomous_classes=autonomous_classes_from_env(),
        stale_draft_bound_s=stale_draft_bound_from_env(),
    )


def stale_draft_bound_from_env() -> int:
    """The stale-draft bound in seconds, from ``DEV_ORG_STALE_DRAFT_AFTER_S``.

    A rig or container can tune how long a partial draft may sit with no
    advancement before the backstop releases it without editing code, the same
    way DEV_ORG_AUTONOMOUS_MERGE tunes the protected classes. Unset or
    unreadable falls back to the standing 24-hour bound; a non-positive value
    is clamped to one second so the meaning "release on the first stale sight"
    is never a zero that accidentally releases a fresh draft.
    """
    raw = os.environ.get("DEV_ORG_STALE_DRAFT_AFTER_S", "")
    if not raw:
        return 24 * 60 * 60
    try:
        value = int(raw)
    except ValueError:
        return 24 * 60 * 60
    return max(1, value)


@dataclass(frozen=True)
class MergeDecision:
    """The outcome of one merge evaluation."""

    #: How this pass answered: the arming/looking/waiting kinds GIT-R26 names,
    #: the release backstop's ``release``, and the two conflict repairs of
    #: t-GH-868 (``regenerate`` and ``close_removed``).
    action: DecisionAction
    reason: str
    pr: str | None = None

    @property
    def armed(self) -> bool:
        """Whether this decision armed auto-merge."""
        return self.action == "arm"

    @property
    def would_merge(self) -> bool:
        """Whether shadow mode would have armed auto-merge."""
        return self.action == "would_arm"

    @property
    def ok(self) -> bool:
        """Whether the PR passed the gates (armed now or in shadow)."""
        return self.action in ("arm", "would_arm")


@dataclass
class MergeState:
    """Durable merge-service state: on/off, shadow progress, and the armed PR."""

    enabled: bool = True
    shadow_rounds: int = DEFAULT_SHADOW_ROUNDS
    rounds_completed: int = 0
    armed_pr: str | None = None
    armed_rule: str = ""
    last_main_sha: str = ""
    last_action: str = ""
    updated_at: str = ""

    #: The PR numbers this service has already released as stale partial
    #: drafts, keyed to the reason they were released (t-GH-829). Durable, so
    #: a restart -- or a pass whose snapshot still carries a just-closed PR --
    #: never releases the same draft twice; each released PR is closed on
    #: origin, so a genuinely new draft for the same issue has a new number
    #: and is never mistaken for a released one.
    released_drafts: dict[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        """Keep the shadow budget sane."""
        self.shadow_rounds = max(0, int(self.shadow_rounds))
        self.rounds_completed = max(0, int(self.rounds_completed))

    def shadow_active(self) -> bool:
        """Whether this run is still in shadow mode."""
        return self.rounds_completed < self.shadow_rounds

    def to_dict(self) -> dict[str, object]:
        """The JSON shape persisted on disk."""
        return {
            "enabled": self.enabled,
            "shadow_rounds": self.shadow_rounds,
            "rounds_completed": self.rounds_completed,
            "armed_pr": self.armed_pr,
            "armed_rule": self.armed_rule,
            "last_main_sha": self.last_main_sha,
            "last_action": self.last_action,
            "updated_at": self.updated_at,
            "released_drafts": self.released_drafts,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, object]) -> MergeState:
        """Read the persisted shape; unknown fields are ignored."""
        return cls(
            enabled=bool(data.get("enabled", True)),
            shadow_rounds=_as_int(data.get("shadow_rounds"), DEFAULT_SHADOW_ROUNDS),
            rounds_completed=_as_int(data.get("rounds_completed"), 0),
            armed_pr=str(data["armed_pr"]) if data.get("armed_pr") else None,
            armed_rule=str(data.get("armed_rule") or ""),
            last_main_sha=str(data.get("last_main_sha") or ""),
            last_action=str(data.get("last_action") or ""),
            updated_at=str(data.get("updated_at") or ""),
            released_drafts=_string_map(data.get("released_drafts")),
        )


class MergeStateStore:
    """Durable JSON state for on/off, shadow rounds, and the armed PR.

    A missing file is the safe default (enabled, shadow). An unreadable or
    corrupt file fails closed: the service is disabled rather than guessing
    whether it may merge.
    """

    def __init__(self, path: str | Path | None = None) -> None:
        """Bind the store to ``path``, ``DEVORG_MERGE_STATE``, or the default."""
        configured = path or os.environ.get("DEVORG_MERGE_STATE") or DEFAULT_STATE_PATH
        self.path = Path(configured)

    def load(self) -> MergeState:
        """Read the state; missing means defaults, corrupt means disabled."""
        try:
            text = self.path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return MergeState()
        except OSError:
            return MergeState(enabled=False, last_action="merge state is unreadable")
        try:
            data = json.loads(text)
        except json.JSONDecodeError:
            return MergeState(enabled=False, last_action="merge state is corrupt")
        if not isinstance(data, dict):
            return MergeState(enabled=False, last_action="merge state is corrupt")
        return MergeState.from_dict(data)

    def save(self, state: MergeState) -> None:
        """Write the state atomically."""
        state.updated_at = datetime.now(UTC).isoformat()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix(self.path.suffix + ".tmp")
        temporary.write_text(json.dumps(state.to_dict(), indent=2, sort_keys=True) + "\n", encoding="utf-8")
        temporary.replace(self.path)

    @contextmanager
    def lock(self) -> Iterator[None]:
        """Serialize merge passes across processes on this host."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        lock_path = self.path.with_suffix(self.path.suffix + ".lock")
        with lock_path.open("w", encoding="utf-8") as handle:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


@runtime_checkable
class MergeGateway(Protocol):
    """The external PR operations the merge decision needs.

    The core depends on this contract, never on GitHub (ADR-DEV-012). The
    gateway service and test doubles implement it; the CLI wires the concrete
    adapter.
    """

    def list_open_prs(self) -> Sequence[Mapping[str, object]]:
        """Return the open PRs as mappings with the merge-relevant fields."""
        ...

    def arm_auto_merge(self, *, pr: str, actor: str, context: Mapping[str, object]) -> None:
        """Arm GitHub auto-merge for one PR (``gh pr merge --auto --rebase``)."""
        ...

    def disarm_auto_merge(self, *, pr: str) -> None:
        """Disarm auto-merge for one PR."""
        ...

    def rebase_pr(self, *, pr: str) -> bool:
        """Rebase one PR's branch on main; False when it cannot be done."""
        ...

    def pr_merged(self, *, pr: str) -> bool:
        """Whether a PR has merged."""
        ...

    def merged_pull_request(self, *, pr: str) -> Mapping[str, object] | MergedPullRequest | None:
        """The merge facts of a previously armed PR, or None when it is not merged.

        Called when a PR the service armed has left the open list, so the pass
        can write one ``pr.merged`` event for a merge -- never for a closure.
        Returns None (or ``merged=False``) when the PR is not known to be
        merged, and the ``merge_commit`` otherwise.
        """
        ...

    def main_head_sha(self) -> str:
        """The current head of the base branch."""
        ...

    def release_partial_pr(self, *, pr: str, branch: str, head_sha: str, issue: str) -> str:
        """Preserve a partial PR's work and release its issue (BH3, BL5).

        A partial or draft PR must not freeze its own issue or the work behind
        it, so the promotion surface tags the PR's head on origin under a
        stable label naming the issue, closes the draft PR, and removes the
        branch's claim. Returns the tag name. The tag is the durable record of
        the preserved work; closing the PR and deleting the branch are what
        make the issue eligible again (its ``has_open_pr``/``has_branch`` claims
        fall away). The gateway is the only layer that touches GitHub; the core
        knows only this contract (ADR-DEV-011/012).
        """
        ...


#: The files a script generates and the command that regenerates them, so a
#: conflict in one can be repaired by taking main's version and running the
#: script again instead of resolving by hand (t-GH-868 AC1). ``spec/README.md``
#: holds the rule counts that ``scripts/spec_pages.py`` rewrites. A file
#: listed here is machine-owned: a person's resolution of it is never needed.
GENERATED_FILES: Mapping[str, str] = {
    "spec/README.md": "python scripts/spec_pages.py --write",
}


@dataclass(frozen=True)
class ConflictKind:
    """How the conflict under test is repaired, decided by :func:`classify_conflict`.

    ``action`` is one of the three behaviours of t-GH-868: ``regenerate`` when
    the conflict is only in files a script generates, ``close_removed`` when it
    touches code main removed or renamed (no hand resolution can save it), and
    ``pass_over`` when it reaches hand-written code -- which is out of scope and
    stays a fresh delivery. ``paths`` names the conflicted files behind the
    decision and ``reason`` is one plain sentence for the trace.
    """

    action: Literal["regenerate", "close_removed", "pass_over"]
    paths: tuple[str, ...] = ()
    reason: str = ""


def classify_conflict(
    *,
    conflicting: tuple[str, ...],
    generated: tuple[str, ...] = (),
    removed: tuple[str, ...] = (),
) -> ConflictKind:
    """Decide how a conflicted pull request is repaired from its conflicted paths.

    The repair is deterministic policy, not a model opinion (t-GH-868). A
    conflict that reaches hand-written code is never resolved by dev-org: it
    stays a fresh delivery (the ``pass_over`` off-scope rule). When nothing
    hand-written conflicts, a conflict touching code main removed or renamed is
    closed under a partial tag -- no resolution can save it -- and a conflict
    only in files a script generates is repaired by running the script again.
    ``conflicting`` is every path the rebase could not merge (the other three
    names are overlapping views of it), ``generated`` the subset that a script
    generates, ``removed`` the subset that main no longer carries.
    """
    handed = tuple(path for path in conflicting if path not in generated)
    if any(path not in removed for path in handed):
        return ConflictKind(
            "pass_over",
            paths=conflicting,
            reason="a conflict that reaches hand-written code stays a fresh delivery",
        )
    if removed:
        return ConflictKind(
            "close_removed",
            paths=removed,
            reason=(
                "a conflict touching code main removed cannot be resolved; "
                "the PR is closed and the work tagged"
            ),
        )
    if generated:
        return ConflictKind(
            "regenerate",
            paths=generated,
            reason="the conflict is only in files a script generates, which are regenerated from main",
        )
    return ConflictKind(
        "pass_over",
        paths=conflicting,
        reason="a conflict whose paths cannot be classified is passed over for a person",
    )


#: The conflict actions of t-GH-868 that the core may hand a capable gateway.
#: A ``regenerate`` action repairs the branch on origin; a ``close_removed``
#: action preserves the head and releases the issue. A gateway without these
#: leaves every conflicted PR for a person, exactly as the loop did before.
_CONFLICT_ACTIONS = frozenset({"regenerate", "close_removed"})


@runtime_checkable
class ConflictResolutionGateway(Protocol):
    """What resolving a merge-conflicted own PR needs from the gateway (t-GH-868).

    Separate from ``MergeGateway``: resolving a conflict is a different mandate
    from arming a merge. The gateway owns the git and GitHub work -- reading
    which paths conflict, running a regenerating script against a real checkout,
    tagging a preserved head and closing a PR. The core decides only the kind of
    repair (:func:`classify_conflict`) from the facts the gateway reports, so
    it knows the contract, never how the adapter works (ADR-DEV-011/012).
    """

    def pr_conflict(self, *, pr: str) -> Mapping[str, object] | None:
        """The conflicted paths of a dirty PR, or None when unreadable.

        The ``conflicting`` view is every path that could conflict, ``generated``
        the subset a script generates and ``removed`` the subset main no longer
        carries, so the core can decide the repair.
        """
        ...

    def regenerate_conflict_pr(
        self, *, pr: str, branch: str, paths: tuple[str, ...], commands: tuple[str, ...]
    ) -> tuple[str, ...]:
        """Take main's version of the generated paths, rerun their scripts, push.

        Returns the regenerated paths the trace can name.
        """
        ...

    def close_removed_code_pr(
        self, *, pr: str, branch: str, head_sha: str, issue: str, removed: tuple[str, ...]
    ) -> str:
        """Preserve the head under a partial tag, comment, close, and release.

        Returns the tag name.
        """
        ...


def _conflict_commands(paths: tuple[str, ...]) -> tuple[str, ...]:
    """The distinct regenerating command for each generated path, in order."""
    seen: list[str] = []
    for path in paths:
        command = GENERATED_FILES.get(path)
        if command and command not in seen:
            seen.append(command)
    return tuple(seen)


def _conflict_facts(facts: Mapping[str, object]) -> dict[str, tuple[str, ...]]:
    """Shape a gateway's conflict report into the classifier's three path views.

    The gateway reports the conflicted paths plus, where it can tell, the subset
    a script generates and the subset main removed or renamed. A view that is
    absent or unreadable reads empty, so the classifier judges only what the
    gateway knew (the ``conflicting`` view always carries every conflicted path).
    """
    return {
        name: tuple(str(path) for path in _as_sequence(facts.get(name)) if str(path))
        for name in ("conflicting", "generated", "removed")
    }


def make_merge_policy() -> PolicyEngine:
    """The policy for the promotion service's merge action.

    Only the ``promotion`` role may merge, and only with the three gate facts
    present in the evaluation context. The worker profile has no merge rule,
    so the policy engine denies an implementer by default.
    """
    return PolicyEngine(
        version="1.0",
        rules=[
            Rule(
                MERGE,
                "allow",
                roles=frozenset({"promotion"}),
                requires=frozenset({"not_partial", "risk_satisfied", "review_satisfied"}),
                reason="automatic merge behind gates is in the standing mandate",
            )
        ],
    )


def review_summary(reviews: Sequence[Mapping[str, object]]) -> tuple[bool, int, int]:
    """Summarise reviews as ``(present, approvals, blocking_findings)``.

    A ``CHANGES_REQUESTED`` review is a blocking finding. A review record may
    also carry an explicit ``blocking`` flag from a future review mechanism.
    """
    present = False
    approvals = 0
    blocking = 0
    for review in reviews:
        state = str(review.get("state") or "").upper()
        if state in {"APPROVED", "CHANGES_REQUESTED", "COMMENTED", "DISMISSED"}:
            present = True
        if state == "APPROVED":
            approvals += 1
        if state == "CHANGES_REQUESTED" or bool(review.get("blocking")):
            blocking += 1
    return present, approvals, blocking


def risk_from_labels(labels: Sequence[str]) -> RiskClass:
    """A conservative fallback risk class from labels alone.

    The real classifier (t-GH-262) reads paths and labels; this fallback lets
    the merge service stay safe when that module is not wired. Explicit
    ``risk:high``/``risk:medium``/``risk:low`` labels win, then the high-risk
    area labels.
    """
    lowered = [str(label).lower() for label in labels]
    for wanted in ("high", "medium", "low"):
        if any(f"risk:{wanted}" in label or f"risk={wanted}" in label for label in lowered):
            return wanted
    if any(token in label for label in lowered for token in HIGH_RISK_LABELS):
        return "high"
    return "low"


def risk_from_declaration(*texts: str) -> RiskClass | None:
    """Read a ``Risk class: HIGH`` declaration from PR/issue text, if any."""
    for text in texts:
        match = re.search(r"risk(?:\s+class)?\s*[:\-]?\s*\**\s*(low|medium|high)\b", text, re.IGNORECASE)
        if match:
            return match.group(1).lower()  # type: ignore[return-value]
    return None


def higher_risk(first: str, second: str) -> RiskClass:
    """The higher of two risk classes, defaulting unknown values to low."""
    left = first if first in ("low", "medium", "high") else "low"
    right = second if second in ("low", "medium", "high") else "low"
    chosen = left if RISK_ORDER[left] >= RISK_ORDER[right] else right
    result: RiskClass = cast("RiskClass", chosen)
    return result


def pull_request_from_mapping(data: Mapping[str, object]) -> PullRequest:
    """Shape an adapter/test mapping into the merge decision's PR value."""
    labels = tuple(_label_name(label) for label in _as_sequence(data.get("labels")))
    return PullRequest(
        number=str(data.get("number") or data.get("pr") or ""),
        title=str(data.get("title") or ""),
        branch=str(data.get("branch") or data.get("headRefName") or ""),
        author=str(data.get("author") or data.get("author_login") or ""),
        implementer=str(data.get("implementer") or ""),
        draft=bool(data.get("draft") or data.get("isDraft") or data.get("is_draft")),
        partial=bool(data.get("partial") or data.get("is_partial")),
        protected=bool(data.get("protected") or data.get("is_protected")),
        protected_class=cast("str | None", data.get("protected_class") or data.get("protected_class_name")),
        labels=frozenset(labels),
        needs_human=bool(data.get("needs_human") or data.get("is_held")),
        risk=str(data.get("risk") or data.get("risk_class") or "low"),
        review_present=bool(data.get("review_present") or data.get("review_exists") or data.get("review")),
        review_required=bool(data.get("review_required")),
        approvals=_as_int(data.get("approvals"), 0),
        required_reviews=_as_int(data.get("required_reviews"), 0),
        blocking_findings=_as_int(data.get("blocking_findings", data.get("blocking_reviews")), 0),
        auto_merge_armed=bool(
            data.get("auto_merge_armed") or data.get("is_auto_merge_armed") or data.get("auto_merge")
        ),
        merged=bool(data.get("merged")),
        required_checks=bool(data.get("required_checks", True)),
        strict_up_to_date=bool(data.get("strict_up_to_date", True)),
        head_sha=str(data.get("head_sha") or data.get("headRefOid") or ""),
        main_sha=str(data.get("main_sha") or ""),
        updated_at=_updated_at_from(data),
    )


class MergeService:
    """Decide and arm automatic PR merges, one at a time."""

    def __init__(  # noqa: PLR0913 - the gateway, policy, state, store, event sink, and shadow override
        self,
        *,
        gateway: MergeGateway,
        policy: MergePolicy | None = None,
        state: MergeState | None = None,
        store: MergeStateStore | None = None,
        on_event: Callable[[str, dict[str, object]], None] | None = None,
        shadow_rounds: int | None = None,
        now: Callable[[], datetime] | None = None,
    ) -> None:
        """Bind the service to its gateway, policy, and durable state.

        ``state`` is used when given (tests); ``store`` persists it between
        runs. ``shadow_rounds`` overrides the state's shadow budget for this
        service, which is how a caller starts a measured shadow period.
        ``now`` is the clock the stale-draft bound measures against; it
        defaults to the wall clock and a test pins it to prove an output
        without waiting the bound out.
        """
        self.gateway = gateway
        self.policy = policy or default_merge_policy()
        if not self.policy.identity_is_separate():
            msg = (
                f"merge identity {self.policy.merge_identity!r} is also an implementer; "
                "the merge identity must be separate"
            )
            raise ValueError(msg)
        self.store = store
        self.state = state or (store.load() if store is not None else MergeState())
        if shadow_rounds is not None:
            self.state.shadow_rounds = max(0, int(shadow_rounds))
        self.on_event = on_event
        self._now_fn = now or (lambda: datetime.now(UTC))

    # -- the decision -------------------------------------------------------

    def evaluate(self, raw: PullRequest | Mapping[str, object]) -> MergeDecision:  # noqa: C901, PLR0911, PLR0912 - the gates are a flat checklist
        """Decide one PR against every gate; never performs an action."""
        pr = _coerce_pr(raw)
        if not self.state.enabled:
            return MergeDecision("disabled", "automatic merging is switched off", pr.number)
        if pr.merged:
            return MergeDecision("skip", "the PR is already merged", pr.number)
        if pr.auto_merge_armed:
            return MergeDecision("wait", "auto-merge is already armed", pr.number)
        # A draft or partial PR is never armed, but it must not freeze its own
        # issue either (t-GH-488, BH3). Whether it is released (tag + close) or
        # merely skipped is decided in one helper so this gate stays a flat
        # checklist and the release policy has one home.
        if pr.draft or pr.is_partial:
            return self._partial_release_decision(pr)
        # GIT-R29: the operator holds a green PR back with the needs:human
        # label; dev-org never merges it and never takes the label off itself.
        if pr.is_held:
            return MergeDecision(
                "skip",
                "a PR the operator holds back with needs:human is never armed",
                pr.number,
            )
        # GIT-R22: dev-org merges only a PR its own record opened. A delivery
        # runs on a devorg- branch; a PR on any other branch is a person's and
        # must never be merged under dev-org's identity.
        if not pr.is_own:
            return MergeDecision(
                "skip",
                "a PR on a branch dev-org did not open is never merged",
                pr.number,
            )
        # DEL-R22: a change that touches a protected class waits for the
        # operator. It is never armed automatically; only the operator's
        # ``dev-org approve`` (or a merge by hand) releases it. This is the
        # loop's own-protected rule (t-GH-462). The operator may grant a
        # class autonomous merging through DEV_ORG_AUTONOMOUS_MERGE, so the
        # first-generation dev-org can merge specification changes itself
        # and flip back to manual per class at will (2026-12-12); a
        # protected PR without a class name falls back to the generic
        # ``protected`` class, which is granted as ``protected``.
        if pr.protected:
            protected_class = pr.protected_class or "protected"
            if protected_class not in self.policy.autonomous_classes:
                return MergeDecision(
                    "skip",
                    "a PR that changes a protected class waits for the operator and is never armed",
                    pr.number,
                )
        # Required checks must be configured on main, so a red pull request
        # is never merged. The "up to date with main" rule is not required:
        # the owner turned it off on 14.12 so green pull requests merge one
        # after another without being rebased and tested again in turn. The
        # tests on main catch a combination that breaks.
        if self.policy.require_branch_protection and not pr.required_checks:
            return MergeDecision(
                "skip",
                "required checks are not configured as branch protection on main",
                pr.number,
            )
        if pr.risk not in RISK_ORDER:
            return MergeDecision("skip", f"unknown risk class {pr.risk!r}", pr.number)
        if self.policy.merge_identity in {pr.author, pr.implementer}:
            return MergeDecision(
                "skip",
                "the merge identity may not merge a PR it implemented",
                pr.number,
            )
        required = max(
            self.policy.required_reviews_for(pr.risk),
            pr.required_reviews,
            1 if pr.review_required else 0,
        )
        review_present = pr.review_present or pr.approvals > 0 or pr.blocking_findings > 0
        if required and not review_present:
            return MergeDecision(
                "skip",
                f"risk class {pr.risk} requires {required} review(s), and no review exists",
                pr.number,
            )
        if pr.approvals < required:
            return MergeDecision(
                "skip",
                f"risk class {pr.risk} requires {required} approval(s), has {pr.approvals}",
                pr.number,
            )
        if review_present and pr.blocking_findings:
            return MergeDecision(
                "skip",
                f"review has {pr.blocking_findings} blocking finding(s)",
                pr.number,
            )
        return MergeDecision(
            "arm",
            f"risk {pr.risk}, required reviews satisfied, no blocking review finding",
            pr.number,
        )

    # -- the one-at-a-time pass --------------------------------------------

    def run_once(self, prs: Sequence[PullRequest | Mapping[str, object]] | None = None) -> MergeDecision:
        """Run one merge pass and return what it did.

        The pass is serialized across processes by the state lock. It never
        arms a second PR while one is already armed, and after a merge it
        rebases the next PR before arming it (issue 13).
        """
        if self.store is None:
            return self._run_once(prs)
        with self.store.lock():
            self.state = self.store.load()
            decision = self._run_once(prs)
            self.store.save(self.state)
            return decision

    def _run_once(  # noqa: C901, PLR0911, PLR0912 - the one-at-a-time state machine is a flat checklist
        self, prs: Sequence[PullRequest | Mapping[str, object]] | None
    ) -> MergeDecision:
        """The serialized body of one pass."""
        if not self.state.enabled:
            return MergeDecision("disabled", "automatic merging is switched off")
        raw_prs = list(prs) if prs is not None else list(self._list_open_prs())
        open_prs = [_coerce_pr(raw) for raw in raw_prs]
        open_prs = [pr for pr in open_prs if not pr.merged]

        main_sha = self._main_sha(open_prs)
        merged_since = False

        # A PR armed by an earlier pass is the one in flight. Never arm a
        # second one while it is still open.
        waiting, stuck, merged_since = self._tend_in_flight(open_prs)
        if waiting is not None:
            return waiting

        if main_sha and self.state.last_main_sha and main_sha != self.state.last_main_sha:
            merged_since = True

        decisions = [(pr, self.evaluate(pr)) for pr in open_prs]

        # A draft or partial delivery is not a merge candidate, but it must not
        # freeze its own issue: the release decision (BH3, BL5) tags the work on
        # origin, closes the draft PR, and removes the branch claim so the issue
        # is eligible again. A release is performed before any arming, and one
        # release per pass keeps promotion one action at a time.
        # A release that fails (a 403 on a tag whose commit changes a workflow,
        # 12.12) is recorded and passed over: it must never keep the next
        # release, or the arming below, from happening on every later pass.
        for pr, decision in decisions:
            if decision.action != "release":
                continue
            released = self._perform_release(pr, decision)
            if released.action == "release":
                return released

        # A conflicted own PR is not armed either, but it need not be left for a
        # person either (t-GH-868): the pass classifies each dirty PR's conflict
        # and, when a capable gateway can repair it, repairs one per pass before
        # any candidate is armed -- regenerating a conflict that is only in files
        # a script generates, or closing under a partial tag one that touches
        # code main removed. A repair that fails is recorded and passed over, so
        # it never holds the next repair or the arming below on every later pass.
        for pr, decision in decisions:
            repair = self._tend_conflict(pr, decision)
            if repair is not None and repair.action != "skip":
                return repair

        # A candidate whose branch update is refused (GitHub refuses the app's
        # update of a branch that changes a workflow file, PR #735 on 12.12)
        # is passed over for this pass, so it never holds every PR behind it.
        refused: set[str] = set()
        while True:
            candidate, passed_over, behind = self._pick_candidate(decisions, stuck | refused)
            if candidate is None:
                return self._no_candidate(decisions, stuck, passed_over, refused)
            pr, decision = candidate
            if self.state.shadow_active():
                return self._shadow_round(pr, decision)
            if not (merged_since or behind) or self._rebase(pr):
                break
            message = f"PR #{pr.number} could not be updated on main; passed over for the next PR"
            self.state.last_action = message
            self._record("merge.rebase_blocked", {"pr": pr.number}, message)
            refused.add(pr.number)

        context = {
            "not_partial": not (pr.draft or pr.is_partial),
            "risk_satisfied": True,
            "review_satisfied": True,
        }
        self._arm(pr, context)
        self.state.armed_pr = pr.number
        self.state.armed_rule = self._merge_rule(pr)
        self.state.last_main_sha = main_sha or self.state.last_main_sha
        message = f"armed auto-merge for PR #{pr.number}: {decision.reason}"
        if refused:
            message += "; could not update " + ", ".join(f"#{number}" for number in sorted(refused))
        self.state.last_action = message
        self._record(
            "merge.armed",
            {"pr": pr.number, "risk": pr.risk, "reason": decision.reason},
            message,
        )
        return MergeDecision("arm", message, pr.number)

    def _no_candidate(
        self,
        decisions: Sequence[tuple[PullRequest, MergeDecision]],
        stuck: set[str],
        passed_over: list[str],
        refused: set[str],
    ) -> MergeDecision:
        """The pass's answer when no PR is left to arm."""
        if refused:
            reason = "no merge: could not update " + ", ".join(f"#{number}" for number in sorted(refused))
            self.state.last_action = reason
            return MergeDecision("skip", reason)
        if stuck and not passed_over:
            # This pass disarmed a stuck PR; say so rather than a gate reason.
            return MergeDecision("skip", self.state.last_action)
        if passed_over:
            reason = "no mergeable PR; passed over " + "; ".join(passed_over)
        else:
            reason = decisions[0][1].reason if decisions else "no open PR"
        self.state.last_action = f"no merge: {reason}"
        return MergeDecision("skip", reason)

    def _shadow_round(self, pr: PullRequest, decision: MergeDecision) -> MergeDecision:
        """Count one shadow round: say what would be merged, and merge nothing."""
        self.state.rounds_completed += 1
        message = (
            f"would merge PR #{pr.number} "
            f"(shadow round {self.state.rounds_completed}/{self.state.shadow_rounds}: "
            f"{decision.reason})"
        )
        self.state.last_action = message
        self._record("merge.would_merge", {"pr": pr.number, "reason": decision.reason}, message)
        return MergeDecision("would_arm", message, pr.number)

    # -- on/off -------------------------------------------------------------

    def disable(self, *, disarm: bool = True) -> list[str]:
        """Switch the service off and, by default, disarm live auto-merges.

        Returns the PRs that were disarmed. The state is saved so a restart
        cannot re-arm until the service is explicitly switched on.
        """
        self.state.enabled = False
        self.state.armed_pr = None
        disarmed: list[str] = []
        if disarm:
            for raw in self._list_open_prs():
                pr = _coerce_pr(raw)
                if pr.auto_merge_armed:
                    self._call_gateway("disarm_auto_merge", pr=pr.number)
                    disarmed.append(pr.number)
        self.state.last_action = "automatic merging switched off"
        self._save()
        self._record("merge.disabled", {"disarmed": disarmed}, "automatic merging switched off")
        return disarmed

    def enable(self, *, shadow_rounds: int | None = None) -> None:
        """Switch the service on; optionally start a fresh shadow budget."""
        self.state.enabled = True
        if shadow_rounds is not None:
            self.state.shadow_rounds = max(0, int(shadow_rounds))
            self.state.rounds_completed = 0
        self.state.last_action = "automatic merging switched on"
        self._save()
        self._record("merge.enabled", {}, "automatic merging switched on")

    # -- gateway helpers ----------------------------------------------------

    def _list_open_prs(self) -> Sequence[Mapping[str, object]]:
        """Read open PRs through whichever contract name the gateway exposes."""
        for name in ("list_open_prs", "open_pull_requests", "pull_requests"):
            method = getattr(self.gateway, name, None)
            if callable(method):
                result = method()
                return result if isinstance(result, Sequence) else []
        return []

    def _arm(self, pr: PullRequest, context: Mapping[str, object]) -> None:
        """Arm auto-merge with the service identity and the gate context."""
        self._call_gateway(
            "arm_auto_merge",
            pr=pr.number,
            actor=self.policy.merge_identity,
            context=context,
        )

    def _rebase(self, pr: PullRequest) -> bool:
        """Rebase the next PR; a missing optional method means nothing to do."""
        for name in ("rebase_pr", "rebase_pull_request", "update_branch"):
            method = getattr(self.gateway, name, None)
            if callable(method):
                return bool(method(pr=pr.number))
        return True  # the gateway has no rebase operation; strict checks still apply

    def _tend_in_flight(self, open_prs: Sequence[PullRequest]) -> tuple[MergeDecision | None, set[str], bool]:
        """Keep the armed PR moving, or clear it when it can never merge.

        Returns the pass's wait decision (None when no PR is in flight), the
        PRs this pass disarmed as stuck, and whether the previously armed PR
        merged since the last pass. An armed PR with a conflict or a failed
        required check is disarmed so it cannot hold the queue forever, and
        one that fell behind main is updated, because GitHub's auto-merge
        under strict protection waits for an update nobody else makes.
        """
        stuck: set[str] = set()
        merged_since = False
        if self.state.armed_pr:
            previous = next((pr for pr in open_prs if pr.number == self.state.armed_pr), None)
            if previous is None:
                merged_since = self._tend_ended(self.state.armed_pr)
            elif previous.auto_merge_armed:
                waiting = self._tend_armed(previous)
                if waiting is not None:
                    return waiting, stuck, merged_since
                stuck.add(previous.number)
            # Otherwise it is open but disarmed elsewhere; it may be evaluated
            # again below like any other candidate.
            self.state.armed_pr = None
        for armed_pr in [pr for pr in open_prs if pr.auto_merge_armed and pr.number not in stuck]:
            waiting = self._tend_armed(armed_pr)
            if waiting is not None:
                self.state.armed_pr = armed_pr.number
                return waiting, stuck, merged_since
            stuck.add(armed_pr.number)
        return None, stuck, merged_since

    def _pick_candidate(
        self, decisions: Sequence[tuple[PullRequest, MergeDecision]], stuck: set[str]
    ) -> tuple[tuple[PullRequest, MergeDecision] | None, list[str], bool]:
        """The first PR that passes the gates and GitHub could still merge.

        A candidate with a conflict or a failed required check is passed over,
        so one red PR first in the list does not starve the rest. Returns the
        candidate, what was passed over and why, and whether the candidate is
        behind main and must be updated before it is armed.
        """
        passed_over: list[str] = []
        for pr, decision in decisions:
            if not decision.ok or pr.number in stuck:
                continue
            status = self._merge_status(pr)
            if status is not None and status.stuck:
                passed_over.append(f"#{pr.number} ({status.stuck})")
                continue
            return (pr, decision), passed_over, bool(status is not None and status.behind)
        return None, passed_over, False

    def _merge_status(self, pr: PullRequest) -> MergeStatus | None:
        """GitHub's view of whether one PR can merge, or None when unreadable.

        A gateway without the operation, or a read that fails, gives None:
        the pass then behaves as before and relies on GitHub's own gate.
        """
        method = getattr(self.gateway, "pr_merge_status", None)
        if not callable(method):
            return None
        try:
            raw = method(pr=pr.number)
        except Exception as error:  # noqa: BLE001 - an unreadable status must not stop the pass
            _LOG.warning("merge status of PR #%s unreadable: %s", pr.number, error)
            return None
        if isinstance(raw, Mapping):
            failed = tuple(str(name) for name in cast("Sequence[object]", raw.get("failed_checks") or ()))
            raw = MergeStatus(state=str(raw.get("state") or "unknown").lower(), failed_checks=failed)
        if not isinstance(raw, MergeStatus):
            return None
        rerun = raw.failed_checks and rerun_setup_failure(self.gateway, pr=pr.number, record=self._record)
        return MergeStatus(state=raw.state) if rerun else raw  # a setup failure is rerun once (issue #1076)

    def _tend_armed(self, pr: PullRequest) -> MergeDecision | None:
        """Keep an armed PR moving; None when it was disarmed as stuck.

        A behind PR is updated on main (GitHub's auto-merge waits for that
        under strict protection and never does it itself). A PR with a
        conflict or a failed required check is disarmed and recorded, so the
        next candidate gets its turn instead of the queue waiting forever.
        """
        status = self._merge_status(pr)
        if status is not None and status.stuck:
            self._call_gateway("disarm_auto_merge", pr=pr.number)
            message = f"disarmed PR #{pr.number}: {status.stuck}; the next PR gets its turn"
            self.state.last_action = message
            self._record("merge.disarmed", {"pr": pr.number, "reason": status.stuck}, message)
            return None
        if status is not None and status.behind:
            updated = self._rebase(pr)
            message = (
                f"PR #{pr.number} fell behind main; updated it and waiting for its checks"
                if updated
                else f"PR #{pr.number} fell behind main and could not be updated"
            )
            if not updated:
                self._call_gateway("disarm_auto_merge", pr=pr.number)
                self.state.last_action = message
                self._record("merge.disarmed", {"pr": pr.number, "reason": "behind, update refused"}, message)
                return None
            self.state.last_action = message
            self._record("merge.updated", {"pr": pr.number}, message)
            return MergeDecision("wait", message, pr.number)
        return MergeDecision(
            "wait",
            f"PR #{pr.number} is merging; one PR at a time",
            pr.number,
        )

    def _pr_merged(self, pr: str) -> bool:
        """Whether a previously armed PR merged; unknown means assume it did."""
        for name in ("pr_merged", "pull_request_merged", "is_merged"):
            method = getattr(self.gateway, name, None)
            if callable(method):
                return bool(method(pr=pr))
        return True

    def _tend_ended(self, pr: str) -> bool:
        """Clear a gone armed PR and, when it merged, write the one ``pr.merged``.

        A previously armed PR that has left the open list ended in one of two
        ways: it merged, or it was closed without merging. Only a positively
        confirmed merge is written down -- as exactly one ``pr.merged`` event
        carrying the merge commit, the actor and the rule the catalogue names.
        Returns whether the PR merged (so the caller knows the next candidate
        must be rebased on the new main). The armed PR is cleared either way,
        so the next pass never rewrites the same merge.
        """
        merged = self._merged_facts(pr).merged
        if merged:
            self._record_self_merged(pr)
        return merged

    def _merged_facts(self, pr: str) -> MergedPullRequest:
        """The adapter's word on a gone armed PR; unmerged unless confirmed."""
        method = getattr(self.gateway, "merged_pull_request", None)
        if not callable(method):
            return MergedPullRequest(merged=self._pr_merged(pr))
        try:
            raw = method(pr=pr)
        except Exception as error:  # noqa: BLE001 - an unreadable PR must not stop the pass
            _LOG.warning("merge facts of PR #%s unreadable: %s", pr, error)
            return MergedPullRequest(merged=self._pr_merged(pr))
        if isinstance(raw, MergedPullRequest):
            return raw
        if isinstance(raw, Mapping):
            return MergedPullRequest(
                merged=bool(raw.get("merged")),
                merge_commit=str(raw.get("merge_commit") or ""),
            )
        return MergedPullRequest(merged=self._pr_merged(pr))

    def _record_self_merged(self, pr: str) -> None:
        """Write the one ``pr.merged`` event for a PR the service armed.

        The payload carries the four facts the catalogue names for a merge:
        the pull request, the merge commit, who merged it (dev-org, since the
        loop armed the auto-merge) and the rule that armed it. ``rule`` falls
        back to the standing green rule when a pass ended without recording
        one.
        """
        merge_commit = self._merge_commit(pr)
        rule = self.state.armed_rule or "green_complete_unprotected"
        message = f"PR #{pr} merged by dev-org"
        self.state.last_action = message
        self._record(
            "pr.merged",
            {"pr": pr, "merge_commit": merge_commit, "by": "dev-org", "rule": rule},
            message,
        )

    def _merge_commit(self, pr: str) -> str:
        """The merge commit SHA of a merged PR the service had armed."""
        facts = self._merged_facts(pr)
        if facts.merged:
            return facts.merge_commit
        return ""

    def _merge_rule(self, pr: PullRequest) -> str:
        """The ``pr.merged`` rule that a PR armed by this pass will carry.

        A loop-armed PR is dev-org's own merge of a green, complete change:
        the ``green_complete_unprotected`` rule. A protected class that the
        operator granted autonomous merging is treated as approved by the
        operator and carries the ``operator_approved`` rule.
        """
        if pr.protected:
            return "operator_approved"
        return "green_complete_unprotected"

    def _main_sha(self, prs: Sequence[PullRequest]) -> str:
        """The base head, from a PR snapshot or the gateway when available."""
        for pr in prs:
            if pr.main_sha:
                return pr.main_sha
        method = getattr(self.gateway, "main_head_sha", None)
        if callable(method):
            return str(method())
        return ""

    @property
    def _can_release_partial(self) -> bool:
        """Whether the gateway can preserve and release a partial delivery (BH3).

        The release of a partial PR is an external side effect (a tag, a closed
        draft, a removed branch claim), so it is possible only when the gateway
        exposes ``release_partial_pr``. A gateway without it cannot release, and
        the decision stays a skip rather than pretending to act (ADR-DEV-012).
        """
        return callable(getattr(self.gateway, "release_partial_pr", None))

    def _partial_release_decision(self, pr: PullRequest) -> MergeDecision:
        """Decide whether a draft or partial PR is released or just left alone.

        A draft or partial PR is never armed, but a *stale partial* must not
        freeze its own issue (t-GH-488 + t-GH-829): when it is a delivery
        dev-org opened, the gateway can release it, the work is genuinely
        partial, and it has shown no advancement for the stale bound, the
        decision is to tag its work on origin, close the draft PR, and take
        the branch claim off the issue, so the issue becomes eligible again
        and the next pick builds on the tagged work.

        A draft or partial that is still moving is never released: an own
        partial whose ``updated_at`` is inside the bound (its branch moved, or
        the issue was re-picked, or an un-draft happened) is left for its
        delivery, and a ready draft that is not partial is left for its own
        un-draft/merge flow, never taken by the backstop (GIT-R20). A PR this
        service already released in a prior pass is skipped so the release is
        idempotent across a restart. A person's draft (or one the gateway
        cannot release) is simply not mergeable and is skipped; the release is
        never dev-org's to take.
        """
        if pr.is_own and self._can_release_partial:
            if pr.number in self.state.released_drafts:
                return MergeDecision(
                    "skip",
                    "this partial draft was already released in an earlier pass",
                    pr.number,
                )
            if not pr.is_partial:
                return MergeDecision(
                    "skip",
                    "a ready draft waits for its own un-draft/merge flow and is never released",
                    pr.number,
                )
            if not self._is_stale_for_release(pr):
                return MergeDecision(
                    "skip",
                    "the draft advanced inside the stale bound and is left for its delivery",
                    pr.number,
                )
            return MergeDecision(
                "release",
                "a stale partial PR is never armed; its work is tagged and the issue released for a re-pick",
                pr.number,
            )
        return MergeDecision("skip", "a draft or partial PR is never armed", pr.number)

    def _is_stale_for_release(self, pr: PullRequest) -> bool:
        """Whether a partial draft has shown no advancement for the stale bound.

        "No advancement" is measured from the PR's ``updated_at`` (t-GH-829):
        that instant moves on every commit to the head, an un-draft, and a
        fresh pick's push, so an ``updated_at`` older than the bound means
        nothing has advanced it for that long. An unknown or unreadable
        ``updated_at`` is treated as not stale, so a caller that cannot answer
        staleness never releases a live draft on a guess.
        """
        if not pr.updated_at:
            return False
        try:
            updated = datetime.fromisoformat(pr.updated_at)
        except TypeError, ValueError:
            return False
        if updated.tzinfo is None:
            updated = updated.replace(tzinfo=UTC)
        return (self._now_fn() - updated) >= timedelta(seconds=self.policy.stale_draft_bound_s)

    def _perform_release(self, pr: PullRequest, decision: MergeDecision) -> MergeDecision:
        """Tag a partial PR's work on origin, close its draft, and release the issue.

        The promotion surface performs exactly one release per pass, using only
        the ``release_partial_pr`` contract. The tag name the gateway returns and
        the closure are recorded to the event sink and the service state, so the
        operator's report names the tag and the release (BL5, BH3). An issue
        number is read from the delivery branch, so the record points at the
        issue the released PR belonged to.
        """
        if not self._can_release_partial:
            return MergeDecision("skip", decision.reason, pr.number)
        issue = _issue_number_from_branch(pr.branch)
        try:
            tag = self._call_gateway(
                "release_partial_pr",
                pr=pr.number,
                branch=pr.branch,
                head_sha=pr.head_sha,
                issue=issue,
            )
        except Exception as error:  # noqa: BLE001 - a failed release is recorded, the pass still ends
            message = f"partial PR #{pr.number} could not be released: {error}"
            self.state.last_action = message
            self._record("merge.release_failed", {"pr": pr.number}, message)
            return MergeDecision("skip", message, pr.number)
        tag_name = str(tag or "")
        self.state.released_drafts[pr.number] = tag_name or "released"
        self._save()
        message = (
            f"released stale partial PR #{pr.number} for issue #{issue}: work tagged as "
            f"{tag_name or '<no tag>'} and the draft closed; the issue is eligible again"
        )
        self.state.last_action = message
        self._record(
            "merge.released",
            {"pr": pr.number, "branch": pr.branch, "issue": issue, "tag": tag_name},
            message,
        )
        return MergeDecision("release", message, pr.number)

    @property
    def _can_resolve_conflict(self) -> bool:
        """Whether the gateway can classify and repair a merge-conflicted PR.

        Resolving a conflict is git and GitHub work, so it is possible only when
        the gateway exposes the ``ConflictResolutionGateway`` surface. A gateway
        without it cannot repair a conflict, and every conflicted PR is passed
        over for a person, exactly as the loop did before (ADR-DEV-012).
        """
        return isinstance(self.gateway, ConflictResolutionGateway)

    def _tend_conflict(self, pr: PullRequest, _decision: MergeDecision) -> MergeDecision | None:
        """Repair one conflicted own PR, or None when there is nothing to repair.

        Only a dirty (rebase-conflicted) PR that is dev-org's own delivery can
        be repaired, and only a ready (non-partial) PR is considered -- a draft
        or partial PR's staleness is the release backstop's business, not this.
        Returns None when the PR is not a repair candidate, a ``skip`` decision
        when the gateway lacks the surface or its facts cannot be read or the
        conflict falls outside the automatic repairs, and the one repair
        decision of t-GH-868 when it is within them.
        """
        if pr.draft or pr.is_partial:
            return None
        if not pr.is_own or not self._can_resolve_conflict:
            return None
        status = self._merge_status(pr)
        if status is None or not status.stuck or "conflict" not in status.stuck:
            return None
        return self._perform_conflict(pr)

    def _perform_conflict(self, pr: PullRequest) -> MergeDecision:
        """Classify a conflicted PR's conflict and repair it through the gateway.

        The repair is decided once by :func:`classify_conflict` from the conflicted
        paths the gateway reports, then performed by one gateway call, and the
        result -- the regenerated paths or the preservation tag -- is recorded on
        the trace with the issue the delivery branch names. A gateway that cannot
        read the facts, or a conflict that reaches hand-written code, is passed
        over for a person, never repaired; a repair that fails is recorded and
        passed over so it never holds the pass.
        """
        issue = _issue_number_from_branch(pr.branch)
        try:
            facts = self._call_gateway("pr_conflict", pr=pr.number)
        except Exception as error:  # noqa: BLE001 - an unreadable conflict is passed over
            message = f"conflict of PR #{pr.number} cannot be read: {error}"
            self.state.last_action = message
            self._record("merge.conflict_unreadable", {"pr": pr.number}, message)
            return MergeDecision("skip", message, pr.number)
        if not isinstance(facts, Mapping):
            return MergeDecision(
                "skip",
                f"the conflict of PR #{pr.number} cannot be classified; passed over for a person",
                pr.number,
            )
        conflict = _conflict_facts(facts)
        kind = classify_conflict(**conflict)
        if kind.action not in _CONFLICT_ACTIONS:
            return MergeDecision(
                "skip",
                f"PR #{pr.number}: {kind.reason}",
                pr.number,
            )
        try:
            if kind.action == "regenerate":
                commands = _conflict_commands(kind.paths)
                regenerated = self._call_gateway(
                    "regenerate_conflict_pr",
                    pr=pr.number,
                    branch=pr.branch,
                    paths=kind.paths,
                    commands=commands,
                )
                regenerated_paths = tuple(
                    str(path)
                    for path in (
                        regenerated if isinstance(regenerated, (list, tuple, frozenset, set)) else ()
                    )
                )
                message = (
                    f"regenerated the machine-written conflict of PR #{pr.number} for issue "
                    f"#{issue}: took main's version and reran the script for "
                    + (", ".join(regenerated_paths) if regenerated_paths else "the generated files")
                )
                event = "merge.conflict_regenerated"
                payload: dict[str, object] = {
                    "pr": pr.number,
                    "branch": pr.branch,
                    "issue": issue,
                    "paths": list(regenerated_paths) if regenerated_paths else list(kind.paths),
                }
            else:
                tag = self._call_gateway(
                    "close_removed_code_pr",
                    pr=pr.number,
                    branch=pr.branch,
                    head_sha=pr.head_sha,
                    issue=issue,
                    removed=kind.paths,
                )
                tag_name = str(tag or "")
                message = (
                    f"closed PR #{pr.number} for issue #{issue} because its conflict "
                    f"touches code main removed ({', '.join(kind.paths)}); the head is "
                    f"preserved as {tag_name or '<no tag>'} and the issue is delivered again from main"
                )
                event = "merge.conflict_closed_removed"
                payload = {
                    "pr": pr.number,
                    "branch": pr.branch,
                    "issue": issue,
                    "removed": list(kind.paths),
                    "tag": tag_name,
                }
        except Exception as error:  # noqa: BLE001 - a failed repair is recorded and passed over
            message = f"cannot resolve the conflict of PR #{pr.number}: {error}"
            self.state.last_action = message
            self._record("merge.conflict_failed", {"pr": pr.number}, message)
            return MergeDecision("skip", message, pr.number)
        self.state.last_action = message
        self._record(event, payload, message)
        # ``kind.action`` is one of the two repair actions here -- the classifier
        # passed over every other kind before this point -- so it is a legal
        # decision action even though the classifier's own literal is wider.
        return MergeDecision(cast("DecisionAction", kind.action), message, pr.number)

    def _call_gateway(self, name: str, **kwargs: object) -> object:
        """Call a gateway method, passing only the keyword arguments it accepts."""
        method = getattr(self.gateway, name)
        return _call_supported(method, **kwargs)

    def _save(self) -> None:
        """Persist state when a store is bound."""
        if self.store is not None:
            self.store.save(self.state)

    def _record(self, event_type: str, payload: dict[str, object], message: str) -> None:
        """Log the decision and send it to the caller's event sink."""
        _LOG.info("%s", message)
        if self.on_event is not None:
            self.on_event(event_type, payload)


def _coerce_pr(raw: PullRequest | Mapping[str, object] | object) -> PullRequest:
    """Normalise a PR value, mapping, or attribute-bearing test double."""
    if isinstance(raw, PullRequest):
        return raw
    if isinstance(raw, Mapping):
        return pull_request_from_mapping(raw)
    return PullRequest(
        number=str(getattr(raw, "number", "")),
        title=str(getattr(raw, "title", "")),
        branch=str(getattr(raw, "branch", "")),
        author=str(getattr(raw, "author", "")),
        implementer=str(getattr(raw, "implementer", "")),
        draft=bool(getattr(raw, "draft", getattr(raw, "is_draft", False))),
        partial=bool(getattr(raw, "partial", getattr(raw, "is_partial", False))),
        protected=bool(getattr(raw, "protected", getattr(raw, "is_protected", False))),
        labels=frozenset(str(label) for label in getattr(raw, "labels", ())),
        needs_human=bool(getattr(raw, "needs_human", getattr(raw, "is_held", False))),
        risk=str(getattr(raw, "risk", getattr(raw, "risk_class", "low"))),
        review_present=bool(getattr(raw, "review_present", getattr(raw, "review_exists", False))),
        review_required=bool(getattr(raw, "review_required", False)),
        approvals=int(getattr(raw, "approvals", 0)),
        required_reviews=int(getattr(raw, "required_reviews", 0)),
        blocking_findings=int(getattr(raw, "blocking_findings", 0)),
        auto_merge_armed=bool(getattr(raw, "auto_merge_armed", getattr(raw, "is_auto_merge_armed", False))),
        merged=bool(getattr(raw, "merged", False)),
        required_checks=bool(getattr(raw, "required_checks", True)),
        strict_up_to_date=bool(getattr(raw, "strict_up_to_date", True)),
        head_sha=str(getattr(raw, "head_sha", "")),
        main_sha=str(getattr(raw, "main_sha", "")),
        updated_at=_updated_at_from(raw),
    )


def _updated_at_from(data: object) -> str:
    """The PR's last-mutation instant from a mapping or attribute-bearing value.

    ``updated_at`` is how the stale-draft bound measures "no advancement": it
    moves on every commit to the head, an un-draft, and a fresh pick's push, so
    a value older than the bound means nothing has changed it for that long.
    An absent value is empty and a caller that cannot answer staleness must
    treat the PR as still live rather than guess.
    """
    value = None
    if isinstance(data, Mapping):
        value = data.get("updated_at") or data.get("updatedAt")
    else:
        value = getattr(data, "updated_at", None)
    return str(value or "")


def _call_supported(method: Callable[..., object], **kwargs: object) -> object:
    """Call ``method`` with the subset of keyword arguments it declares."""
    try:
        parameters = inspect.signature(method).parameters
    except TypeError, ValueError:
        return method(**kwargs)
    if any(parameter.kind is inspect.Parameter.VAR_KEYWORD for parameter in parameters.values()):
        return method(**kwargs)
    accepted = {name: value for name, value in kwargs.items() if name in parameters}
    return method(**accepted)


def _label_name(label: object) -> str:
    """A label name from a string or a GitHub label mapping."""
    if isinstance(label, Mapping):
        return str(label.get("name") or "")
    return str(label)


def _as_sequence(value: object) -> Sequence[object]:
    """A sequence value, or an empty one for None/scalars."""
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes)):
        return value
    return ()


def _is_own_delivery_branch(branch: str) -> bool:
    """Whether a branch is one dev-org's own delivery opens (GIT-R22).

    A delivery branch names its issue with the ``devorg-`` prefix — the
    pattern ``delivery_branch`` and the board grammar agree on. Any other
    branch is a person's work, so a pull request on it must never be merged
    under dev-org's identity.
    """
    return bool(branch) and str(branch).startswith("devorg")


def _issue_number_from_branch(branch: str) -> str | None:
    """The issue number a dev-org delivery branch names, or None.

    A delivery branch takes the delivery shape ``devorg-t-GH-<n>-fix`` or the
    board-grammar shape ``devorg/<n>-<slug>``; both name the issue after the
    ``devorg-``/``devorg/`` prefix. The number is read so a release record can
    point at the issue the released partial PR belonged to. A branch that does
    not carry a number (a person's branch) yields None.
    """
    text = str(branch or "")
    if text.startswith("devorg-t-GH-"):
        rest = text[len("devorg-t-GH-") :]
        end = rest.find("-fix")
        number = rest[: end if end != -1 else len(rest)]
    elif text.startswith("devorg/"):
        rest = text[len("devorg/") :]
        number = rest.split("-", 1)[0]
    else:
        return None
    return number or None


def _as_int(value: object, default: int) -> int:
    """An integer value, or ``default`` when it is not one."""
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, int):
        return value
    try:
        return int(str(value))
    except TypeError, ValueError:
        return default


def _string_map(value: object) -> dict[str, str]:
    """A mapping of str-to-str, tolerating missing or non-dict persisted shapes."""
    if not isinstance(value, Mapping):
        return {}
    return {str(key): str(item) for key, item in value.items()}


__all__ = [
    "DEFAULT_SHADOW_ROUNDS",
    "DEFAULT_STATE_PATH",
    "GENERATED_FILES",
    "HIGH_RISK_LABELS",
    "IMPLEMENTER_IDENTITIES",
    "MERGE_IDENTITY",
    "PARTIAL_LABELS",
    "RISK_ORDER",
    "ConflictKind",
    "ConflictResolutionGateway",
    "MergeDecision",
    "MergeGateway",
    "MergePolicy",
    "MergeService",
    "MergeState",
    "MergeStateStore",
    "MergedPullRequest",
    "PullRequest",
    "RiskClass",
    "classify_conflict",
    "higher_risk",
    "make_merge_policy",
    "pull_request_from_mapping",
    "review_summary",
    "risk_from_declaration",
    "risk_from_labels",
    "stale_draft_bound_from_env",
]
