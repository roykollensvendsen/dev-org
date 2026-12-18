"""The steer checks live in their own folder, not in the service facade (issue #1652)."""

from __future__ import annotations

from dev_org import service, steer

MOVED = (
    "_can_steer",
    "_record_steer_evidence",
    "_session_id_for_attempt",
    "_session_record_for_task",
    "_operator_scope",
    "_session_caller_scope",
    "_in_task_scope",
)


def test_steer_functions_are_defined_in_the_steer_folder() -> None:
    for name in MOVED:
        assert getattr(steer, name).__module__ == "dev_org.steer", name


def test_service_keeps_no_copy_of_the_steer_functions() -> None:
    for name in MOVED:
        assert getattr(service, name) is getattr(steer, name), name


def test_an_observer_may_not_steer_but_an_operator_may() -> None:
    can_steer = vars(steer)["_can_steer"]
    assert can_steer("operator")
    assert not can_steer("observer")
