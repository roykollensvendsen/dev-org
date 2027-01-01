"""The iteration report: one JSON document and the numbers it carries.

Implements GEN-R6 and GEN-R42 of the generations page. An iteration ends
with a report, written to ``iterations/<n>/report.json`` and printed as
``report.txt`` from it: the version it took in, what the loop delivered,
what the specification gained, and what still waits on the owner. Every
number a source could not give is ``unknown``, never zero (GEN-R6).

The document's shape is fixed by the page: ``schema`` is
``dev-org.iteration-report.v1``, and its fields are ``iteration``,
``generation``, ``written_at``, ``written_from``, ``say``, ``period``,
``specification``, ``decisions``, ``slices``, ``deliveries``,
``stopped_most``, ``step_ins``, ``examples``, ``blind_test``, ``defects``,
``proposals`` and ``needs_you``. A count is an object such as ``{"value": 64, "was": 46}``:
``was`` is left out when the report before has no such count, and is
``null`` when it said ``unknown``.

This folder owns the shape (:mod:`.model`), the fold of the log into the
delivery numbers (:mod:`.totals`), the printed page (:mod:`.text`), and,
here, the reading and writing of the files. :mod:`.iteration_close`
decides when it is written. It is core policy over dev-org's own records:
it reads the log record type and the defect and proposal contracts, never
a board, GitHub or an engine. Every name callers used from the old single
module is re-exported here.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING

from dev_org.core.observe.report.report.defects import DefectError, DefectStore
from dev_org.core.observe.report.report.model import (
    ITERATIONS_DIR,
    NARROW,
    REPORT_JSON,
    REPORT_SCHEMA,
    REPORT_TEXT,
    BlindTest,
    Count,
    Decisions,
    Defects,
    Deliveries,
    Examples,
    Need,
    Period,
    Proposals,
    Ratio,
    Report,
    Slices,
    SpecificationVersion,
    StoppedMost,
    Was,
    _str,
)
from dev_org.core.observe.report.report.text import (
    ReportTextError,
    pull_request_body,
    render,
    render_needs_you,
)
from dev_org.core.observe.report.report.totals import DeliveryTotals, delivery_totals

if TYPE_CHECKING:
    from pathlib import Path

__all__ = [
    "ITERATIONS_DIR",
    "NARROW",
    "REPORT_JSON",
    "REPORT_SCHEMA",
    "REPORT_TEXT",
    "BlindTest",
    "Count",
    "Decisions",
    "Defects",
    "Deliveries",
    "DeliveryTotals",
    "Examples",
    "Need",
    "Period",
    "Proposals",
    "Ratio",
    "Report",
    "ReportFiles",
    "ReportTextError",
    "Slices",
    "SpecificationVersion",
    "StoppedMost",
    "Was",
    "delivery_totals",
    "iteration_dir",
    "pull_request_body",
    "read_blind_test",
    "read_defects",
    "read_examples",
    "read_open_decisions",
    "read_report",
    "render",
    "render_needs_you",
    "report_before",
    "write_report",
]

# -- writing and reading the document ------------------------------------


def iteration_dir(root: Path, iteration: int) -> Path:
    """The folder of one iteration: ``<root>/iterations/<n>``."""
    return root / ITERATIONS_DIR / str(iteration)


@dataclass(frozen=True)
class ReportFiles:
    """What :func:`write_report` wrote: the page always, the document if whole."""

    json: Path | None
    text: Path


def write_report(root: Path, report: Report) -> ReportFiles:
    """Write the report under ``iterations/<n>/`` and say which files it wrote.

    GEN-R6: the document is written only when the report is complete; an
    unreadable source leaves the printed page standing in for it (GEN-E11).
    The page is printed from the same model, never from another account.
    """
    folder = iteration_dir(root, report.iteration)
    folder.mkdir(parents=True, exist_ok=True)
    text_path = folder / REPORT_TEXT
    text_path.write_text(render(report), encoding="utf-8")
    json_path: Path | None = None
    if report.complete:
        json_path = folder / REPORT_JSON
        json_path.write_text(
            json.dumps(report.to_dict(), indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
    return ReportFiles(json=json_path, text=text_path)


def read_report(path: Path) -> Report | None:
    """Read one ``report.json``; ``None`` when it is missing or unreadable."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except OSError, ValueError:
        return None
    return Report.from_dict(data) if isinstance(data, Mapping) else None


def report_before(root: Path, iteration: int, *, parent_root: Path | None = None) -> Report | None:
    """The newest earlier report in the chain of generations, in either repository.

    The chain is the numbered folders under ``iterations/``: the newest
    folder below ``iteration`` wins. For iteration 1 of a build there is
    none in the new repository, so the parent's newest report is the one
    the build compares with (GEN-R6).
    """
    own = _newest_below(root, iteration)
    if own is not None or iteration != 1 or parent_root is None:
        return own
    return _newest_below(parent_root, iteration)


