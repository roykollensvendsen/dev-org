"""The old address of a generation record's printed form (GEN-R39).

The printed form lives in :mod:`dev_org.state.generation_record.text` (issue
#3860). This module only offers its names, so a caller that imports
``dev_org.state.record`` keeps working unchanged.
"""

from __future__ import annotations

from dev_org.state.generation_record.scorecard import row_verdict_text, scorecard_lines
from dev_org.state.generation_record.text import (
    DECIDING_TIERS,
    SCHEMA,
    SWITCH,
    VERDICTS,
    RecordError,
    as_dict,
    as_int,
    as_list,
    render,
    switch_text,
    validate,
)

#: The names callers take from here, the check's and the scorecard's among them.
__all__ = [
    "DECIDING_TIERS",
    "SCHEMA",
    "SWITCH",
    "VERDICTS",
    "RecordError",
    "as_dict",
    "as_int",
    "as_list",
    "render",
    "row_verdict_text",
    "scorecard_lines",
    "switch_text",
    "validate",
]
