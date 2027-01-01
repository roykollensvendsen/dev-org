"""The core's front door for checking whether an issue is a well-formed slice (issue #3922, epic #3322).

``dev-org ready-check`` and ``dev-org issue-check`` read an issue and say
whether it follows the slice grammar and is ready to deliver. They import
this module, and ``status_door`` for the board reads, and no other module of
the core, so a change inside the board, the parser, the split rules or the
size estimate stays behind the door as long as the names below keep their
meaning. The error
both commands catch, ``DeliveryError``, comes through here too.
"""

from __future__ import annotations

from dev_org.core.plan.groom.decisions_carried import decisions_reasons
from dev_org.core.plan.slices.split import waiting_for_split_reason
from dev_org.core.plan.slices.split.size import advice as size_advice
from dev_org.model.board.board import BoardIssue, dependency_states, priority_of, read_slice, slice_reasons
from dev_org.model.contracts.delivery_error import DeliveryError
from dev_org.model.names.labels import NEEDS_SPLIT_LABEL
from dev_org.model.slices.slice_faults import parse_body, parse_issue
from dev_org.model.slices.slice_parser import ParsedSlice

__all__ = [
    "NEEDS_SPLIT_LABEL",
    "BoardIssue",
    "DeliveryError",
    "ParsedSlice",
    "decisions_reasons",
    "dependency_states",
    "parse_body",
    "parse_issue",
    "priority_of",
    "read_slice",
    "size_advice",
    "slice_reasons",
    "waiting_for_split_reason",
]