def _newest_below(root: Path, iteration: int) -> Report | None:
    """The newest readable report in ``root`` from a folder below ``iteration``."""
    folder = root / ITERATIONS_DIR
    if not folder.is_dir():
        return None
    numbers = [
        int(child.name)
        for child in folder.iterdir()
        if child.is_dir() and child.name.isdigit() and int(child.name) < iteration
    ]
    for number in sorted(numbers, reverse=True):
        report = read_report(folder / str(number) / REPORT_JSON)
        if report is not None:
            return report
    return None


# -- sources of the specification's counts --------------------------------


_EXAMPLE_STATUS = re.compile(r"Status:\s*(target|built)\b")
_DECISION_ROW = re.compile(r"^\|\s*\[?(OD-[A-Z]+-\d+)\]?")


def read_examples(root: Path) -> Examples | None:
    """Count the specification's examples by status, or ``None`` if unreadable.

    Reads every page under ``spec/`` and takes each example's own
    ``Status:`` line inside its block. GEN-R42 prints the count of
    ``target`` examples, which should fall.
    """
    spec = root / "spec"
    if not spec.is_dir():
        return None
    try:
        pages = sorted(spec.rglob("*.md"))
    except OSError:
        return None
    if not pages:
        return None
    target = built = 0
    for page in pages:
        counted = _count_page_examples(page)
        if counted is None:
            return None
        page_target, page_built = counted
        target += page_target
        built += page_built
    return Examples(built=Count(value=built), target=Count(value=target))


def _count_page_examples(page: Path) -> tuple[int, int] | None:
    """One page's examples, target and built, or ``None`` when it cannot be read."""
    try:
        lines = page.read_text(encoding="utf-8").splitlines()
    except OSError, UnicodeDecodeError:
        return None
    target = built = 0
    in_example = False
    for line in lines:
        if line.startswith("**Example "):
            in_example = True
        elif in_example and (not line.strip() or line.startswith("```")):
            in_example = False
        if not in_example:
            continue
        match = _EXAMPLE_STATUS.search(line)
        if match:
            if match.group(1) == "target":
                target += 1
            else:
                built += 1
    return target, built


def read_open_decisions(root: Path) -> Count:
    """Count the open decisions collected on ``spec/open-decisions.md``.

    A decision row starts with its identifier in the first cell. The page
    only collects; each decision is stated on its own page. A page that
    cannot be read gives ``unknown``, never zero.
    """
    page = root / "spec" / "open-decisions.md"
    try:
        lines = page.read_text(encoding="utf-8").splitlines()
    except OSError, UnicodeDecodeError:
        return Count()
    seen = {match.group(1) for line in lines if (match := _DECISION_ROW.match(line))}
    return Count(value=len(seen))


def read_defects(root: Path, iteration: int) -> Defects:
    """The iteration's specification defects, from the one defects store.

    The store is :class:`dev_org.core.observe.report.report.defects.DefectStore`, which owns
    ``iterations/<n>/defects.json`` (GEN-R10, GEN-R11). The store reads an
    absent file as an empty list, so no defects is a known zero; a file that
    exists but cannot be read leaves the count unknown.
    """
    try:
        log = DefectStore(root).load(iteration)
    except OSError, ValueError, DefectError:
        return Defects()
    return Defects(open=Count(value=len(log.open_defects())), items=tuple(log.defects))


def read_blind_test(root: Path, iteration: int) -> BlindTest:
    """Read ``iterations/<n>/blind-test.json``, the three scores (GEN-R40).

    Each score may be one number or a list of two judgments; the lower is
    kept, as the rule says. A missing or unreadable file leaves every score
    unknown.
    """
    path = iteration_dir(root, iteration) / "blind-test.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except OSError, ValueError:
        return BlindTest()
    if not isinstance(data, Mapping):
        return BlindTest()
    return BlindTest(
        version=_str(data.get("version")),
        settled=Ratio(value=_lowest(data.get("answers_settled_by_text")), of=24),
        agree=Ratio(value=_lowest(data.get("builders_agree")), of=48),
        match=Ratio(value=_lowest(data.get("builders_match")), of=144),
    )


def _lowest(value: object) -> int | None:
    """The lower of two judgments, or the one number, or ``None``."""
    if isinstance(value, int):
        return value
    if isinstance(value, list):
        numbers = [item for item in value if isinstance(item, int)]
        return min(numbers) if numbers else None
    return None
