"""What the policy answers, case by case and in which order (issue #2690).

The decision was split into small steps. This pins the exact answer for each
case, and which reason wins when several apply, so the split is proven to
keep the same answers.
"""

from __future__ import annotations

import ast
import pathlib
from dataclasses import dataclass, field

import pytest

from dev_org.adapters.agents.quality_python import complexity
from dev_org.foundation.policy import MERGE, PUBLISH_BRANCH, ROLLOUT, Evaluation, PolicyEngine, Rule, engine

ENGINE = PolicyEngine(
    version="7",
    rules=[
        Rule(
            MERGE,
            "allow",
            roles=frozenset({"merger"}),
            requires=frozenset({"review", "checks"}),
            needs_approval=True,
            reason="merging to main",
        ),
        Rule(PUBLISH_BRANCH, "allow", reason="publishing is within the mandate"),
        Rule(ROLLOUT, "deny"),
        Rule("bare", "allow", needs_approval=True),
    ],
    actors={"known": {"merger", "worker"}},
)

BASIS: dict[str, object] = {"review": True, "checks": True}


@dataclass(frozen=True)
class _Case:
    """One question to the policy, and the whole answer it must give."""

    action: str
    decision: str
    rationale: str
    actor: str = "known"
    role: str = "merger"
    context: dict[str, object] | None = None
    conditions: dict[str, object] = field(default_factory=dict)


#: In the order the policy asks. Each refusal also breaks every later
#: condition it can, so a changed order gives another reason.
CASES = {
    "unknown action": _Case("sudo", "deny", "no policy rule for action sudo", role="stranger"),
    "role not held": _Case(MERGE, "deny", "actor known does not hold role stranger", role="stranger"),
    "role not allowed": _Case(MERGE, "deny", "role worker is not allowed to merge", role="worker"),
    "unlisted actor's role not allowed": _Case(
        MERGE, "deny", "role stranger is not allowed to merge", actor="unlisted", role="stranger"
    ),
    "missing basis": _Case(MERGE, "deny", "missing necessary basis: checks, review"),
    "a false basis is missing": _Case(
        MERGE, "deny", "missing necessary basis: checks", context={"review": True, "checks": False}
    ),
    "approval": _Case(
        MERGE,
        "requires approval",
        "merging to main needs a recorded, unexpired approval",
        context=BASIS,
        conditions={"approval_required": True, "resource": "main"},
    ),
    "approval without a stated reason": _Case(
        "bare",
        "requires approval",
        "bare needs a recorded, unexpired approval",
        conditions={"approval_required": True, "resource": "main"},
    ),
    "allow": _Case(
        PUBLISH_BRANCH,
        "allow",
        "publishing is within the mandate",
        conditions={"role": "merger", "resource": "main"},
    ),
    "the rule's own decision": _Case(
        ROLLOUT, "deny", "rule for rollout", conditions={"role": "merger", "resource": "main"}
    ),
}


@pytest.mark.parametrize("case", CASES.values(), ids=CASES.keys())
def test_each_answer_keeps_its_order_and_reason(case: _Case) -> None:
    answer = ENGINE.evaluate(
        actor=case.actor, role=case.role, action=case.action, resource="main", context=case.context
    )

    assert answer == Evaluation(case.decision, case.rationale, "7", case.conditions)  # type: ignore[arg-type]


def test_the_policy_steps_stay_within_complexity_ten() -> None:
    """Every function is measured the way the quality report measures it."""
    tree = ast.parse(pathlib.Path(engine.__file__).read_text(encoding="utf-8"))
    found = {node.name: complexity(node) for node in ast.walk(tree) if isinstance(node, ast.FunctionDef)}

    assert {"evaluate", "_role_not_held", "_role_not_allowed", "_missing_basis", "_answer"} <= found.keys()
    assert {name: score for name, score in found.items() if score > 10} == {}
