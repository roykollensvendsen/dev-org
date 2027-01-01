"""Experience memory service: scoped role and project knowledge, with enforcement.

Implements issue t-GH-100 (acceptance test A56, specification section 8.6):
shared role knowledge and project-specific knowledge are both registered and
fetched for a relevant issue, and a request for another project's scope is
refused. The records live in the durable store (issue #90), which keeps the
module engine-independent: a worker fetches through the same contract no
matter which engine performs the role.

Scope rules enforced here:

- Role guild knowledge is shared between workers filling the same role; a
  worker fetches from the role guilds they belong to.
- Project knowledge is only available where the worker is authorized; asking
  for a project outside that authorization is refused (A56).
- Refuted experience is omitted from standard retrieval, but it stays in the
  store for history and audit (section 8.6).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal, Protocol

from dev_org.foundation.state.models import KnowledgeRecord


class KnowledgeRecords(Protocol):
    """The knowledge operations the memory uses, and nothing else from the store."""

    def save_knowledge_record(self, record: KnowledgeRecord) -> None:
        """Persist a knowledge record, replacing any previous version of its ID."""

    def get_knowledge_record(self, record_id: str) -> KnowledgeRecord | None:
        """The knowledge record with that ID, or None."""
        ...

    def all_knowledge_records(self) -> list[KnowledgeRecord]:
        """Every knowledge record that is kept."""
        ...


class ScopeRefusedError(Exception):
    """A request for project knowledge outside the worker's scope was refused."""


@dataclass
class ConflictingAdvice:
    """Two records about the same problem mark a conflict that is not merged.

    Section 8.6: experience is guidance, never normative instruction. When a
    role record and a project record both apply and disagree, both must be
    shown separately with their scope and basis, so the worker and the source
    are not hidden by a silent merge.
    """

    role_record: KnowledgeRecord
    project_record: KnowledgeRecord
    problem: str


@dataclass
class KnowledgeProposal:
    """The content of a proposed experience record (section 8.6)."""

    scope: Literal["role", "project", "component", "organization", "worker"]
    problem: str
    approach: str
    task_id: str
    responsible: str
    role_id: str | None = None
    project_id: str | None = None
    component: str | None = None
    worker_id: str | None = None
    evidence: list[str] = field(default_factory=list)
    version_info: str | None = None
    target_audience: str | None = None


@dataclass
class KnowledgeRetrieval:
    """The scoped knowledge fetch for one worker and one relevant issue.

    Records keep their provenance: role knowledge and project knowledge are
    returned as separate lists so scope, source, and status never disappear
    into a merge (section 8.6, A56).
    """

    role_records: list[KnowledgeRecord] = field(default_factory=list)
    project_records: list[KnowledgeRecord] = field(default_factory=list)
    organization_records: list[KnowledgeRecord] = field(default_factory=list)
    conflicts: list[ConflictingAdvice] = field(default_factory=list)

    def apply_conflicts(self) -> None:
        """Pair matching role and project records about the same problem.

        A role record and a project record about the same problem are kept
        together as a conflict pair so scope and basis stay visible instead of
        disappearing into one merged answer (section 8.6).
        """
        for role_record in self.role_records:
            for project_record in self.project_records:
                if _same_problem(role_record, project_record):
                    self.conflicts.append(
                        ConflictingAdvice(
                            role_record=role_record,
                            project_record=project_record,
                            problem=role_record.problem,
                        )
                    )


def _same_problem(left: KnowledgeRecord, right: KnowledgeRecord) -> bool:
    """Two records address the same problem when their normalized text matches.

    A record stores no hidden problem ID, so the same lesson is recognized by
    what it describes.
    """
    return _normalize(left.problem) == _normalize(right.problem) and bool(left.problem)


def _normalize(text: str) -> str:
    """Fold case and whitespace so problem matching is stable."""
    return " ".join(text.strip().lower().split())


def _next_id(counter: int) -> str:
    """A stable, never-reused internal ID for a knowledge record."""
    return f"k-{counter}"


def _refuse_foreign_project(project_id: str | None, authorized_projects: frozenset[str]) -> None:
    """Refuse a named project the worker is not authorized for; naming none is allowed (A56)."""
    if project_id is not None and project_id not in authorized_projects:
        msg = f"project {project_id} is outside this worker's scope"
        raise ScopeRefusedError(msg)


def _of_roles(records: list[KnowledgeRecord], roles: frozenset[str]) -> list[KnowledgeRecord]:
    """The lessons shared by any of the roles, in the order given."""
    return [r for r in records if r.scope == "role" and r.role_id in roles]


