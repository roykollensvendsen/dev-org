"""Whether each acceptance criterion is met: a delivery's evidence reading.

The runner hands these functions what they read: the working tree for the
engine's report and the JUnit results, the outcome record, and the branch
head. They read the evidence for each criterion (GIT-R14, GIT-R27) and turn
the outcome into the verdicts the merged issue is ticked with (GIT-R24).
"""

from __future__ import annotations

import ast
import json
import re
import xml.etree.ElementTree as ET
from contextlib import suppress
from dataclasses import dataclass
from typing import TYPE_CHECKING

from dev_org.core.delivery.checks.doc_criteria import branch_file_reader, with_doc_evidence
from dev_org.core.delivery.steps.delivery.engine_report import (
    EngineReport,
    parse_engine_report,
    unread_record,
)
from dev_org.model.board.lifecycle import AttemptOutcome, CriterionEvidence, criterion_evidence
from dev_org.model.results.cargo_results import is_rust_project, read_cargo_results
from dev_org.model.results.junit_results import junit_result_for, results_by_name
from dev_org.model.results.verdicts import (
    CriterionVerdict,
    VerdictKind,
    judged_line,
    named_document,
    unmet_by_engine,
)
from dev_org.model.slices.slice_parser import parse_slice

if TYPE_CHECKING:
    import pathlib
    from collections.abc import Callable


@dataclass(frozen=True)
class BranchHead:
    """The branch a delivery's evidence is read from, and how to read it.

    ``git`` runs git in the working tree; ``test_changed`` says whether a
    named test changed on the branch, or the branch only moves code;
    ``test_present`` says whether the branch head holds the named test.
    """

    git: Callable[..., str]
    name: str
    test_changed: Callable[[str], bool]
    test_present: Callable[[str], bool] = lambda _test: False


def criteria_unchanged(body: str, outcome: AttemptOutcome) -> bool:
    """Whether the issue's criteria still read as the outcome judged them.

    GIT-R24 step 2 ticks nothing when the issue's criteria changed after
    the PR body was written, so the tick matched by number stays honest.
    """
    judged = [" ".join(item.text.split()) for item in outcome.evidence]
    current = [" ".join(criterion.text.split()) for criterion in parse_slice(body).criteria]
    return judged == current


def ticked_verdicts(outcome: AttemptOutcome) -> list[CriterionVerdict]:
    """The outcome's evidence as verdicts, so only checked boxes are ticked.

    The verdict module owns the tick rule (``Checked:`` only, BOARD-R25);
    the runner hands it the same evidence it rendered in the PR body, so
    the box ticked after the merge is the same criterion the body showed
    checked — never a box a person ticked in the issue.
    """
    return [
        CriterionVerdict(
            n=item.n,
            text=item.text,
            kind=VerdictKind.CHECKED if item.ticked else VerdictKind.NOT_MET,
            evidence=item.evidence,
        )
        for item in outcome.evidence
    ]


def verdicts_from_outcome(outcome: AttemptOutcome) -> tuple[CriterionVerdict, ...]:
    """The GIT-R14 verdicts of the one outcome record (GIT-R24).

    The record's evidence lines already carry the words that name a verdict
    (``Checked:``, ``Claimed:``, ``Not met:``, ``Unknown:``); this re-reads
    them into the verdict objects the merged comment and body tick want, so
    the tick and the comment derive from the same single record.
    """
    kinds = {
        "Checked:": VerdictKind.CHECKED,
        "Claimed:": VerdictKind.CLAIMED,
        "Not met:": VerdictKind.NOT_MET,
        "Unknown:": VerdictKind.UNKNOWN,
    }
    verdicts: list[CriterionVerdict] = []
    for item in outcome.evidence:
        kind = next((choice for prefix, choice in kinds.items() if item.evidence.startswith(prefix)), None)
        if kind is None:
            continue
        verdicts.append(CriterionVerdict(n=item.n, text=item.text, kind=kind, evidence=item.evidence))
    return tuple(verdicts)


