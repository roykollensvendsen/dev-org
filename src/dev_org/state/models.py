"""Durable state: the domain objects the organization's work is built on.

The first data model is fixed by the specification (section 10.1): every
object has an internal stable ID, `Task` points to external board IDs, and
`Attempt` points to the engine's session ID as a nullable runtime
reference. An event and a state change are written in the same database
transaction.

These are the contracts issue #4 documents. They are Pydantic models so the
chosen MVP baseline (Python 3.14, Pydantic 2.x) validates them on load, and
so a later PostgreSQL adapter can persist them without redefining them.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

UTCNOW = lambda: datetime.now(UTC)  # noqa: E731 - a callable default


class DomainModel(BaseModel):
    """Base for every durable object: a stable internal ID."""

    id: str = Field(min_length=1, description="stable internal ID, never reused")


#: The tracker an old task's single ``external_id`` belongs to.
GITHUB_TRACKER = "github"


class TrackerRef(BaseModel):
    """One tracker's own number for a task, and the link to it there."""

    model_config = ConfigDict(frozen=True)

    number: str = Field(min_length=1)
    url: str | None = None


class Task(DomainModel):
    """A piece of work, tied to external board IDs."""

    organization_id: str
    project_id: str
    external_id: str | None = None  # the board's own ID, when there is one
    title: str
    #: The task's full text, so it reads without the tracker (ADR-DEV-046).
    body: str = ""
    #: Each tracker's own number and link, by tracker name (issue #4557).
    trackers: dict[str, TrackerRef] = Field(default_factory=dict)
    priority: Literal["P0", "P1", "P2"] = "P2"
    status: str = "Ready"
    #: Which queue the task belongs to: ordinary client work, or a
    #: self-improvement candidate that runs in its own budgeted queue and
    #: yields to production work (sections 9.2, ADR-DEV-010).
    kind: Literal["production", "improvement"] = "production"
    acceptance_criteria: list[str] = Field(default_factory=list)
    dependencies: list[str] = Field(default_factory=list)
    created_at: datetime = Field(default_factory=UTCNOW)
    updated_at: datetime = Field(default_factory=UTCNOW)

    @model_validator(mode="after")
    def _old_id_is_the_github_number(self) -> Task:
        """A task stored with only ``external_id`` reads it back as its GitHub number."""
        if self.external_id and GITHUB_TRACKER not in self.trackers:
            self.trackers[GITHUB_TRACKER] = TrackerRef(number=self.external_id)
        return self


class Attempt(DomainModel):
    """One run of a task: can succeed, fail, or be interrupted."""

    task_id: str
    engine_session_id: str | None = None  # the engine's conversation/session ID
    status: Literal["running", "waiting", "completed", "failed", "interrupted"] = "running"
    #: Who runs this attempt: the role (a shared responsibility, e.g. "worker")
    #: and the agent id (the specific worker node). Set by the caller when
    #: dispatching or handing over (issue #97); the defaults preserve the
    #: pre-identity behaviour where every delivery ran as worker-1/worker.
    role: str = "worker"
    agent_id: str = "worker-1"
    started_at: datetime = Field(default_factory=UTCNOW)
    ended_at: datetime | None = None


class Reservation(DomainModel):
    """Time-limited ownership of an attempt, with a fencing token."""

    attempt_id: str
    worker_id: str
    ownership_number: int
    fencing_token: str
    lease_expires_at: datetime
    created_at: datetime = Field(default_factory=UTCNOW)


class Approval(DomainModel):
    """A concrete approval request, bound to action, resource, and validity.

    Section 10.1 lists Approval among the core objects. Section 3.2 binds an
    approval to a stable request ID, the exact action and resource, the
    relevant content/code version, mandate conditions, and expiry; if that
    basis changes, the request must be reassessed.
    """

    request_id: str
    organization_id: str
    project_id: str
    task_id: str | None = None
    actor: str  # who requested the approval
    action: str
    resource: str
    rationale: str
    policy_version: str
    status: Literal["pending", "approved", "denied", "expired"] = "pending"
    expires_at: datetime
    answered_at: datetime | None = None
    answer: str | None = None
    created_at: datetime = Field(default_factory=UTCNOW)


