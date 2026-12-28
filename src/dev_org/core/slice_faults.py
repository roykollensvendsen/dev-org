"""The issue checks that judge a parsed body, with the demo rule added (issue #5307).

:mod:`dev_org.core.slice_parser` reads an issue's text into its parts and the
grammar faults of BOARD-R6. Whether a view issue names its demo is a policy,
kept in :mod:`dev_org.core.demo_marks`. This module joins the two for the
checks that decide readiness, so the many readers of the parser never reach
the demo policy.
"""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING, Unpack

from dev_org.core import slice_parser
from dev_org.core.demo_marks import demo_faults
from dev_org.core.labels import NEEDS_HUMAN_LABEL, READY_LABEL

if TYPE_CHECKING:
    from collections.abc import Collection, Iterable

    from dev_org.core.slice_parser import BoardFacts, ParsedSlice


def _held(labels: Collection[str]) -> bool:
    """Whether the issue waits for a human; with no labels the body is read alone and passes."""
    return not labels or (READY_LABEL not in labels and NEEDS_HUMAN_LABEL in labels)


def _with_demo(parsed: ParsedSlice, body: str, labels: Collection[str]) -> ParsedSlice:
    """The parse with the ``no_demo`` fault after the grammar's own faults."""
    demo = demo_faults(body, parsed.expected_files, held=_held(labels))
    view = tuple(slice_parser.Fault(code, words) for code, words in demo.items())
    return replace(parsed, faults=parsed.faults + view)


def parse_issue(
    body: str,
    *,
    title: str = "",
    labels: Iterable[str] = (),
    **board: Unpack[BoardFacts],
) -> ParsedSlice:
    """:func:`dev_org.core.slice_parser.parse_issue`, with the demo rule judged too."""
    labels = tuple(labels)
    parsed = slice_parser.parse_issue(body, title=title, labels=labels, **board)
    return _with_demo(parsed, body, labels)


def parse_body(body: str) -> ParsedSlice:
    """:func:`dev_org.core.slice_parser.parse_body`, with the demo rule judged too."""
    return _with_demo(slice_parser.parse_body(body), body, ())


__all__ = ["parse_body", "parse_issue"]
