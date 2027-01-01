"""A view issue names the demo it follows (issue #3245).

The rule and its marks live in :mod:`dev_org.model.slices.demo_marks`, which the slice
grammar reads too (issue #3370). This module offers them under their first
name. The grammar must never import it: a change here would then reach every
reader of an issue body.
"""

from __future__ import annotations

from dev_org.model.slices.demo_marks import (
    DEMO_NONE_WORDS,
    NO_DEMO_WORDS,
    VIEW_FOLDER,
    adds_surface,
    demo_faults,
    demo_line,
    touches_view,
)

__all__ = [
    "DEMO_NONE_WORDS",
    "NO_DEMO_WORDS",
    "VIEW_FOLDER",
    "adds_surface",
    "demo_faults",
    "demo_line",
    "touches_view",
]
