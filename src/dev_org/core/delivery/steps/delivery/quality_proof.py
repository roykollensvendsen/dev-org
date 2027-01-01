"""A cleanup delivery must show the measure it named improved (issue #1691, spec 8.7).

The quality groomer files each cleanup issue with the measure, the module,
today's value and the target written as plain lines in the body::

    Module: dev_org.core.observe.report.report
    Measure: over_10
    Today: 12
    Target: 8

:func:`named_target` reads those lines; an issue without them is not a
cleanup issue and needs no proof. :func:`prove` compares the
``dev-org.quality.v1`` documents of the merge-base and the branch: when the
named measure has not reached its target the delivery stops with
"the cleanup did not improve <measure> in <module>" and opens no pull request.
:func:`table` gives the before/after table the pull request body carries, for
the named measure and every other measure of the touched modules.

Measuring a tree is the caller's job: it hands in the two documents, so this
module never knows which language adapter produced them (ADR-DEV-012).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

_LINE = re.compile(
    r"^\s*(?:[-*]\s*)?(Module|Measure|Today|Target)\s*:\s*`?([^`\s]+)`?\s*$", re.IGNORECASE | re.MULTILINE
)


@dataclass(frozen=True)
class Target:
    """What a cleanup issue names: a measure in a module, and the value it must reach."""

    module: str
    measure: str
    target: float
    today: float | None = None


@dataclass(frozen=True)
class Proof:
    """The outcome: whether the named measure reached its target, and why not."""

    target: Target
    before: float | None
    after: float | None

    @property
    def improved(self) -> bool:
        """True when the branch reached the target and is better than the merge-base."""
        if self.after is None:
            return False
        if self.before is not None and self.after >= self.before:
            return False
        return self.after <= self.target.target

    @property
    def stop_reason(self) -> str | None:
        """The message the delivery stops with, or None when the cleanup is proven."""
        if self.improved:
            return None
        return f"the cleanup did not improve {self.target.measure} in {self.target.module}"


def _number(text: str) -> float | None:
    try:
        return float(text)
    except ValueError:
        return None


def named_target(body: str) -> Target | None:
    """The target a quality groomer's issue names, or None for any other issue."""
    found = {key.lower(): value for key, value in _LINE.findall(body or "")}
    module, measure = found.get("module"), found.get("measure")
    target = _number(found.get("target", ""))
    if not module or not measure or target is None:
        return None
    return Target(module, measure, target, _number(found.get("today", "")))


def _module(doc: dict[str, Any], name: str) -> dict[str, Any] | None:
    return next((m for m in doc.get("modules", ()) if m.get("module") == name), None)


def _value(doc: dict[str, Any], module: str, measure: str) -> float | None:
    record = _module(doc, module)
    if record is None:
        return None
    value = record.get(measure)
    if isinstance(value, bool):
        return float(value)
    return float(value) if isinstance(value, (int, float)) else None


def prove(target: Target, base: dict[str, Any], head: dict[str, Any]) -> Proof:
    """Compare the named measure on the merge-base (``base``) and the branch (``head``)."""
    return Proof(
        target, _value(base, target.module, target.measure), _value(head, target.module, target.measure)
    )


def _measures(record: dict[str, Any] | None) -> list[str]:
    if record is None:
        return []
    return [k for k, v in record.items() if isinstance(v, (int, float)) and k != "module"]


def _cell(value: float | None) -> str:
    if value is None:
        return "-"
    return str(int(value)) if float(value).is_integer() else f"{value:.2f}"


def touched(base: dict[str, Any], head: dict[str, Any], named: str) -> list[str]:
    """The named module and every module whose measures differ between the two documents."""
    names = {m["module"] for m in base.get("modules", ())} | {m["module"] for m in head.get("modules", ())}
    changed = {n for n in names if _module(base, n) != _module(head, n)}
    return [named, *sorted(changed - {named})]


def table(proof: Proof, base: dict[str, Any], head: dict[str, Any]) -> str:
    """A Markdown before/after table: the named measure first, then every measure of the touched modules."""
    named = proof.target
    first = f"| {named.module} | **{named.measure}** | {_cell(proof.before)} | {_cell(proof.after)} "
    first += f"| {_cell(named.target)} |"
    rows = ["| Module | Measure | Before | After | Target |", "| --- | --- | --- | --- | --- |", first]
    for module in touched(base, head, named.module):
        old, new = _module(base, module), _module(head, module)
        for measure in dict.fromkeys(_measures(old) + _measures(new)):
            if module == named.module and measure == named.measure:
                continue
            before, after = _value(base, module, measure), _value(head, module, measure)
            rows.append(f"| {module} | {measure} | {_cell(before)} | {_cell(after)} | |")
    return "\n".join(["## Quality before and after", "", *rows])
