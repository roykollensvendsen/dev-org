"""The issue checks that judge a parsed body, with the demo rule added (issue #5307).

:mod:`dev_org.model.slices.slice_parser` reads an issue's text into its parts and the
grammar faults of BOARD-R6. Whether a view issue names its demo is a policy,
kept in :mod:`dev_org.model.slices.demo_marks`. This module joins the two for the
checks that read a body without the board, so the many readers of the parser
never reach the demo policy. The board's own ``read_slice`` makes the same
join itself, so the board never reaches this module.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Unpack

from dev_org.model.names.labels import held_for_human
from dev_org.model.slices import slice_parser
from dev_org.model.slices.demo_marks import demo_faults

if TYPE_CHECKING:
    from collections.abc import Iterable

    from dev_org.model.slices.slice_parser import BoardFacts, ParsedSlice


def parse_issue(
    body: str,
    *,
    title: str = "",
    labels: Iterable[str] = (),
    **board: Unpack[BoardFacts],
) -> ParsedSlice:
    """:func:`dev_org.model.slices.slice_parser.parse_issue`, with the demo rule judged too."""
    labels = tuple(labels)
    parsed = slice_parser.parse_issue(body, title=title, labels=labels, **board)
    return slice_parser.with_faults(
        parsed, demo_faults(body, parsed.expected_files, held=held_for_human(labels))
    )


def parse_body(body: str) -> ParsedSlice:
    """:func:`dev_org.model.slices.slice_parser.parse_body`, with the demo rule judged too."""
    parsed = slice_parser.parse_body(body)
    return slice_parser.with_faults(parsed, demo_faults(body, parsed.expected_files, held=True))


__all__ = ["parse_body", "parse_issue"]
