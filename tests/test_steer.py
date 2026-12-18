"""The steer module on its own: role check, task scope and wiring (issue #1586)."""

from __future__ import annotations

from dev_org import service, steer
from dev_org.identity import PrincipalContext


def _scope(*, project_id: str = "p-1", role: str = "operator") -> PrincipalContext:
    return PrincipalContext(
        actor_id="roy",
        actor_type="human",
        role=role,
        organization_id="org-1",
        project_id=project_id,
    )


def test_the_service_keeps_no_copy_of_the_steer_checks() -> None:
    """The checks live only in the steer module; the service holds none of them."""
    names = (
        "can_steer",
        "in_task_scope",
        "operator_scope",
        "record_steer_evidence",
        "session_caller_scope",
        "session_record_for_task",
    )
    for name in names:
        assert callable(getattr(steer, name))
        assert not hasattr(service, f"_{name}")


def test_the_wired_role_check_lets_only_work_roles_steer() -> None:
    """Once the service is loaded, operators may steer and observers may not."""
    assert steer.can_steer("operator")
    assert steer.can_steer("owner")
    assert not steer.can_steer("observer")
    assert not steer.can_steer("mystery-role")


def test_a_caller_outside_the_task_scope_is_refused() -> None:
    """The caller's project must cover the task's recorded project."""
    record: dict[str, object] = {"organization_id": "org-1", "project_id": "p-1"}
    assert steer.in_task_scope(_scope(), record)
    assert not steer.in_task_scope(_scope(project_id="p-2"), record)
    assert not steer.in_task_scope(_scope(), {})


def test_the_session_record_reads_the_service_durable_log(monkeypatch) -> None:
    """A patch of the service's durable log reaches the steer module."""
    monkeypatch.setattr(service, "_durable_events", lambda: None)
    assert steer.session_record_for_task("t-GH-1586") is None
