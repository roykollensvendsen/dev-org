"""A pull request's risk class, decided once for every merge pass (issue #1471).

The ``dev-org merge`` command and the loop's own merge pass both hand each
open pull request to the merge gates with a risk class. Both take it from
here: the risk classifier reads the changed paths and the labels, a
declaration in the pull request's body may raise the class but never lower
it, and the labels alone decide only when the classifier cannot.
"""

from __future__ import annotations

import contextlib
from typing import TYPE_CHECKING, cast

from dev_org.core.merge import higher_risk, risk_from_declaration, risk_from_labels
from dev_org.core.risk import RiskClassifier

if TYPE_CHECKING:
    from collections.abc import Sequence

    from dev_org.core.change_frame import RiskClass


def decided_risk(paths: Sequence[str], labels: Sequence[str], body: str) -> str:
    """The change's risk class from its changed paths, labels and body."""
    decided: str = risk_from_labels(list(labels))
    with contextlib.suppress(TypeError, ValueError):
        decided = str(RiskClassifier().classify(paths=list(paths), labels=list(labels)))
    declared = risk_from_declaration(body)
    return higher_risk(decided, declared or "low")


def deciding_rule(paths: Sequence[str], labels: Sequence[str], body: str) -> str:
    """The rule behind :func:`decided_risk`, in words, for the owner who must review it (issue #2679)."""
    risk = decided_risk(paths, labels, body)
    if risk == "low":
        return ""
    named = RiskClassifier().rule_behind(cast("RiskClass", risk), paths=list(paths), labels=list(labels))
    if named:
        return named
    declared = risk_from_declaration(body) == risk
    return f"its {'text' if declared else 'labels'} set risk class {risk}"


def label_names(raw: object) -> list[str]:
    """The label names of a pull request as the board lists them, strings or objects."""
    if not isinstance(raw, list):
        return []
    names = (label.get("name") if isinstance(label, dict) else label for label in raw)
    return [str(name) for name in names if name]


__all__ = ["decided_risk", "deciding_rule", "label_names"]
