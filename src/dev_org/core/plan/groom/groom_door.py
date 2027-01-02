"""The front door the groom command reaches the core through (issue #3921).

Epic #3322 asks that each interface reach the core through one small door
per area. Carrying out a standing groom proposal needs four parts of the
core: the groomed issue and its refusal, carrying out a split, marking a
blocker ready, and the ``ready`` label. This door only names them, so a
change behind any of them stops here instead of reaching the command. It
holds no logic of its own. Marking a blocker ready belongs to the flow
watch, so this door takes it from the flow door (issue #3917).

The work command's idle groom step also takes two names here (issue #3939):
the hold on proposals that keep failing, and the filing of guide trims.
It also closes the newer issues that repeat an older one (issue #4083),
and builds the typed step the loop is handed (issue #4316).
"""

from __future__ import annotations

from dev_org.core.observe.flow.flow.ready_blocker_relief import LabelBoard, ReadyMarks
from dev_org.core.plan.groom.groom_hold import FailedProposals
from dev_org.core.plan.groom.groom_step import GroomStep
from dev_org.core.plan.groom.guide_trim import file_guide_trims
from dev_org.core.plan.groom.repeated_issue import close_repeats
from dev_org.core.plan.slices.split import SplitBoard, SplitError, carry_out_split
from dev_org.model.backlog.backlog_groom import (
    KEPT_WHOLE_COMMENT,
    GroomNeed,
    SplitProposalRefusedError,
    groomed_issue,
)
from dev_org.model.board.board import BoardIssue
from dev_org.model.names.labels import NEEDS_SPLIT_LABEL, READY_LABEL, STOPPED_LABEL

__all__ = [
    "KEPT_WHOLE_COMMENT",
    "NEEDS_SPLIT_LABEL",
    "READY_LABEL",
    "STOPPED_LABEL",
    "BoardIssue",
    "FailedProposals",
    "GroomNeed",
    "GroomStep",
    "LabelBoard",
    "ReadyMarks",
    "SplitBoard",
    "SplitError",
    "SplitProposalRefusedError",
    "carry_out_split",
    "close_repeats",
    "file_guide_trims",
    "groomed_issue",
]
