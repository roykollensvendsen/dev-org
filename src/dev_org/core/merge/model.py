"""What the merge step decides about: status, pull request, policy, state and its store.

The values and the durable state the merge service reads and writes, with the
policy that gates an automatic merge and the ``MergeGateway`` contract. The
service itself lives in ``service.py``; conflicts in ``conflicts.py``.
"""

from __future__ import annotations

import fcntl
import json
import logging
import os
import re
from collections.abc import Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Literal, Protocol, cast, runtime_checkable

from dev_org.core import green_draft
from dev_org.core.branches import is_own_branch
from dev_org.core.labels import NEEDS_SPLIT_LABEL, PARTIAL_LABEL
from dev_org.core.merge import model_fields as fields
from dev_org.policy.engine import MERGE, PolicyEngine, Rule
from dev_org.state import forms

if TYPE_CHECKING:
    from collections.abc import Iterator

_LOG = logging.getLogger("dev_org.core.merge")

#: The service identity that arms auto-merge. It is deliberately not any
#: implementer identity (the delivery uses ``worker-1``).
MERGE_IDENTITY = "promotion-service"

#: Identities that implement deliveries. The merge identity may never be one
#: of these; the service checks this at construction.
IMPLEMENTER_IDENTITIES = frozenset({"worker-1"})

#: Labels that mark a PR as partial work, which must never merge as finished.
PARTIAL_LABELS = frozenset({PARTIAL_LABEL, NEEDS_SPLIT_LABEL})
HELD_BY_HAND = "a PR the operator holds back with needs:human is never armed"
HELD_FOR_LIKENESS = "waits for a person to compare it with the demo (likeness:ok)"

#: Default shadow rounds before the service may arm anything (HANDOVER §4.3).
DEFAULT_SHADOW_ROUNDS = 3

#: Risk classes, low to high, used for required-review policy and comparisons.
RiskClass = Literal["low", "medium", "high"]
RISK_ORDER: dict[str, int] = {"low": 0, "medium": 1, "high": 2}