def read_engine_report(work_dir: pathlib.Path) -> EngineReport | None:
    """The engine's report (GIT-R27), or None for no report.

    The engine leaves ``.devorg/report.json`` of the shape
    ``dev-org.engine-report.v1`` at the end of its turn: the intent and
    what changed as sentences, the weakest points for the reviewer, and
    one test per criterion. Dev-org reads it and removes it, so the
    report is never committed; a file that is missing, does not parse,
    or is not the ``dev-org.engine-report.v1`` shape is "no report". A
    report that parses but names no criteria is an ``EngineReport`` with
    an empty criteria map, which is different from no report: its
    criteria read ``Not met`` (GIT-R13).
    """
    note = work_dir / ".devorg" / "report.json"
    try:
        raw = note.read_text(encoding="utf-8")
    except OSError:
        return None
    with suppress(OSError):
        note.unlink()  # best-effort; the read already happened
    try:
        return parse_engine_report(json.loads(raw))
    except ValueError:
        return None


def note_report_unread(
    report: EngineReport | None, *, ids: tuple[str, str, str], emit: Callable[[dict[str, object]], None]
) -> None:
    """Name in the trace each report field of a shape dev-org cannot read (issue #1431).

    ``ids`` are the task's, the attempt's and the issue's identifiers.
    """
    task_id, attempt_id, external_id = ids
    if record := unread_record(report, task_id=task_id, attempt_id=attempt_id, external_id=external_id):
        emit(record)


def read_junit_results(work_dir: pathlib.Path) -> dict[str, str] | None:
    """Each test's result from the checks' ``.devorg/junit.xml`` (GIT-R27), or None.

    dev-org reads it itself, never the engine's word; no readable tests is None.
    When the checks left no such file, the text a cargo check printed is
    read instead, so a Rust project's tests are evidence too (issue #3171).
    A Rust project always reads the cargo output, the same choice its brief
    makes (issue #3205).
    """
    note = work_dir / ".devorg" / "junit.xml"
    if is_rust_project(work_dir) or not note.exists():
        return read_cargo_results(work_dir)
    try:
        tree = ET.fromstring(note.read_text(encoding="utf-8"))  # noqa: S314 - the checks wrote this file
    except OSError, ET.ParseError:
        return None
    return results_by_name(tree) or None


def _checks_passed(verification: dict[str, object]) -> bool:
    """Whether the local checks ran and every one of them passed."""
    raw_results = verification.get("results", [])
    return (
        bool(raw_results)
        and isinstance(raw_results, list)
        and all(isinstance(raw, dict) and raw.get("passed") for raw in raw_results)
    )


def criterion_evidence_lines(
    issue: dict[str, object],
    *,
    report: EngineReport | None,
    verification: dict[str, object],
    junit: dict[str, str] | None,
    head: BranchHead,
) -> tuple[CriterionEvidence, ...]:
    """One evidence line per criterion of the issue (GIT-R14).

    The criteria are the issue's words, read with the one BOARD-R4
    parser; an issue naming none has no evidence lines and its outcome
    rests on the checks alone. A named test is read from the JUnit file
    and the diff; a named file and phrase from the branch head.
    """
    form = parse_slice(str(issue.get("body") or ""))
    criteria = form.criteria
    if not criteria:
        return ()
    checks_passed = _checks_passed(verification)
    engine_unmet = unmet_by_engine(engine_words(report))
    evidence: list[CriterionEvidence] = []
    for criterion in criteria:
        named = (report.criteria if report is not None else {}).get(str(criterion.n)) or None
        result, changed = named_test_result(named, junit, head)
        line = criterion_evidence(
            criterion.n,
            criterion.text,
            report_present=report is not None,
            named_test=named,
            junit_present=junit is not None,
            test_result=result,
            test_changed=changed,
            local_checks_passed=checks_passed,
            read_file=branch_file_reader(head.git, head.name),
        )
        read = with_doc_evidence(
            with_non_test_line(line, named),
            git=head.git,
            branch=head.name,
            passed=checks_passed,
            expected=form.expected_files,
        )
        judged = judged_line(read.n, read.text, read.evidence, engine_unmet)
        evidence.append(CriterionEvidence(n=read.n, text=read.text, evidence=judged))
    return tuple(evidence)


