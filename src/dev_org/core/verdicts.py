"""Per-criterion verdicts: what dev-org saw, what only the engine claims.

When a slice is done, each acceptance criterion gets one verdict on the
line under its own words (BOARD-R25, in the forms of GIT-R14): ``Checked:``
only where dev-org itself saw the test the engine named for the criterion
pass in local checks that passed as a whole, ``Claimed:`` where only the
engine says it is met, and ``Not met:`` or ``Unknown:`` for the rest.
This module is that decision and nothing else -- the evidence in, the
verdict and its evidence line out, plus the body rewrite that ticks
exactly the checked boxes. It knows no board and no engine: the caller
says what it observed, and the verdict never upgrades a claim into a
check.

A box a person ticked counts as ticked, never as checked (BOARD-R25):
:func:`tick_criteria_in_body` ticks the checked boxes and leaves every
other box exactly as it stands.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from dev_org.core.slice_parser import Criterion

_CRITERION_ITEM = re.compile(r"^- \[([ xX])\] ")


class VerdictKind(StrEnum):
    """The four verdicts a criterion can carry (BOARD-R25)."""

    CHECKED = "checked"
    CLAIMED = "claimed"
    NOT_MET = "not_met"
    UNKNOWN = "unknown"

    @property
    def label(self) -> str:
        """The word that opens the evidence line, colon included."""
        return {
            VerdictKind.CHECKED: "Checked:",
            VerdictKind.CLAIMED: "Claimed:",
            VerdictKind.NOT_MET: "Not met:",
            VerdictKind.UNKNOWN: "Unknown:",
        }[self]


@dataclass(frozen=True)
class CriterionEvidence:
    """What dev-org observed about the test named for one criterion.

    ``test_name`` is the test as the engine named it (a node id is fine;
    the evidence line shows the part after ``::``, GIT-R14).
    ``test_passed`` is what dev-org read in its own local checks: True,
    False, or None when the checks left no readable result for the test.
    ``local_checks_passed`` says whether those checks passed as a whole,
    which a ``Checked:`` verdict needs as well as the passing test.
    """

    test_name: str | None = None
    test_passed: bool | None = None
    test_found: bool = True
    report_present: bool = True
    checks_named_tests: bool = True
    local_checks_passed: bool = False


@dataclass(frozen=True)
class CriterionVerdict:
    """One criterion's verdict: its kind, its evidence line, its tick."""

    n: int
    text: str
    kind: VerdictKind
    evidence: str
    test_name: str | None = None

    @property
    def ticked(self) -> bool:
        """Whether this verdict ticks the criterion's box: checked only."""
        return self.kind is VerdictKind.CHECKED

    @property
    def label(self) -> str:
        """The word that opens the evidence line, colon included."""
        return self.kind.label


def display_test_name(name: str) -> str:
    """The test's name as the evidence line shows it: after the last ``::``."""
    tail = name.strip().rsplit("::", 1)[-1].strip()
    return tail or name.strip()


def verdict_for(n: int, text: str, evidence: CriterionEvidence) -> CriterionVerdict:
    """Judge one criterion from its evidence, in GIT-R14's forms.

    ``Checked:`` needs the whole chain -- a report, a named test found on
    the branch, that test seen passing, and the local checks passing as
    a whole. A passing test while the checks failed as a whole is
    ``Claimed:``. Everything else names why it is not met, or says the
    verdict is unknown when there was nothing readable to judge from.
    """
    shown = display_test_name(evidence.test_name) if evidence.test_name else None
    kind: VerdictKind
    line: str
    if not evidence.report_present:
        kind, line = VerdictKind.UNKNOWN, "Unknown: the engine left no report."
    elif not evidence.checks_named_tests:
        kind, line = VerdictKind.UNKNOWN, "Unknown: the checks name no tests."
    elif shown is None:
        kind, line = VerdictKind.NOT_MET, "Not met: no evidence was named."
    elif not evidence.test_found:
        kind, line = VerdictKind.NOT_MET, f"Not met: `{shown}` was not found."
    elif evidence.test_passed is None:
        kind, line = VerdictKind.UNKNOWN, "Unknown: the checks name no tests."
    elif not evidence.test_passed:
        kind, line = VerdictKind.NOT_MET, f"Not met: `{shown}` failed."
    elif evidence.local_checks_passed:
        kind, line = VerdictKind.CHECKED, f"Checked: `{shown}` passed."
    else:
        kind, line = VerdictKind.CLAIMED, f"Claimed: `{shown}` passed; the checks did not."
    return CriterionVerdict(n, text, kind, line, shown)


def verdicts_for(
    criteria: Sequence[Criterion],
    evidence_by_n: Mapping[int, CriterionEvidence],
) -> tuple[CriterionVerdict, ...]:
    """One verdict per criterion, in body order.

    A criterion with no evidence entry is judged as ``Unknown:`` -- the
    engine left no report dev-org could read for it -- never guessed at.
    """
    verdicts: list[CriterionVerdict] = []
    for criterion in criteria:
        evidence = evidence_by_n.get(criterion.n)
        if evidence is None:
            evidence = CriterionEvidence(report_present=False)
        verdicts.append(verdict_for(criterion.n, criterion.text, evidence))
    return tuple(verdicts)


def tick_criteria_in_body(body: str, verdicts: Sequence[CriterionVerdict]) -> str:
    """The body with the box of each checked criterion ticked, and no other.

    Only the ``## Acceptance criteria`` section is read, and its items are
    numbered in body order as BOARD-R4 numbers them. A box already ticked
    (by a person, or by an earlier run) stays ticked; no other box is
    touched, and no word of the body changes.
    """
    checked = {verdict.n for verdict in verdicts if verdict.ticked}
    lines = body.replace("\r\n", "\n").splitlines()
    in_criteria = False
    number = 0
    for index, line in enumerate(lines):
        if line.startswith("## "):
            in_criteria = line.rstrip() == "## Acceptance criteria"
            continue
        if not in_criteria:
            continue
        match = _CRITERION_ITEM.match(line)
        if match is None:
            continue
        number += 1
        if number in checked and match.group(1) == " ":
            lines[index] = line.replace("- [ ]", "- [x]", 1)
    text = "\n".join(lines)
    return f"{text}\n" if body.endswith("\n") and text else text


__all__ = [
    "CriterionEvidence",
    "CriterionVerdict",
    "VerdictKind",
    "display_test_name",
    "tick_criteria_in_body",
    "verdict_for",
    "verdicts_for",
]