#: Every action a merge decision can carry, the repair actions of t-GH-868
#: included, so the decision's literal names every way a pass can end.
DecisionAction = Literal[
    "arm", "would_arm", "wait", "skip", "release", "disabled", "regenerate", "close_removed", "merge"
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
    ``cancelled_twice`` says those checks were cancelled, rerun and cancelled again.
    """

    state: str = "unknown"
    failed_checks: tuple[str, ...] = ()
    cancelled_twice: bool = False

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
            how = "were cancelled twice" if self.cancelled_twice else "failed"
            return f"required check(s) {how}: " + ", ".join(self.failed_checks)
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
    protected_digest: str = ""  # the fingerprint of its protected changes, which an approval holds for
    labels: frozenset[str] = frozenset()
    needs_human: bool = False
    likeness_wait: bool = False  # held only until a person compares the view with the demo
    likeness_file: str = ""  # the view file that holds it for the likeness check (issue #3798)
    held_by_rule: bool = False  # the pass itself holds it (CI change, view check), whatever its labels say
    risk: str = "low"
    risk_rule: str = ""  # the rule that set the risk class, in words
    review_by: str = ""  # who reviews a high class: "supervisor", or empty for the owner (issue #4662)
    review_present: bool = False
    review_required: bool = False
    approvals: int = 0
    required_reviews: int = 0
    blocking_findings: int = 0
    review_stale: bool = False  # the blocking review predates the head (issue #1333)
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
        return is_own_branch(self.branch)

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
    needs_review: bool = False  # refused only because a review is missing (issue #2679)
    #: Every PR this pass armed, in order, not only ``pr`` (issue #3901).
    armed_prs: tuple[str, ...] = ()
    #: Every PR whose update on main this pass was refused, handed on to be rebased (issue #4562).
    refused_prs: tuple[str, ...] = ()
    #: Every PR left unarmed because another one holds all merges back (issue #6047).
    held_prs: tuple[str, ...] = ()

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

    #: The PR numbers this service has already released as stale partial drafts, keyed to the reason
    #: (t-GH-829). Durable, so a restart -- or a pass whose snapshot still carries a just-closed PR --
    #: never releases the same draft twice; each released PR is closed on origin, so a genuinely new
    #: draft for the same issue has a new number and is never mistaken for a released one.
    released_drafts: dict[str, str] = field(default_factory=dict)
    #: When each armed PR was first seen clean and green, so a stalled auto-merge is bounded (#1217).
    clean_since: dict[str, str] = field(default_factory=dict)
    #: How often each PR went back to its engine for a conflict, as ``<head>:<count>`` (issue #1956).
    conflict_returns: dict[str, str] = field(default_factory=dict)
    #: Which PRs the owner was asked to review, as ``<head>:<mark>`` (issue #2679).
    review_asked: dict[str, str] = field(default_factory=dict)
    #: Every PR this service armed that has not yet left the open list, to the rule it carries (issue #4380).
    armed_open: dict[str, str] = field(default_factory=dict)
    #: When each PR began to wait for the likeness check, and whether the owner was told (issue #3798).
    likeness_waits: dict[str, str] = field(default_factory=dict)
    #: When each green PR held by needs:human began to wait, and whether the owner was told (issue #5704).
    human_waits: dict[str, str] = field(default_factory=dict)
    #: The cancelled run attempts rerun for each PR, as ``<head>:<run>/<attempt>,...`` (issue #4597).
    cancelled_reruns: dict[str, str] = field(default_factory=dict)
    #: Every PR the last pass saw open, to the issue it closes, so a hand merge is seen (issue #5544).
    seen_open: dict[str, str] = field(default_factory=dict)
    #: The fingerprint of the protected changes the operator approved, for each PR (DEL-R22, issue #5976).
    protected_approvals: dict[str, str] = field(default_factory=dict)
    #: When each PR labelled merge:hold-others began to hold the others back (issue #6047).
    merge_holds: dict[str, str] = field(default_factory=dict)
    #: Every PR waiting for such a hold, to the PR that holds it back (issue #6047).
    hold_waits: dict[str, str] = field(default_factory=dict)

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
            "clean_since": self.clean_since,
            "conflict_returns": self.conflict_returns,
            "review_asked": self.review_asked,
            "armed_open": self.armed_open,
            "likeness_waits": self.likeness_waits,
            "human_waits": self.human_waits,
            "cancelled_reruns": self.cancelled_reruns,
            "seen_open": self.seen_open,
            "protected_approvals": self.protected_approvals,
            "merge_holds": self.merge_holds,
            "hold_waits": self.hold_waits,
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
            clean_since=_string_map(data.get("clean_since")),
            conflict_returns=_string_map(data.get("conflict_returns")),
            review_asked=_string_map(data.get("review_asked")),
            armed_open=_string_map(data.get("armed_open")),
            likeness_waits=_string_map(data.get("likeness_waits")),
            human_waits=_string_map(data.get("human_waits")),
            cancelled_reruns=_string_map(data.get("cancelled_reruns")),
            seen_open=_string_map(data.get("seen_open")),
            protected_approvals=_string_map(data.get("protected_approvals")),
            merge_holds=_string_map(data.get("merge_holds")),
            hold_waits=_string_map(data.get("hold_waits")),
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
        number=fields.text(data, "number", "pr"),
        title=fields.text(data, "title"),
        branch=fields.text(data, "branch", "headRefName"),
        author=fields.text(data, "author", "author_login"),
        implementer=fields.text(data, "implementer"),
        draft=fields.flag(data, "draft", "isDraft", "is_draft"),
        partial=fields.flag(data, "partial", "is_partial"),
        protected=fields.flag(data, "protected", "is_protected"),
        protected_class=cast("str | None", fields.first(data, "protected_class", "protected_class_name")),
        protected_digest=fields.text(data, "protected_digest"),
        labels=frozenset(labels),
        needs_human=fields.flag(data, "needs_human", "is_held"),
        likeness_wait=fields.flag(data, "likeness_wait"),
        likeness_file=fields.text(data, "likeness_file"),
        held_by_rule=fields.flag(data, "needs_human"),
        risk=fields.text(data, "risk", "risk_class", default="low"),
        risk_rule=fields.text(data, "risk_rule"),
        review_by=fields.text(data, "review_by"),
        review_present=fields.flag(data, "review_present", "review_exists", "review"),
        review_required=fields.flag(data, "review_required"),
        approvals=_as_int(data.get("approvals"), 0),
        required_reviews=_as_int(data.get("required_reviews"), 0),
        blocking_findings=_as_int(data.get("blocking_findings", data.get("blocking_reviews")), 0),
        review_stale=fields.flag(data, "review_stale"),
        auto_merge_armed=fields.flag(data, "auto_merge_armed", "is_auto_merge_armed", "auto_merge"),
        merged=fields.flag(data, "merged"),
        required_checks=bool(data.get("required_checks", True)),
        strict_up_to_date=bool(data.get("strict_up_to_date", True)),
        head_sha=fields.text(data, "head_sha", "headRefOid"),
        main_sha=fields.text(data, "main_sha"),
        updated_at=_updated_at_from(data),
    )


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
    return green_draft.last_commit_at(dict(data) if isinstance(data, Mapping) else data)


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
