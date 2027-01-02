"""The four counts every report carries and prints (GEN-R42, BOX-R6, GEN-R7).

Examples with status ``target``, open decisions, open specification defects
and answers settled by the text: ``report.json`` holds them in ``counts``,
and ``report.txt`` prints them in that order. A count whose source could
not be read is ``null`` and ``unknown``, never 0.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from dev_org.core.observe.report.report import (
    REPORT_JSON,
    REPORT_TEXT,
    BlindTest,
    Count,
    Decisions,
    Defects,
    Examples,
    Ratio,
    Report,
    iteration_dir,
    render,
    write_report,
)
from dev_org.core.observe.report.report.iteration_close import IterationSources, build_report

if TYPE_CHECKING:
    from pathlib import Path

_HEAD_WIDTH = 40
_BIG = 123_456_789

#: The four counts, in the order GEN-R42 names them: their keys and printed labels.
_KEYS = ("examples_target", "open_decisions", "open_specification_defects", "answers_settled_by_the_text")
_LABELS = (
    "examples, built / target",
    "open decisions",
    "open specification defects",
    "answers settled by the text",
)


def _counted(value: int = 7) -> Report:
    """A complete report whose four counts are all known."""
    return Report(
        iteration=1,
        written_at=datetime(2027, 2, 2, 17, 40, tzinfo=UTC),
        examples=Examples(built=Count(value=value * 10), target=Count(value=value)),
        decisions=Decisions(open=value + 70, held=Count(value=value + 1)),
        defects=Defects(open=Count(value=value + 2)),
        blind_test=BlindTest(settled=Ratio(value=value + 3, of=24)),
    )


def _written(root: Path, report: Report) -> tuple[dict[str, object], str]:
    """The document and the page the report wrote under ``iterations/<n>/``."""
    write_report(root, report)
    folder = iteration_dir(root, report.iteration)
    document = json.loads((folder / REPORT_JSON).read_text(encoding="utf-8"))
    return document, (folder / REPORT_TEXT).read_text(encoding="utf-8")


def _row(page: str, label: str) -> str:
    """The row of the specification block that starts with ``label``."""
    block = page.split("OUT: THE SPECIFICATION", 1)[1]
    return next(line for line in block.splitlines() if line.strip().startswith(label))


def test_the_report_prints_its_four_counts_in_order(tmp_path: Path) -> None:
    document, page = _written(tmp_path, _counted())
    counts = document["counts"]
    assert isinstance(counts, dict)
    assert tuple(counts) == _KEYS
    assert counts["examples_target"] == {"value": 7}
    assert counts["open_decisions"] == {"value": 8}
    assert counts["open_specification_defects"] == {"value": 9}
    assert counts["answers_settled_by_the_text"] == {"value": 10, "of": 24}
    places = [page.index(_row(page, label)) for label in _LABELS]
    assert places == sorted(places), f"the four counts print out of order: {places}"
    assert _row(page, _LABELS[0]).endswith("70 / 7")
    assert _row(page, _LABELS[3]).endswith("10 of 24")


def test_an_unreadable_count_reads_unknown_never_0(tmp_path: Path) -> None:
    # The log was read, but no source of the four counts could be.
    report = build_report(
        IterationSources(iteration=2, records=(), written_at=datetime(2027, 2, 2, tzinfo=UTC))
    )
    document, page = _written(tmp_path, report)
    counts = document["counts"]
    assert isinstance(counts, dict)
    assert [counts[key]["value"] for key in _KEYS] == [None] * len(_KEYS)
    rows = [_row(page, label) for label in _LABELS]
    assert all(row.endswith("unknown") for row in rows), rows
    assert all(" 0" not in row for row in rows), rows


def test_the_report_head_with_four_counts_fits_40_columns() -> None:
    head = render(_counted(_BIG)).split("\n\n", 1)[0].splitlines()
    assert head, "the head printed no line"
    wide = [line for line in head if len(line) > _HEAD_WIDTH]
    assert wide == [], f"head lines wider than {_HEAD_WIDTH} columns: {wide}"
