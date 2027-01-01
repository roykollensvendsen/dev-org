"""A synthetic scenario: a test project's backlog of known rig faults, and its reset (issue #1347).

A scenario file names one issue per fault class seen on the rig, each with
its body, its labels and the outcome a healthy rig reaches on it. ``reset``
brings a test project back to the start: it closes the open pull requests
and issues, deletes the ``devorg/`` branches, and files the scenario's
issues again, in file order. Before it changes anything it checks that the
project holds the prepared change of every case that should merge.

The core knows only the ``ScenarioBoard`` contract; the caller picks the
adapter (the ``gh`` one in ``dev_org.adapters.gateway.scenario.board``, or a stand-in
in the tests).
"""

from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from pathlib import Path

#: The outcomes a scenario case may expect. ``refused`` needs a named reason.
OUTCOMES = frozenset({"merged", "split", "refused", "merged-after-retry", "stopped"})

#: The branch prefix dev-org's deliveries push to; reset deletes these.
BRANCH_PREFIX = "devorg/"

#: Where a test project keeps the prepared change of a case, by the case's key.
SOLUTION_PREFIX = "solutions/"

#: The outcomes that need a prepared change to merge.
MERGING_OUTCOMES = frozenset({"merged", "merged-after-retry"})

#: A reference in a body to an earlier case, filled with its issue number.
_REF = re.compile(r"\{issue:([a-z0-9-]+)\}")

#: A case whose first attempt applies the broken change ``solutions/<key>-broken``.
_RED_FIRST = re.compile(r"^\s*Scripted:\s*red-first\s*$", re.IGNORECASE | re.MULTILINE)


class ScenarioError(ValueError):
    """A scenario file that cannot be read as a scenario."""


class MissingSolutionsError(RuntimeError):
    """A test project that lacks prepared changes; reset stopped before any write."""

    def __init__(self, missing: list[str]) -> None:
        """Name every missing branch."""
        super().__init__(f"nothing was changed; missing prepared branches: {', '.join(missing)}")


@dataclass(frozen=True)
class ScenarioCase:
    """One issue of the scenario and the outcome a healthy rig reaches on it."""

    key: str
    title: str
    body: str
    labels: tuple[str, ...]
    outcome: str
    reason: str = ""


@dataclass(frozen=True)
class Scenario:
    """A named list of cases, filed in this order."""

    name: str
    cases: tuple[ScenarioCase, ...]


class ScenarioBoard(Protocol):
    """What reset needs from a test project's board and Git host."""

    def open_pull_requests(self) -> list[str]:
        """The numbers of the open pull requests."""
        ...

    def close_pull_request(self, number: str) -> None:
        """Close one pull request without merging it."""
        ...

    def open_issues(self) -> list[str]:
        """The numbers of the open issues."""
        ...

    def close_issue(self, number: str) -> None:
        """Close one issue."""
        ...

    def branches(self) -> list[str]:
        """The names of the remote branches."""
        ...

    def delete_branch(self, name: str) -> None:
        """Delete one remote branch."""
        ...

    def ensure_label(self, name: str) -> None:
        """Make sure a label exists, so an issue can carry it."""
        ...

    def file_issue(self, *, title: str, body: str, labels: tuple[str, ...]) -> str:
        """File one issue and return its number."""
        ...


@dataclass
class ResetReport:
    """What reset did, for the command to print."""

    closed_prs: list[str] = field(default_factory=list)
    closed_issues: list[str] = field(default_factory=list)
    deleted_branches: list[str] = field(default_factory=list)
    filed: dict[str, str] = field(default_factory=dict)


def load_scenario(path: Path) -> Scenario:
    """Read and check a scenario file; raise ``ScenarioError`` on a bad one."""
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as error:
        msg = f"cannot read scenario {path}: {error}"
        raise ScenarioError(msg) from error
    return parse_scenario(data)


def parse_scenario(data: dict[str, object]) -> Scenario:
    """Build a scenario from parsed TOML, checking every case."""
    raw_cases = data.get("case")
    if not isinstance(raw_cases, list) or not raw_cases:
        msg = "a scenario needs at least one [[case]]"
        raise ScenarioError(msg)
    cases: list[ScenarioCase] = []
    for raw in raw_cases:
        case = _parse_case(raw, known={c.key for c in cases})
        cases.append(case)
    return Scenario(name=str(data.get("name", "scenario")), cases=tuple(cases))


