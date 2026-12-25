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
and drafts a cleanup for the costliest import edge (issue #4205).
"""

from __future__ import annotations

from dev_org.core.backlog_groom import (
    HUMAN_LABEL,
    GroomNeed,
    SplitProposalRefusedError,
    groomed_issue,
)
from dev_org.core.board import BoardIssue
from dev_org.core.coupling_drafts import CouplingSource, DraftLog, draft_coupling
from dev_org.core.flow_door import LabelBoard, ReadyMarks
from dev_org.core.groom_hold import FailedProposals
from dev_org.core.guide_trim import file_guide_trims
from dev_org.core.labels import READY_LABEL
from dev_org.core.repeated_issue import close_repeats
from dev_org.core.split import SplitBoard, SplitError, carry_out_split

__all__ = [
    "HUMAN_LABEL",
    "READY_LABEL",
    "BoardIssue",
    "CouplingSource",
    "DraftLog",
    "FailedProposals",
    "GroomNeed",
    "LabelBoard",
    "ReadyMarks",
    "SplitBoard",
    "SplitError",
    "SplitProposalRefusedError",
    "carry_out_split",
    "close_repeats",
    "draft_coupling",
    "file_guide_trims",
    "groomed_issue",
]
