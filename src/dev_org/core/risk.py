"""Risk classes are decided from paths and labels (t-GH-262).

Since rules version 1.1 the caller leaves out a high-risk file whose change is
only types, imports, docstrings and comments (issue #2975, ``core/pr_risk.py``).

Which risk class a change carries is a deterministic policy decision: the
files the change touches and the labels its issue carries map through a
versioned rules table to one of ``low``, ``medium``, ``high``. Identity,
secrets, policy, migrations, CI, and activation each mark a change high
risk, because each of those is a place where a mistake costs more than the
code review that reads it once.

The decision is machine-made and machine-enforced here, in the core, as part
of the change frame (ADR-DEV-011: placement follows responsibility; the
classification is policy, never a board, Git, or engine fact). A model may
state a view of a change's risk, and that view may raise the recorded class
but never lower it: a change that touches high-risk material stays high risk
even when the implementing model believes otherwise.

Once issue #34 supplies the independent-review mechanism, a high class makes
that review required. Until that issue exists there is deliberately no human
gate: the requirement is carried as data, so the change can already be acted
on, and the gate latches on when the mechanism lands.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, cast

from dev_org.core.change_frame import RiskClass

if TYPE_CHECKING:
    from collections.abc import Sequence

#: Accepted risk classes, low to high, shared with the change frame.
__all__ = [
    "DEFAULT_RISK_RULES",
    "DEFAULT_RULES_VERSION",
    "HIGH_RISK_LABELS",
    "RiskClass",
    "RiskClassifier",
    "RiskRules",
    "effective",
    "higher_risk",
    "independent_review_required",
    "risk_from_declaration",
    "risk_from_labels",
    "risk_section",
]

#: Order of the risk classes, low to high, used for the raise-only record.
RISK_RANK: dict[RiskClass, int] = {"low": 0, "medium": 1, "high": 2}

#: The version of the built-in rules, carried and recorded with every class.
DEFAULT_RULES_VERSION = "1.1"

#: The path rules that mark a change high: identity, secrets, policy,
#: migrations, CI, and activation are high-risk places to change (issue #262).
HIGH_PATH_RULES: tuple[tuple[str, RiskClass], ...] = (
    ("identity/", "high"),
    ("secret", "high"),
    ("policy/", "high"),
    ("migration", "high"),
    (".github/workflows", "high"),
    ("activation", "high"),
)

#: The label rules that mark a change high, from the issue's own labels.
HIGH_LABEL_RULES: tuple[tuple[str, RiskClass], ...] = (
    ("identity", "high"),
    ("secrets", "high"),
    ("policy", "high"),
    ("migration", "high"),
    ("migrations", "high"),
    ("ci", "high"),
    ("activation", "high"),
)

#: Labels that mark a change high risk when the classifier cannot read the
#: changed paths. A conservative fallback for a caller that has only labels
#: (the merge input), not a competing classifier: the caller may supply any
#: decided class (t-GH-262).
HIGH_RISK_LABELS = ("identity", "secret", "policy", "migration", "ci", "activation")


@dataclass(frozen=True)
class RiskRules:
    """A versioned rules table: which paths and labels carry which class.

    ``version`` names the table so a recorded class always says which rules
    produced it (the class on an issue or PR stays attributable to a rules
    version). ``path_rules`` and ``label_rules`` are ordered lists of
    ``(pattern, class)`` pairs; a path matches when it contains the pattern,
    and a label matches when it contains it. The built-in table carries the
    high-risk places (identity, secrets, policy, migrations, CI, activation);
    a caller may load a different versioned table from its own rules file.
    """

    version: str
    path_rules: tuple[tuple[str, RiskClass], ...] = HIGH_PATH_RULES
    label_rules: tuple[tuple[str, RiskClass], ...] = HIGH_LABEL_RULES


#: The built-in rules table, at the built-in version.
DEFAULT_RISK_RULES = RiskRules(version=DEFAULT_RULES_VERSION)


class RiskClassifier:
    """Decide a change's risk class from the paths it touches and its labels."""

    def __init__(self, *, rules: RiskRules = DEFAULT_RISK_RULES) -> None:
        """Bind the classifier to one versioned rules table."""
        self.rules = rules

    def classify(self, *, paths: Sequence[str], labels: Sequence[str]) -> RiskClass:
        """The change's risk class: the highest class any path or label carries.

        A change whose files and labels match nothing high stays at the lowest
        class (``low``). The decision is the maximum over every matched rule,
        so one high-risk file or a single high-risk label marks the whole
        change high.
        """
        found: list[RiskClass] = ["low"]
        found.extend(c for pattern, c in self.rules.path_rules if any(pattern in p for p in paths))
        found.extend(c for pattern, c in self.rules.label_rules if any(pattern in label for label in labels))
        # RULE: paths and labels decide a change risk class
        return max(found, key=lambda c: RISK_RANK[c])

    def rule_behind(self, cls: RiskClass, *, paths: Sequence[str], labels: Sequence[str]) -> str:
        """The first rule that gives ``cls`` to these paths and labels, in words; empty when none does."""
        tables = (("path", self.rules.path_rules, paths), ("label", self.rules.label_rules, labels))
        for kind, rules, names in tables:
            hits = ((name, pattern) for pattern, c in rules if c == cls for name in names if pattern in name)
            for name, pattern in hits:
                return f"the {kind} `{name}` contains `{pattern}`"
        return ""


