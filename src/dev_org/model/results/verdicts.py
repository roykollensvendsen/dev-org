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

    from dev_org.model.slices.slice_parser import Criterion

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


#: The opening words of the line for a test the local run skipped (issue #1289).
SKIPPED_HERE = "Skipped here:"


def skipped_here_line(shown: str, reason: str) -> str:
    """The evidence line for a named test this machine skipped: CI decides it.

    A test that needs something this machine lacks (a database, a scanner)
    has no local result, which is not the same as a test that is missing.
    The line names the skip as a skip, with its reason (issue #1589).
    """
    return f"{SKIPPED_HERE} `{shown}` was skipped: {reason}; CI decides."


def ci_waiting_line(lines: Sequence[tuple[int, str]]) -> str | None:
    """The body line naming the criteria a skip left for CI, or None when there are none (issue #2461).

    ``lines`` holds each criterion's number and evidence line. A skipped
    criterion stays unticked, and this line says it waits on CI rather than failed.
    """
    waiting = [str(n) for n, line in lines if line.startswith(SKIPPED_HERE)]
    if not waiting:
        return None
    word = "criterion" if len(waiting) == 1 else "criteria"
    return (
        f"Waiting on CI: {word} {', '.join(waiting)}, skipped on this machine; a retry does not count them."
    )


def unchanged_passed_line(shown: str) -> str:
    """The line for a named test that passed although the branch left it alone (issue #1689).

    A test already on main can prove its criterion as it stands, so it
    counts as evidence; the line says the branch did not change it.
    """
    return f"Checked: `{shown}` passed (unchanged on this branch)."


#: The skip reason for a test the branch changes that the local run never reported (issue #1589).
NOT_RUN_HERE = "the local run did not report it"


def unreported_line(shown: str, *, changed_on_branch: bool) -> str:
    """The line for a named test the local results do not hold (issue #1589).

    A test the branch changes exists, so the local run skipped it without a
    trace and CI decides; a test absent from the branch as well is missing.
    """
    if changed_on_branch:
        return skipped_here_line(shown, NOT_RUN_HERE)
    return f"Not met: `{shown}` was not found."


_NAMED_DOCUMENT = re.compile(
    r"^\s*`?(?P<path>[\w./-]+\.\w+)`?\s*(?:::|:|,)?\s*"
    r"(?:\"(?P<plain>[^\"]+)\"|“(?P<curly>[^”]+)”)\s*\.?\s*$"
)


@dataclass(frozen=True)
class NamedDocument:
    """A file and the quoted phrase it must hold, named in place of a test."""

    path: str
    phrase: str


def named_document(named: str) -> NamedDocument | None:
    """The file and phrase an engine named for a criterion, or None for a test.

    The engine may prove a documentation criterion by naming a file and a
    quoted phrase -- ``docs/guide.md "Run the checks first"`` -- instead
    of a test. A test's node id carries no quoted phrase, so it is never
    read as one.
    """
    match = _NAMED_DOCUMENT.match(named)
    if match is None:
        return None
    phrase = (match.group("plain") or match.group("curly") or "").strip()
    if not phrase:
        return None
    return NamedDocument(path=match.group("path"), phrase=phrase)


def _flat(value: str) -> str:
    return " ".join(value.split())


def document_evidence_line(
    document: NamedDocument,
    content: str | None,
    *,
    local_checks_passed: bool,
) -> str:
    """The evidence line for a file and phrase, read from the branch head.

    ``content`` is the file as the branch head holds it, or None when the
    head has no such file. The phrase is matched with its whitespace
    flattened, so a sentence wrapped over two lines still counts.
    """
    shown = f'"{document.phrase}"'
    if content is None or _flat(document.phrase) not in _flat(content):
        return f"Not met: {shown} is not in {document.path}."
    if not local_checks_passed:
        return f"Claimed: {shown} is in {document.path}; the checks did not pass."
    return f"Checked: {shown} is in {document.path}."


_ORDINALS = ("first", "second", "third", "fourth", "fifth", "sixth", "seventh", "eighth", "ninth", "tenth")
_ORDINAL_REF = re.compile(r"\b(" + "|".join(_ORDINALS) + r")\s+(?:acceptance\s+)?criterion\b", re.IGNORECASE)
_NUMBER_REF = re.compile(
    r"\b(?:acceptance\s+)?criteri(?:on|a)\s+(?:no\.\s*|number\s+|#)?(\d+)\b", re.IGNORECASE
)
_NOT_MET = re.compile(r"\bnot\s+(?:yet\s+|fully\s+)?met\b|\bunmet\b|\bnot\s+satisfied\b", re.IGNORECASE)
_CLAUSE_END = re.compile(r"(?<=[.;!?])\s+|\n+")


def _criteria_named(clause: str) -> set[int]:
    """The criterion numbers one clause names, by ordinal or by number."""
    named = {_ORDINALS.index(match.group(1).lower()) + 1 for match in _ORDINAL_REF.finditer(clause)}
    named.update(int(match.group(1)) for match in _NUMBER_REF.finditer(clause))
    return named


def unmet_by_engine(texts: Sequence[str]) -> frozenset[int]:
    """The criterion numbers the engine's own words say are not met (issue #2430).

    ``texts`` are the engine's sentences: its report's intent, what changed,
    and the points the reviewer should push on. A sentence that names a
    criterion ("the first criterion", "criterion 1") and says it is not met
    marks that criterion, so dev-org never ticks what the engine disowns.
    """
    unmet: set[int] = set()
    for text in texts:
        for clause in _CLAUSE_END.split(text):
            if _NOT_MET.search(clause):
                unmet.update(_criteria_named(clause))
    return frozenset(unmet)


