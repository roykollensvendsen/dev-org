"""The old address of a generation record's scorecard table (GEN-R39).

The scorecard lives in :mod:`dev_org.state.generation_record.scorecard`
(issue #3860). This module only offers its names, so a caller that imports
``dev_org.state.record_scorecard`` keeps working unchanged.
"""

from __future__ import annotations

from dev_org.state.generation_record.scorecard import (
    DECIDING_TIERS,
    row_verdict_text,
    scorecard_lines,
    value_text,
)

#: The names callers take from here.
__all__ = ["DECIDING_TIERS", "row_verdict_text", "scorecard_lines", "value_text"]