def _of_project(records: list[KnowledgeRecord], project_id: str | None) -> list[KnowledgeRecord]:
    """The lessons of the project and of its components, in the order given."""
    return [r for r in records if r.scope in ("project", "component") and r.project_id == project_id]


class KnowledgeMemory:
    """Register and fetch scoped experience records through the durable store."""

    def __init__(self, *, store: KnowledgeRecords) -> None:
        """Bind the memory to the durable store (issue #90)."""
        self.store = store
        self._counter = 0

    def propose(self, proposal: KnowledgeProposal) -> KnowledgeRecord:
        """Register a new record in proposal status (A56).

        Exactly the scope-owner for the chosen scope is set, so a role record
        names its role guild and a project record names its project. A propose
        never becomes an organization rule or policy by itself (section 8.6).
        """
        owner = _scope_owner(proposal)
        self._counter += 1
        record = KnowledgeRecord(
            id=_next_id(self._counter),
            scope=proposal.scope,
            role_id=owner.get("role_id"),
            project_id=owner.get("project_id"),
            component=owner.get("component"),
            worker_id=owner.get("worker_id"),
            problem=proposal.problem,
            approach=proposal.approach,
            task_id=proposal.task_id,
            responsible=proposal.responsible,
            evidence=proposal.evidence,
            version_info=proposal.version_info,
            target_audience=proposal.target_audience,
        )
        self.store.save_knowledge_record(record)
        return record

    def retrieve(
        self,
        *,
        roles: frozenset[str],
        project_id: str | None = None,
        authorized_projects: frozenset[str] = frozenset(),
    ) -> KnowledgeRetrieval:
        """Fetch the shared role knowledge and project knowledge for the issue.

        Role guild records are returned for every role the worker belongs to.
        Project records are returned only for a project the worker is
        authorized for; asking for another project is refused (A56), so the
        project record is unavailable outside the project. Refuted experience
        is omitted from standard retrieval while history stays in the store.
        """
        _refuse_foreign_project(project_id, authorized_projects)
        standing = [r for r in self.store.all_knowledge_records() if r.status != "refuted"]
        retrieval = KnowledgeRetrieval(
            role_records=_of_roles(standing, roles),
            project_records=_of_project(standing, project_id),
            organization_records=[r for r in standing if r.scope == "organization"],
        )
        retrieval.apply_conflicts()
        return retrieval

    def review(self, record_id: str, *, status: Literal["checked", "refuted"]) -> KnowledgeRecord:
        """Change a record's curation status; the source is never lost.

        Refuted experience is removed from standard retrieval (the filter in
        `retrieve` above) but the record stays in the store for audit, exactly
        as section 8.6 requires.
        """
        record = self.store.get_knowledge_record(record_id)
        if record is None:
            msg = f"no knowledge record {record_id}"
            raise KeyError(msg)
        record.status = status
        self.store.save_knowledge_record(record)
        return record

    def feedback(self, record_id: str, *, outcome: str) -> None:
        """Register whether advice was relevant, helped, was outdated, or failed.

        Section 8.6: after use the worker records the outcome, giving a basis
        for keeping, scoping, updating, or refuting a record. An outdated or
        error outcome refutes the record so it leaves standard retrieval; a
        relevant or helpful outcome only keeps it.
        """
        if outcome in ("outdated", "led to error"):
            self.review(record_id, status="refuted")


def _scope_owner(proposal: KnowledgeProposal) -> dict[str, str]:
    """The single owner field set for the chosen scope (A56).

    Every scope except organization names exactly one owner; a missing owner is
    a malformed proposal and rejected before the record is written.
    """
    if proposal.scope == "role":
        if proposal.role_id is None:
            msg = "role scope requires role_id"
            raise ValueError(msg)
        return {"role_id": proposal.role_id}
    if proposal.scope == "project":
        if proposal.project_id is None:
            msg = "project scope requires project_id"
            raise ValueError(msg)
        return {"project_id": proposal.project_id}
    if proposal.scope == "component":
        return _component_owner(proposal)
    if proposal.scope == "worker":
        if proposal.worker_id is None:
            msg = "worker scope requires worker_id"
            raise ValueError(msg)
        return {"worker_id": proposal.worker_id}
    if proposal.scope != "organization":
        msg = f"unknown knowledge scope {proposal.scope}"
        raise ValueError(msg)
    return {}


def _component_owner(proposal: KnowledgeProposal) -> dict[str, str]:
    """The project and component names for a component-scoped record."""
    if proposal.project_id is None:
        msg = "component scope requires project_id"
        raise ValueError(msg)
    if proposal.component is None:
        msg = "component scope requires component"
        raise ValueError(msg)
    return {"component": proposal.component, "project_id": proposal.project_id}