def engine_unmet_line(n: int) -> str:
    """The evidence line for a criterion the engine itself says is not met."""
    return f"Not met: the engine's report says criterion {n} is not met."


_LIMIT_WORD = r"(?:under|within|below|less\s+than|at\s+most|no\s+more\s+than|faster\s+than|<=?)"
_TIME_UNITS = r"(?:ms|milliseconds?|s|secs?|seconds?|mins?|minutes?|h|hours?)"
_SIZE_UNITS = r"(?:bytes?|[kmgt]i?b|kilobytes?|megabytes?|gigabytes?)"
_TIME_LIMIT = re.compile(rf"{_LIMIT_WORD}\s*(\d+(?:\.\d+)?)\s*{_TIME_UNITS}\b", re.IGNORECASE)
_SIZE_LIMIT = re.compile(rf"{_LIMIT_WORD}\s*(\d+(?:\.\d+)?)\s*{_SIZE_UNITS}\b", re.IGNORECASE)
_TIME_MEASURE = re.compile(
    rf"\d+(?:\.\d+)?[\s_]*{_TIME_UNITS}(?![a-z])|elapsed|duration|wall[\s_-]?(?:clock|time)|latency|runtime|timing",
    re.IGNORECASE,
)
_SIZE_MEASURE = re.compile(rf"\d+(?:\.\d+)?[\s_]*{_SIZE_UNITS}(?![a-z])|size|footprint", re.IGNORECASE)
_SHOWN_EVIDENCE = re.compile(r"`([^`]+)`|\"([^\"]+)\"")


@dataclass(frozen=True)
class MeasuredLimit:
    """A limit a criterion states, such as "under 20 seconds", and how to see it measured."""

    phrase: str
    measure: re.Pattern[str]


def measured_limit(text: str) -> MeasuredLimit | None:
    """The time or size limit a criterion's words state, or None when it states none."""
    for limit, measure in ((_TIME_LIMIT, _TIME_MEASURE), (_SIZE_LIMIT, _SIZE_MEASURE)):
        match = limit.search(text)
        if match is not None:
            return MeasuredLimit(phrase=" ".join(match.group(0).split()), measure=measure)
    return None


def names_measured_value(line: str, limit: MeasuredLimit) -> bool:
    """Whether the evidence an evidence line names (a test, a phrase) speaks of the measure."""
    shown = [first or second for first, second in _SHOWN_EVIDENCE.findall(line)]
    return any(limit.measure.search(item) for item in shown)


def measured_limit_line(line: str, text: str) -> str:
    """A ``Checked:`` line downgraded when its evidence never measures the stated limit (issue #2430).

    A criterion that states a measured limit is ticked only by evidence that
    names the measured value; a passing test about something else is not
    enough. Any other line comes back unchanged.
    """
    limit = measured_limit(text)
    if limit is None or not line.startswith("Checked:") or names_measured_value(line, limit):
        return line
    shown = line.removeprefix("Checked:").strip().rstrip(".")
    return f'Not met: {shown}, but no evidence names the measured value for "{limit.phrase}".'


def judged_line(n: int, text: str, line: str, engine_unmet: frozenset[int]) -> str:
    """The evidence line after the engine's own word and the measured limit have their say."""
    if n in engine_unmet:
        return line if line.startswith("Not met:") else engine_unmet_line(n)
    return measured_limit_line(line, text)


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


def _criterion_line_indexes(lines: Sequence[str]) -> list[int]:
    """Where the criteria stand among a body's lines, in body order."""
    indexes: list[int] = []
    in_criteria = False
    for index, line in enumerate(lines):
        if line.startswith("## "):
            in_criteria = line.rstrip() == "## Acceptance criteria"
        elif in_criteria and _CRITERION_ITEM.match(line):
            indexes.append(index)
    return indexes


def _ticked_line(line: str) -> str:
    """A criterion's line with its box ticked; one already ticked comes back as it was."""
    open_box = "- [ ]"
    return f"- [x]{line.removeprefix(open_box)}" if line.startswith(open_box) else line


def tick_criteria_in_body(body: str, verdicts: Sequence[CriterionVerdict]) -> str:
    """The body with the box of each checked criterion ticked, and no other.

    Only the ``## Acceptance criteria`` section is read, and its items are
    numbered in body order as BOARD-R4 numbers them. A box already ticked
    (by a person, or by an earlier run) stays ticked; no other box is
    touched, and no word of the body changes.
    """
    checked = {verdict.n for verdict in verdicts if verdict.ticked}
    lines = body.replace("\r\n", "\n").splitlines()
    for number, index in enumerate(_criterion_line_indexes(lines), start=1):
        if number in checked:
            lines[index] = _ticked_line(lines[index])
    text = "\n".join(lines)
    return f"{text}\n" if body.endswith("\n") and text else text


__all__ = [
    "SKIPPED_HERE",
    "CriterionEvidence",
    "CriterionVerdict",
    "MeasuredLimit",
    "NamedDocument",
    "VerdictKind",
    "ci_waiting_line",
    "display_test_name",
    "document_evidence_line",
    "engine_unmet_line",
    "judged_line",
    "measured_limit",
    "measured_limit_line",
    "named_document",
    "names_measured_value",
    "skipped_here_line",
    "tick_criteria_in_body",
    "unmet_by_engine",
    "unreported_line",
    "verdict_for",
    "verdicts_for",
]
