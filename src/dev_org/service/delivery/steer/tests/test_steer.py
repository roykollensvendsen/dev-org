"""The steer checks live in their own folder, not in the service facade (issue #1652)."""

from __future__ import annotations

import ast
import tomllib
from pathlib import Path

from dev_org.adapters.agents import quality_python
from dev_org.core.observe.quality.quality import history as quality_history
from dev_org.service.delivery import steer
from dev_org.service.loop import service

ROOT = Path(steer.__file__).parent.parent


def test_steer_takes_only_the_record_contracts_it_calls() -> None:
    """The daily measure lists no steer file, and the module declares no whole state layer (issue #3233)."""
    # The daily measure skips a tests folder, so its own tests are left out here too.
    code = Path(steer.__file__).parent.rglob("*.py")
    files = sorted(f for f in code if "tests" not in f.relative_to(ROOT).parts)
    facts = [quality_python.facts(ast.parse(f.read_text()), f.relative_to(ROOT), "dev_org", 1) for f in files]
    assert quality_history.whole_store(facts) == []
    uses = tomllib.loads((ROOT / "steer" / "module.toml").read_text())["module"]["uses"]
    assert "dev_org.foundation.state" not in uses
    assert {"dev_org.foundation.state.models", "dev_org.service.hosts.hub_store"} <= set(uses)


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
        assert getattr(steer, name).__module__ == "dev_org.service.delivery.steer", name


def test_service_keeps_no_copy_of_the_steer_functions() -> None:
    for name in MOVED:
        assert name not in vars(service), name


def test_an_observer_may_not_steer_but_an_operator_may() -> None:
    can_steer = vars(steer)["_can_steer"]
    assert can_steer("operator")
    assert not can_steer("observer")
