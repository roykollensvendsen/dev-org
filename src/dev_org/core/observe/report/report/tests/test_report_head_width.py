"""The head of a printed report fits 40 columns down to its first blank line (GEN-R7).

A text in the head that does not fit is cut after its last whole word and
ends in an ellipsis, as LOG-R15 cuts a title (issue #6094).
"""

from __future__ import annotations

from datetime import UTC, date, datetime

from dev_org.core.observe.report.report import render
from dev_org.core.observe.report.report.model import Need, Period, Ratio, Report, Was

_HEAD_WIDTH = 40
_BIG = 123_456_789


def _long_report(*, complete: bool = True) -> Report:
    """A report whose every head text is longer than the head can hold."""
    big = Ratio(value=_BIG, of=_BIG * 8, was=Was(value=_BIG))
    return Report(
        iteration=_BIG,
        generation=_BIG,
        building=_BIG,
        written_at=datetime(2027, 2, 2, 17, 40, tzinfo=UTC),
        written_from="the-very-long-project-name-of-an-operator/with/a/deep/checkout",
        period=Period(start=date(2026, 12, 25), end=date(2027, 2, 2)),
        needs_you=tuple(Need(asks=f"ask {n}") for n in range(12)),
        landed_with_no_repair=big,
        settled_by_the_text=big,
        complete=complete,
        incomplete_cause="the log of the project with a very long name could not be read at all",
    )


def _head(text: str) -> list[str]:
    """The printed lines down to the first blank one."""
    return text.split("\n\n", 1)[0].splitlines()


def _wide(lines: list[str]) -> list[str]:
    """The lines wider than the head may be."""
    return [line for line in lines if len(line) > _HEAD_WIDTH]


def test_every_head_line_fits_40_columns_with_long_names_and_large_counts() -> None:
    for complete in (True, False):
        head = _head(render(_long_report(complete=complete)))
        assert head, "the head printed no line"
        assert _wide(head) == [], f"head lines wider than {_HEAD_WIDTH} columns: {_wide(head)}"


def test_a_head_text_that_does_not_fit_is_cut_after_a_whole_word_with_an_ellipsis() -> None:
    head = _head(render(_long_report(complete=False)))
    cause = next(line for line in head if line.startswith("NOT COMPLETE:"))
    assert cause == "NOT COMPLETE: the log of the project…"
    written = next(line for line in _head(render(_long_report())) if line.startswith("by "))
    assert written.endswith("…")
    assert len(written) <= _HEAD_WIDTH


def test_a_head_that_fits_is_printed_uncut() -> None:
    head = _head(render(Report(iteration=3, generation=1)))
    assert not any(line.endswith("…") for line in head)