def named_test_result(
    named: str | None, junit: dict[str, str] | None, head: BranchHead
) -> tuple[str | None, bool]:
    """The named test's local result, and whether it counts as on the branch (issue #4334).

    A test the local results do not hold but the branch head contains was
    skipped here without a trace, not lost, so it counts as on the branch
    and its line says skipped; only a test absent from both is not found.
    """
    if named is None:
        return None, False
    result = junit_result_for(named, junit) or junit_result_for(named.rsplit("::", 1)[-1], junit)
    on_branch = head.test_changed(named) or (result is None and head.test_present(named))
    return result, on_branch


#: A test's node id: ``path::name`` (a class may stand between), or a bare function name.
_TEST_NAME = re.compile(r"^(?:[\w./-]+::)*[A-Za-z_]\w*(?:\[[^\]\s]*\])?$")

#: A file path with no test named in it: one word holding a ``/`` or an extension.
_FILE_PATH = re.compile(r"^[\w./-]*(?:/[\w.-]+|\.\w+)$")

SENTENCE_LINE = "Not met: the evidence is a sentence, not a test."


def non_test_line(named: str) -> str | None:
    """The line for evidence that names a file or a sentence, not a test (issue #2504).

    A file and a quoted phrase is a document's evidence and is read
    elsewhere; a test's node id is read from the results. Anything else
    would read as a missing test, so it gets a line saying what it is.
    """
    shown = named.strip().strip("`").strip()
    if named_document(named) is not None or _TEST_NAME.match(shown):
        return None
    if _FILE_PATH.match(shown):
        return f"Not met: {shown} is a file, not a test: name the test function that proves the criterion."
    return SENTENCE_LINE


def with_non_test_line(line: CriterionEvidence, named: str | None) -> CriterionEvidence:
    """The criterion's line, replaced when its evidence names a file or a sentence."""
    replaced = non_test_line(named) if named else None
    if replaced is None:
        return line
    return CriterionEvidence(n=line.n, text=line.text, evidence=replaced)


def engine_words(report: EngineReport | None) -> tuple[str, ...]:
    """The engine's own sentences: its intent, what changed, and the reviewer's points."""
    if report is None:
        return ()
    return (*report.intent, *report.changed, *report.weak_points)


def changed_line_ranges(diff: str) -> list[tuple[int, int]]:
    """The new-file line ranges a ``--unified=0`` diff adds or changes."""
    ranges: list[tuple[int, int]] = []
    for match in re.finditer(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@", diff, re.MULTILINE):
        start = int(match.group(1))
        count = int(match.group(2)) if match.group(2) is not None else 1
        if count:
            ranges.append((start, start + count - 1))
    return ranges


def named_test_range(path: pathlib.Path, test_name: str) -> tuple[int, int] | None:
    """The line range of one test function in ``path``, or None if absent.

    For a Python file the range is the function's own lines, read with the
    AST. For any other file it is the line that names the test and the
    lines indented under it. A test the branch does not contain has no
    range, and so cannot have been changed on the branch.
    """
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return None
    if path.suffix == ".py":
        try:
            tree = ast.parse("\n".join(lines))
        except SyntaxError:
            tree = None
        if tree is not None:
            for node in ast.walk(tree):
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == test_name:
                    return (node.lineno, node.end_lineno or node.lineno)
            return None
    return _text_test_range(lines, test_name)


def branch_holds_test(work_dir: pathlib.Path, nodeid: str) -> bool:
    """Whether the working tree holds the test ``<path>::<test>`` names (issue #4334)."""
    path, sep, test_ref = nodeid.partition("::")
    test_name = test_ref.rsplit("::", 1)[-1].split("[", 1)[0].strip()
    if not sep or not path or not test_name:
        return False
    return named_test_range(work_dir / path, test_name) is not None


def _text_test_range(lines: list[str], test_name: str) -> tuple[int, int] | None:
    """The named test's lines in a non-Python file, by its indented block."""
    for index, line in enumerate(lines):
        if test_name not in line:
            continue
        indent = len(line) - len(line.lstrip())
        end = index + 1
        while end < len(lines):
            following = lines[end]
            if following.strip() and len(following) - len(following.lstrip()) <= indent:
                break
            end += 1
        return (index + 1, end)
    return None
