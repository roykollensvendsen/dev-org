"""Pushing a delivery branch asks the policy first (issue #272, criterion 2)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from dev_org.adapters.gateway.service import GatewayService
from dev_org.core.delivery.steps.delivery import make_policy
from dev_org.core.delivery.steps.delivery.git_steps import GitStepsMixin
from dev_org.foundation.policy.engine import CREATE_PR, PolicyEngine, Rule

#: The runner's push step, called on a small stand-in for the runner.
PUSH = vars(GitStepsMixin)["_push"]


def _runner(policy: PolicyEngine) -> tuple[SimpleNamespace, list[tuple[str, ...]]]:
    calls: list[tuple[str, ...]] = []

    def git(*args: str) -> str:
        calls.append(args)
        return "origin\n" if args == ("remote",) else ""

    gateway = GatewayService(board=object(), git=object(), policy=policy, ownership=lambda: True)  # type: ignore[arg-type]
    return SimpleNamespace(_git=git, gateway=gateway), calls


def test_a_refused_publish_stops_the_push_before_git_push_runs() -> None:
    runner, calls = _runner(PolicyEngine(version="1.0", rules=[Rule(CREATE_PR, "allow")]))
    with pytest.raises(PermissionError, match="publish_branch denied"):
        PUSH(runner, branch="devorg/272-x")
    assert not any(call and call[0] == "push" for call in calls)


def test_the_delivery_policy_lets_its_worker_push() -> None:
    runner, calls = _runner(make_policy())
    PUSH(runner, branch="devorg/272-x")
    assert ("push", "-u", "origin", "devorg/272-x") in calls
