"""The old address of a generation record's shape check (GEN-R39).

The check lives in :mod:`dev_org.state.generation_record.check` (issue
#3860). This module only offers its names, so a caller that imports
``dev_org.state.record_check`` keeps working unchanged.
"""

from __future__ import annotations

from dev_org.state.generation_record.check import (
    SCHEMA,
    VERDICTS,
    RecordError,
    as_dict,
    as_int,
    as_list,
    validate,
)

#: The names callers take from here.
__all__ = ["SCHEMA", "VERDICTS", "RecordError", "as_dict", "as_int", "as_list", "validate"]