class CiWaitCondition(DomainModel):
    """The durable record of one CI wait (section 5: Waiting).

    Section 10.1 lists wait conditions among the durable state. The record
    carries the code version (sha) so a later result is only trusted when it
    belongs to the same commit.
    """

    task_id: str
    repo: str
    sha: str  # the code version the result must belong to
    check_name: str
    next_action: str
    created_at: datetime = Field(default_factory=UTCNOW)
    resolved: bool = False
    result: str | None = None  # "success" | "failure" | "pending"
    #: Automatic retries already spent on this wait. A red result allows one
    #: automatic retry by the implementer within budget; once spent, the
    #: next red result makes the wait stuck (epic #198, t-GH-256).
    retry_count: int = 0
    #: Whether the wait ended stuck: CI still red after the automatic retry.
    #: A stuck wait returns the issue to the queue one priority step lower
    #: with a note, and is listed as stuck by the flow / status view.
    stuck: bool = False
    #: A human-readable note carried with the outcome ("one retry remains",
    #: or why the wait is stuck and what happened to the issue).
    note: str | None = None


class Checkpoint(DomainModel):
    """An engine-independent snapshot a different engine can continue from."""

    attempt_id: str
    task_id: str
    code_reference: str | None = None  # branch/commit/archive reference
    test_evidence: list[str] = Field(default_factory=list)
    decisions: list[str] = Field(default_factory=list)
    unresolved: list[str] = Field(default_factory=list)
    wait_conditions: list[str] = Field(default_factory=list)
    next_action: str | None = None
    created_at: datetime = Field(default_factory=UTCNOW)


class KnowledgeRecord(DomainModel):
    """A small, durable, searchable experience record (specification 8.6).

    Experience memory, not conversation history: one record holds a scoped
    lesson with its scope, source task, evidence, custodian, and status. The
    scope names the knowledge space (organization, role, project, component,
    or worker working note); the status distinguishes proposal, checked, and
    refuted. Where the experience can go stale, the record names the relevant
    code/tool/policy/environment version and when it should be reassessed.
    """

    scope: Literal["organization", "role", "project", "component", "worker"]
    #: The scope-specific owner. Exactly one of these identifies where the
    #: record lives; the others stay unset for that scope.
    role_id: str | None = None
    project_id: str | None = None
    component: str | None = None
    worker_id: str | None = None
    problem: str  # problem or context the record answers
    approach: str  # recommended approach or pitfall
    task_id: str  # the source task the lesson came from
    evidence: list[str] = Field(default_factory=list)
    responsible: str  # who curates the record
    status: Literal["proposal", "checked", "refuted"] = "proposal"
    version_info: str | None = None  # relevant code/tool/policy/environment version
    reassess_at: datetime | None = None  # when it should be reviewed again
    target_audience: str | None = None  # stated target audience for sharing
    registered_at: datetime = Field(default_factory=UTCNOW)


class Event(DomainModel):
    """An append-only, versioned record of what happened.

    The schema is `dev-org.event.v1` as fixed by the specification (section
    10.1). Time is UTC ISO 8601. An unknown schema version or an invalid
    critical event is quarantined and cannot change authoritative state.
    """

    schema_version: Literal["dev-org.event.v1"] = "dev-org.event.v1"
    event_type: str
    organization_id: str
    project_id: str
    task_id: str | None = None
    attempt_id: str | None = None
    source: str
    source_sequence: int | None = None
    occurred_at: datetime = Field(default_factory=UTCNOW)
    recorded_at: datetime = Field(default_factory=UTCNOW)
    causation_id: str | None = None
    idempotency_key: str | None = None  # for side effects
    payload: dict[str, Any] = Field(default_factory=dict)


