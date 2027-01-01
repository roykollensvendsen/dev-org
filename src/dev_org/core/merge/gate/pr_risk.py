"""A pull request's risk class, decided once for every merge pass (issue #1471).

The ``dev-org merge`` command and the loop's own merge pass both hand each
open pull request to the merge gates with a risk class. Both take it from
here: the risk classifier reads the changed paths and the labels, a
declaration in the pull request's body may raise the class but never lower
it, and the labels alone decide only when the classifier cannot.

A high-risk file whose change is only types, imports, docstrings and comments
does not count (issue #2975). A file whose change cannot be read does.

A pull request that is high only through migrations that add, and never
remove or rename, is marked ``review_by: supervisor`` (issue #4662).
"""

from __future__ import annotations

import contextlib
import logging
from typing import TYPE_CHECKING, Protocol, cast

from dev_org.core.merge.gate.ci_hold import changes_ci
from dev_org.core.merge.gate.risk import RiskClassifier
from dev_org.core.merge.steps.merge import higher_risk, risk_from_declaration, risk_from_labels
from dev_org.model.results.schema_change import is_migration, only_adds
from dev_org.model.results.type_only import first_real_change

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from dev_org.core.generation.switch.change_frame import RiskClass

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
    texts = _file_texts(reader, pr, risky)
    lines = _real_changes(risky, texts)
    counted = [path for path in paths if path not in risky or path in lines]
    risk = decided_risk(counted, labels, body)
    facts: dict[str, object] = {"risk": risk, "risk_rule": _rule_text(lines, counted, labels, body)}
    facts.update(_words_only_ci(risky, lines))
    if risk == "high" and _supervisor_reviews(counted, _adding_migrations(lines, texts), labels, body):
        facts["review_by"] = "supervisor"
    return facts


def _rule_text(
    lines: Mapping[str, int | None], counted: Sequence[str], labels: Sequence[str], body: str
) -> str:
    """The rule that set the class, and the first changed line of a high-risk file that counts."""
    if not lines:
        return deciding_rule(counted, labels, body)
    first, line = next(iter(lines.items()))
    where = f"its first changed line that counts is {line}" if line else "no changed line of it could be read"
    return f"{deciding_rule([first], labels, body)}, and {where}"


def _words_only_ci(risky: Sequence[str], lines: Mapping[str, int | None]) -> dict[str, object]:
    """The CI workflow files whose change is only comments, which the CI hold lets go (issue #4662)."""
    words = [path for path in risky if path not in lines and changes_ci([path])]
    return {"words_only_paths": words} if words else {}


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


def _adding_migrations(lines: Mapping[str, int | None], texts: Mapping[str, tuple[str, str]]) -> set[str]:
    """The migration files that were read and whose change only adds (issue #4662)."""
    read = (path for path, line in lines.items() if line is not None and is_migration(path))
    return {path for path in read if only_adds(path, *texts.get(path, ("", "")))}


def _supervisor_reviews(counted: Sequence[str], adding: set[str], labels: Sequence[str], body: str) -> bool:
    """Whether the class would not be high without the migrations that only add (issue #4662)."""
    rest = [path for path in counted if path not in adding]
    return bool(adding) and decided_risk(rest, labels, body) != "high"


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


__all__ = ["PrFileTexts", "decided_risk", "deciding_rule", "risk_facts"]
