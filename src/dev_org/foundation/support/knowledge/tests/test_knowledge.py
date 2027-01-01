"""Knowledge memory scope: role and project knowledge, with enforcement (A56).

Issue t-GH-100 (epic #87): create shared role knowledge and project-specific
knowledge, fetch both for a relevant issue, and refuse a request for the wrong
project scope. These tests map to the acceptance criteria:

1. shared role knowledge and project-specific knowledge are both created
   (A56);
2. both are fetched for a relevant issue, each keeping its own scope and
   source (A56);
3. a request for another project's scope is refused, and the project record
   is unavailable outside the project, while refuted experience leaves
   standard retrieval but stays in history (A56).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from dev_org.foundation.state.store import InMemoryStore
from dev_org.foundation.support.knowledge import KnowledgeMemory, KnowledgeProposal, ScopeRefusedError

if TYPE_CHECKING:
    from dev_org.foundation.state.models import KnowledgeRecord


def make_memory() -> KnowledgeMemory:
    return KnowledgeMemory(store=InMemoryStore())


def propose(memory: KnowledgeMemory, **kwargs: object) -> KnowledgeRecord:
    return memory.propose(KnowledgeProposal(**kwargs))  # type: ignore[arg-type]


# 1. Create shared role knowledge and project-specific knowledge (A56) ----


def test_shared_role_knowledge_is_created():
    memory = make_memory()
    record = propose(
        memory,
        scope="role",
        role_id="adapter-dev",
        problem="bumping a host package can silently drop its overlay",
        approach="regenerate overlays and verify the host package in CI",
        task_id="t-1",
        responsible="worker-1",
    )
    assert record.scope == "role"
    assert record.role_id == "adapter-dev"
    assert record.project_id is None
    assert record.status == "proposal"


def test_project_specific_knowledge_is_created():
    memory = make_memory()
    record = propose(
        memory,
        scope="project",
        project_id="p-1",
        problem="the CI image must be rebuilt after this dependency bump",
        approach="bump the dependency and rebuild the pin file",
        task_id="t-2",
        responsible="worker-1",
    )
    assert record.scope == "project"
    assert record.project_id == "p-1"
    assert record.id == "k-1"


def test_a_propose_does_not_become_an_organization_rule():
    memory = make_memory()
    record = propose(
        memory,
        scope="role",
        role_id="adapter-dev",
        problem="a role lesson is shared, not enforced",
        approach="treat it as guidance until curated",
        task_id="t-1",
        responsible="worker-1",
    )
    assert record.scope == "role"
    assert record.status == "proposal"  # proposal, never policy on its own


def test_a_propose_without_its_scope_owner_is_rejected():
    memory = make_memory()
    with pytest.raises(ValueError, match="requires"):
        propose(
            memory,
            scope="project",
            problem="no project owner",
            approach="must name its project",
            task_id="t-1",
            responsible="worker-1",
        )


# 2. Fetch both for a relevant issue, each keeping its scope (A56) --------


def test_retrieval_returns_role_and_project_knowledge_separately():
    memory = make_memory()
    propose(
        memory,
        scope="role",
        role_id="adapter-dev",
        problem="a common build problem",
        approach="the role guild lesson",
        task_id="t-1",
        responsible="worker-1",
    )
    propose(
        memory,
        scope="project",
        project_id="p-1",
        problem="the repo's own build problem",
        approach="the local project lesson",
        task_id="t-2",
        responsible="worker-1",
    )

    result = memory.retrieve(
        roles=frozenset({"adapter-dev", "tester"}),
        project_id="p-1",
        authorized_projects=frozenset({"p-1"}),
    )

    assert [r.role_id for r in result.role_records] == ["adapter-dev"]
    assert [r.project_id for r in result.project_records] == ["p-1"]
    # Provenance is kept: the two spaces are not merged into one list.
    assert result.role_records[0].scope == "role"
    assert result.project_records[0].scope == "project"
    # Working note records stay private to the worker and are not returned here.
    assert result.role_records[0].approach == "the role guild lesson"
    assert result.project_records[0].approach == "the local project lesson"


def test_a_worker_in_another_guild_gets_no_role_records():
    memory = make_memory()
    propose(
        memory,
        scope="role",
        role_id="adapter-dev",
        problem="only for adapter developers",
        approach="keep it inside the guild",
        task_id="t-1",
        responsible="worker-1",
    )
    # A tester fetches with a role they do not belong to.
    result = memory.retrieve(roles=frozenset({"tester"}), project_id=None)
    assert result.role_records == []


# 3. A request for the wrong project scope is refused (A56) ---------------


def test_a_request_for_another_project_scope_is_refused():
    memory = make_memory()
    propose(
        memory,
        scope="project",
        project_id="p-1",
        problem="the p-1 project secret",
        approach="only p-1 may read this",
        task_id="t-1",
        responsible="worker-1",
    )
    # A worker authorized only for p-2 asks for p-1's project scope.
    with pytest.raises(ScopeRefusedError, match="p-1"):
        memory.retrieve(
            roles=frozenset(),
            project_id="p-1",
            authorized_projects=frozenset({"p-2"}),
        )


def test_the_project_record_is_unavailable_outside_its_project():
    memory = make_memory()
    propose(
        memory,
        scope="project",
        project_id="p-1",
        problem="the repository's local layout",
        approach="use the module placement rule",
        task_id="t-1",
        responsible="worker-1",
    )
    # A worker in p-2 fetching for their own project never sees p-1's record.
    result = memory.retrieve(
        roles=frozenset(),
        project_id="p-2",
        authorized_projects=frozenset({"p-2"}),
    )
    assert result.project_records == []


def test_refuted_experience_leaves_standard_retrieval_but_stays_in_history():
    memory = make_memory()
    record = propose(
        memory,
        scope="role",
        role_id="adapter-dev",
        problem="outdated advice",
        approach="this approach no longer applies",
        task_id="t-1",
        responsible="worker-1",
    )
    # The code/tool version changes, so the advice is refuted.
    memory.review(record.id, status="refuted")

    assert memory.store.get_knowledge_record(record.id) is not None  # history kept
    result = memory.retrieve(roles=frozenset({"adapter-dev"}), project_id=None)
    assert result.role_records == []  # omitted from standard retrieval


def test_feedback_with_an_outdated_outcome_refutes_the_record():
    memory = make_memory()
    record = propose(
        memory,
        scope="project",
        project_id="p-1",
        problem="the version pinned is stale",
        approach="pin to the current release",
        task_id="t-1",
        responsible="worker-1",
    )
    memory.feedback(record.id, outcome="outdated")
    assert memory.store.get_knowledge_record(record.id).status == "refuted"
    result = memory.retrieve(
        roles=frozenset(),
        project_id="p-1",
        authorized_projects=frozenset({"p-1"}),
    )
    assert result.project_records == []


def test_conflicting_role_and_project_advice_is_shown_separately():
    memory = make_memory()
    propose(
        memory,
        scope="role",
        role_id="adapter-dev",
        problem="how to bump the dependency",
        approach="the shared guild says use the generic script",
        task_id="t-1",
        responsible="worker-1",
    )
    propose(
        memory,
        scope="project",
        project_id="p-1",
        problem="how to bump the dependency",
        approach="this project says regenerate the pin manually",
        task_id="t-2",
        responsible="worker-1",
    )
    result = memory.retrieve(
        roles=frozenset({"adapter-dev"}),
        project_id="p-1",
        authorized_projects=frozenset({"p-1"}),
    )
    # Both are returned with their scope; the conflict is explicit, not merged.
    assert len(result.role_records) == 1
    assert len(result.project_records) == 1
    assert len(result.conflicts) == 1
    conflict = result.conflicts[0]
    assert conflict.role_record.scope == "role"
    assert conflict.project_record.scope == "project"