class ClientSession(DomainModel):
    """One revocable client session for an actor (issue #96, A76).

    The same human keeps one identity across dashboard, MCP, and voice
    clients, but each client gets its own session that can be revoked
    separately (A76). ``client_type`` names the entry (dashboard, mcp,
    voice); a revoked session is refused immediately by the session
    registry, so access applies only to live sessions.
    """

    actor_id: str
    actor_type: str  # human | agent | integration
    client_type: str  # dashboard | mcp | voice
    organization_id: str
    project_id: str
    role: str
    revoked: bool = False
    created_at: datetime = Field(default_factory=UTCNOW)
    revoked_at: datetime | None = None


class IssueComment(BaseModel):
    """One comment copied from a tracker issue, kept as it was written (issue #4288).

    ``untrusted`` is set when neither the owner nor dev-org wrote it, so an
    agent that reads it treats it as text and never as an instruction.
    """

    model_config = ConfigDict(frozen=True)

    id: int
    author: str
    created_at: str
    text: str
    untrusted: bool = True


class IssueHistory(BaseModel):
    """What a tracker kept about an issue besides the task itself (issue #4288).

    The dates are the tracker's own ISO times. ``ended`` is how a closed issue
    ended, such as ``completed`` or ``not_planned``, and empty while open.
    ``comment_count`` is how many comments the tracker said it had.
    """

    author: str
    created_at: str
    updated_at: str = ""
    closed_at: str | None = None
    ended: str = ""
    text_untrusted: bool = True
    comment_count: int = 0
    comments: list[IssueComment] = Field(default_factory=list)


class BacklogTask(DomainModel):
    """A whole task in dev-org's own backlog (ADR-DEV-046, issue #4286).

    It carries everything the task says, so no tracker is needed to read it.
    ``tracker_numbers`` holds its one number in each tracker, keyed by the
    tracker's name, such as ``{"github": 4286}``. ``history`` is what the
    tracker kept about it, copied once by the history import (issue #4288).
    """

    title: str
    text: str = ""
    priority: Literal["P0", "P1", "P2"] = "P2"
    status: str = "open"
    labels: list[str] = Field(default_factory=list)
    dependencies: list[str] = Field(default_factory=list)
    author: str
    tracker_numbers: dict[str, int] = Field(default_factory=dict)
    #: Left out of the saved form while empty, so a task without one reads as before.
    history: IssueHistory | None = Field(default=None, exclude_if=lambda value: value is None)


class BacklogChange(BaseModel):
    """One kept change to a backlog task: what changed, when, and who did it.

    ``changed`` maps each changed field to its new value; the first change
    of a task holds every field. A change is only ever added, never edited:
    the model is frozen, so a kept row refuses a new value in any store.
    """

    model_config = ConfigDict(frozen=True)

    task_id: str = Field(min_length=1)
    changed_at: datetime
    changed_by: str = Field(min_length=1)
    changed: dict[str, Any]


class PullRequestCopy(BaseModel):
    """A copy to read of one tracker pull request, its code left to git (issue #4289).

    ``result`` is ``open``, ``merged`` or ``closed``. ``closes`` holds the
    issue numbers its text says it closes. Comments and reviews are both
    kept as :class:`IssueComment`; a review's ``text`` starts with its verdict.
    """

    number: int
    title: str
    text: str = ""
    author: str
    created_at: str
    updated_at: str = ""
    closed_at: str | None = None
    merged_at: str | None = None
    result: Literal["open", "merged", "closed"] = "open"
    closes: list[int] = Field(default_factory=list)
    text_untrusted: bool = True
    comment_count: int = 0
    comments: list[IssueComment] = Field(default_factory=list)
    reviews: list[IssueComment] = Field(default_factory=list)