def _parse_case(raw: object, *, known: set[str]) -> ScenarioCase:
    """One ``[[case]]`` table as a case; earlier keys are the only ones a body may name.

    The checks run in this order, so a case with two faults is refused for the first.
    """
    if not isinstance(raw, dict):
        msg = "each [[case]] must be a table"
        raise ScenarioError(msg)
    key = str(raw.get("key", ""))
    _check_texts(key, raw)
    if key in known:
        msg = f"case {key}: the key is used twice"
        raise ScenarioError(msg)
    reason = str(raw.get("reason", ""))
    _check_outcome(key, raw["outcome"], reason)
    _check_references(key, raw["body"], known)
    return ScenarioCase(
        key=key,
        title=raw["title"],
        body=raw["body"],
        labels=_read_labels(key, raw.get("labels", [])),
        outcome=raw["outcome"],
        reason=reason,
    )


def _check_texts(key: str, raw: dict[str, object]) -> None:
    """Refuse a case that lacks one of the texts every case needs."""
    for name in ("key", "title", "body", "outcome"):
        if not isinstance(raw.get(name), str) or not raw[name]:
            msg = f"case {key or '?'}: {name} is missing"
            raise ScenarioError(msg)


def _check_outcome(key: str, outcome: str, reason: str) -> None:
    """Refuse an unknown outcome, and a refusal that names no reason."""
    if outcome not in OUTCOMES:
        msg = f"case {key}: outcome {outcome!r} is not one of {', '.join(sorted(OUTCOMES))}"
        raise ScenarioError(msg)
    if outcome == "refused" and not reason:
        msg = f"case {key}: a refused case must name its reason"
        raise ScenarioError(msg)


def _check_references(key: str, body: str, known: set[str]) -> None:
    """Refuse a body that names a case not filed before this one."""
    for ref in _REF.findall(body):
        if ref not in known:
            msg = f"case {key}: the body names {ref}, which is not an earlier case"
            raise ScenarioError(msg)


def _read_labels(key: str, labels: object) -> tuple[str, ...]:
    """The case's labels; refuse anything but a list of names."""
    if not isinstance(labels, list) or not all(isinstance(label, str) for label in labels):
        msg = f"case {key}: labels must be a list of names"
        raise ScenarioError(msg)
    return tuple(labels)


def fill_body(body: str, filed: dict[str, str]) -> str:
    """The body with each ``{issue:key}`` replaced by that case's ``#number``."""
    return _REF.sub(lambda match: f"#{filed[match.group(1)]}", body)


def missing_solutions(board: ScenarioBoard, scenario: Scenario) -> list[str]:
    """The prepared branches the scenario needs and the test project lacks, in file order."""
    present = set(board.branches())
    needed = [name for case in scenario.cases if case.outcome in MERGING_OUTCOMES for name in _prepared(case)]
    return [name for name in needed if name not in present]


def _prepared(case: ScenarioCase) -> list[str]:
    """The branches a merging case needs: its change, and for ``red-first`` the broken one."""
    branch = SOLUTION_PREFIX + case.key
    if _RED_FIRST.search(case.body):
        return [branch, f"{branch}-broken"]
    return [branch]


def reset(board: ScenarioBoard, scenario: Scenario) -> ResetReport:
    """Bring the test project back to the start and file the scenario again.

    Raises ``MissingSolutionsError``, with nothing written, when a case that
    should merge has no prepared change: it could only fail later, as a
    delivery that looks like a fault in dev-org.
    """
    missing = missing_solutions(board, scenario)
    if missing:
        raise MissingSolutionsError(missing)
    report = ResetReport()
    for number in board.open_pull_requests():
        board.close_pull_request(number)
        report.closed_prs.append(number)
    for number in board.open_issues():
        board.close_issue(number)
        report.closed_issues.append(number)
    for name in board.branches():
        if name.startswith(BRANCH_PREFIX):
            board.delete_branch(name)
            report.deleted_branches.append(name)
    for label in sorted({label for case in scenario.cases for label in case.labels}):
        board.ensure_label(label)
    for case in scenario.cases:
        body = fill_body(case.body, report.filed)
        report.filed[case.key] = board.file_issue(title=case.title, body=body, labels=case.labels)
    return report
