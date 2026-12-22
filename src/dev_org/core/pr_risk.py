"""A pull request's risk class, decided once for every merge pass (issue #1471).

The ``dev-org merge`` command and the loop's own merge pass both hand each
open pull request to the merge gates with a risk class. Both take it from
here: the risk classifier reads the changed paths and the labels, a
declaration in the pull request's body may raise the class but never lower
it, and the labels alone decide only when the classifier cannot.

A high-risk file whose change is only types, imports, docstrings and comments
does not count (issue #2975). A file whose change cannot be read does.
"""

from __future__ import annotations

import contextlib
import logging
from typing import TYPE_CHECKING, Protocol, cast

from dev_org.core.merge import higher_risk, risk_from_declaration, risk_from_labels
from dev_org.core.risk import RiskClassifier
from dev_org.core.type_only import first_real_change

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from dev_org.core.change_frame import RiskClass

_LOG = logging.getLogger(__name__)


class PrFileTexts(Protocol):
    """Whoever can read the texts of a pull request's files."""

    def pr_file_texts(self, *, pr: str, paths: Sequence[str]) -> Mapping[str, tuple[str, str]]:
        """Each named file's text before and after the pull request; empty on a side without the file."""
        ...


def risk_facts(
    reader: PrFileTexts, pr: str, *, paths: Sequence[str], labels: Sequence[str], body: str
) -> dict[str, object]:
    """The ``risk`` and ``risk_rule`` a merge snapshot carries, from what the pull request really changes.

    ``reader`` is asked only about high-risk files.
    """
    risky = [path for path in paths if RiskClassifier().classify(paths=[path], labels=[]) == "high"]
    lines = _real_changes(risky, _file_texts(reader, pr, risky))
    counted = [path for path in paths if path not in risky or path in lines]
    risk = decided_risk(counted, labels, body)
    if not lines:
        return {"risk": risk, "risk_rule": deciding_rule(counted, labels, body)}
    first, line = next(iter(lines.items()))
    where = f"its first changed line that counts is {line}" if line else "no changed line of it could be read"
    return {"risk": risk, "risk_rule": f"{deciding_rule([first], labels, body)}, and {where}"}


def _file_texts(reader: PrFileTexts, pr: str, paths: Sequence[str]) -> Mapping[str, tuple[str, str]]:
    """The files' texts before and after, or none when they cannot be read."""
    if not paths:
        return {}
    try:
        return reader.pr_file_texts(pr=pr, paths=paths)
    except Exception as error:  # noqa: BLE001 - an unread change keeps its class
        _LOG.warning("the high-risk files of PR #%s could not be read: %s", pr, error)
        return {}


def _real_changes(paths: Sequence[str], texts: Mapping[str, tuple[str, str]]) -> dict[str, int | None]:
    """Each file that changes more than types and words, with its first such line; None when unknown."""
    changes: dict[str, int | None] = {}
    for path in paths:
        before, after = texts.get(path, ("", ""))
        line = first_real_change(path, before, after)
        # Equal texts explain nothing: the file was not read, or something else about it changed.
        if line is not None or before == after:
            changes[path] = line
    return changes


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


__all__ = ["PrFileTexts", "decided_risk", "deciding_rule", "label_names", "risk_facts"]
