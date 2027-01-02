"""The one door the merge command reaches the core through (issue #3940, epic #3322).

Epic #3322 asks for one small door per area, so a command never imports a
core module directly. This door hands on exactly the names the merge command
uses: the merge service's door, decision, state and state store, the review
facts with the operator's change-request hold, the likeness hold and its
waiting text, the pull request risk facts, and the protected path check. It
adds no behaviour of its own.
"""

from __future__ import annotations

from dev_org.core.generation.switch.protected_paths import any_protected
from dev_org.core.merge.gate.change_request_hold import operator_of, review_gate_facts
from dev_org.core.merge.gate.merge_pass import hold_for_likeness, waiting_text
from dev_org.core.merge.gate.pr_risk import PrFileTexts, risk_facts
from dev_org.core.merge.steps.merge import (
    MergeDecision,
    MergeFront,
    MergeState,
    MergeStateStore,
)

__all__ = [
    "MergeDecision",
    "MergeFront",
    "MergeState",
    "MergeStateStore",
    "PrFileTexts",
    "any_protected",
    "hold_for_likeness",
    "operator_of",
    "review_gate_facts",
    "risk_facts",
    "waiting_text",
]
