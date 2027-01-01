"""Which shared lessons a worker gets for an issue, and which it is refused (issue #2826)."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from dev_org.adapters.agents.quality_python import PythonAdapter
from dev_org.foundation.state.models import KnowledgeRecord
from dev_org.foundation.state.store import InMemoryStore
from dev_org.foundation.support.knowledge import KnowledgeMemory, ScopeRefusedError
from dev_org.foundation.support.knowledge import memory as memory_module

if TYPE_CHECKING:
    from collections.abc import Iterable


def _lesson(name: str, scope: str, status: str = "proposal", **owner: str) -> KnowledgeRecord:
    """A stored lesson whose ID, scope, status and owner are the ones that matter here."""
    return KnowledgeRecord.model_validate(
        {
            "id": name,
            "scope": scope,
            "status": status,
            "problem": f"the problem of {name}",
            "approach": "do it this way",
            "task_id": "t-1",
            "responsible": "worker-1",
            **owner,
        }
    )


#: Every kind of lesson, mixed so that the order of an answer shows where it came from.
LESSONS = (
    _lesson("org-late", "organization", "checked"),
    _lesson("component-1", "component", project_id="p-1", component="hub"),
    _lesson("role-b", "role", role_id="tester"),
    _lesson("role-refuted", "role", "refuted", role_id="tester"),
    _lesson("project-1", "project", "checked", project_id="p-1"),
    _lesson("project-refuted", "project", "refuted", project_id="p-1"),
    _lesson("component-refuted", "component", "refuted", project_id="p-1", component="hub"),
    _lesson("project-other", "project", project_id="p-2"),
    _lesson("component-other", "component", project_id="p-2", component="hub"),
    _lesson("role-a", "role", "checked", role_id="adapter-dev"),
    _lesson("role-other", "role", role_id="reviewer"),
    _lesson("worker-note", "worker", worker_id="worker-1"),
    _lesson("org-refuted", "organization", "refuted"),
    _lesson("org-early", "organization"),
)


def _ids(records: Iterable[KnowledgeRecord]) -> list[str]:
    return [record.id for record in records]


@pytest.mark.parametrize(
    ("project_id", "project_lessons"),
    [("p-1", ["component-1", "project-1"]), (None, [])],
)
def test_each_kind_of_lesson_is_returned_in_stored_order_without_refuted_ones(
    project_id: str | None, project_lessons: list[str]
) -> None:
    store = InMemoryStore()
    for lesson in LESSONS:
        store.save_knowledge_record(lesson)

    found = KnowledgeMemory(store=store).retrieve(
        roles=frozenset({"adapter-dev", "tester"}),
        project_id=project_id,
        authorized_projects=frozenset({"p-1"}),
    )

    assert _ids(found.role_records) == ["role-b", "role-a"]
    assert _ids(found.project_records) == project_lessons
    assert _ids(found.organization_records) == ["org-late", "org-early"]


class _UnreadableStore(InMemoryStore):
    """A store that fails the test when a lesson is read from it."""

    def all_knowledge_records(self) -> list[KnowledgeRecord]:
        pytest.fail("a lesson was read before the project was refused")


def test_a_project_outside_the_scope_is_refused_before_any_lesson_is_read() -> None:
    memory = KnowledgeMemory(store=_UnreadableStore())

    with pytest.raises(ScopeRefusedError) as refused:
        memory.retrieve(
            roles=frozenset({"tester"}),
            project_id="p-2",
            authorized_projects=frozenset({"p-1"}),
        )

    assert str(refused.value) == "project p-2 is outside this worker's scope"


def test_no_function_that_keeps_lessons_is_over_complexity_ten() -> None:
    path = Path(memory_module.__file__)
    functions = PythonAdapter().read(path.parents[3], path).functions

    assert functions, "the measure found no function to judge"
    assert {f.name: f.complexity for f in functions if (f.complexity or 0) > 10} == {}