def effective(decided: RiskClass, model_view: RiskClass) -> RiskClass:
    """The recorded class, given a decided class and a model's view of it.

    A model may raise a change's risk class but never lower it: the recorded
    class is the larger of the two, so a model that thinks a high-risk change
    is low risk cannot downgrade it. This is what makes the class monotonic
    across the issue, the PR, and the events.
    """
    # RULE: a model may raise a change risk class but never lower it
    return model_view if RISK_RANK[model_view] > RISK_RANK[decided] else decided


def independent_review_required(cls: RiskClass, *, gate: bool) -> bool:
    """Whether a high class requires the independent review, once it exists.

    ``gate`` is whether the independent-review mechanism (issue #34) is live.
    Until it is, no class triggers a human gate: the requirement is data, not
    a blocking wait, so low and medium changes are never held back by a check
    that does not exist yet.
    """
    # RULE: a high risk class needs an independent review when the gate exists
    return cls == "high" and gate


def risk_section(cls: str, rules_version: str, rule: str = "") -> str:
    """The ``Risk`` section a waiting pull request is told: the class, the rules and what set it.

    The section carries the rules version so a reader can say which table
    produced the class, and the class is the raise-only ``effective`` value a
    model could only have moved toward high, never away from it. ``rule``
    names the file and the first changed line that set it (issue #2975).
    """
    section = f"Risk class: **{cls.upper()}** (rules {rules_version})."
    return f"{section} The rule that set it: {rule}." if rule else section


def risk_from_labels(labels: Sequence[str]) -> RiskClass:
    """A conservative fallback risk class from labels alone.

    The real classifier (t-GH-262) reads paths and labels; this fallback lets
    a caller that has only labels (the merge input) stay safe when that module
    is not wired. Explicit ``risk:high``/``risk:medium``/``risk:low`` labels
    win, then the high-risk area labels.
    """
    lowered = [str(label).lower() for label in labels]
    for wanted in ("high", "medium", "low"):
        if any(f"risk:{wanted}" in label or f"risk={wanted}" in label for label in lowered):
            return wanted
    if any(token in label for label in lowered for token in HIGH_RISK_LABELS):
        return "high"
    return "low"


def risk_from_declaration(*texts: str) -> RiskClass | None:
    """Read a ``Risk class: HIGH`` declaration from PR/issue text, if any."""
    for text in texts:
        match = re.search(r"risk(?:\s+class)?\s*[:\-]?\s*\**\s*(low|medium|high)\b", text, re.IGNORECASE)
        if match:
            return match.group(1).lower()  # type: ignore[return-value]
    return None


def higher_risk(first: str, second: str) -> RiskClass:
    """The higher of two risk classes, defaulting unknown values to low."""
    left: RiskClass = cast("RiskClass", first if first in ("low", "medium", "high") else "low")
    right: RiskClass = cast("RiskClass", second if second in ("low", "medium", "high") else "low")
    return left if RISK_RANK[left] >= RISK_RANK[right] else right
