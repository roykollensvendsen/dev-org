"""The front door the groom command reaches the core through (issue #3921).

Epic #3322 asks that each interface reach the core through one small door
per area. Carrying out a standing groom proposal needs four parts of the
core: the groomed issue and its refusal, carrying out a split, marking a
blocker ready, and the ``ready`` label. This door only names them, so a
change behind any of them stops here instead of reaching the command. It
holds no logic of its own. Marking a blocker ready belongs to the flow
watch, so this door takes it from the flow door (issue #3917).
"""

from __future__ import annotations

from dev_org.core.backlog_groom import (
    HUMAN_LABEL,
    GroomNeed,
    SplitProposalRefusedError,
    groomed_issue,
)
from dev_org.core.board import BoardIssue
from dev_org.core.flow_door import LabelBoard, ReadyMarks
from dev_org.core.labels import READY_LABEL
from dev_org.core.split import SplitBoard, SplitError, carry_out_split

__all__ = [
    "HUMAN_LABEL",
    "READY_LABEL",
    "BoardIssue",
    "GroomNeed",
    "LabelBoard",
    "ReadyMarks",
    "SplitBoard",
    "SplitError",
    "SplitProposalRefusedError",
    "carry_out_split",
    "groomed_issue",
]
