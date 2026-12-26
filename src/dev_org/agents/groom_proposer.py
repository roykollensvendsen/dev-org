"""The idle lane's groom proposer now lives in the ``groom`` folder (issue #3858).

This top-level module keeps its old address so every importer and patch keeps
working; it only re-exports the names from ``dev_org.agents.groom.proposer``. The
old address is the same module object, so a patch here reaches the running code.
"""

from __future__ import annotations

import sys

from dev_org.agents.groom import proposer
from dev_org.agents.groom.proposer import (
    ANSWER_QUOTE,
    ASK_TIMEOUT_S,
    GROOM_BRIEF,
    NO_LIMIT_BROKEN,
    SPLIT_BRIEF,
    CommentBoard,
    GroomProposer,
    SplitSteps,
    claude_print,
    groom_comment,
    limits_line,
    split_comment,
    split_data,
)

__all__ = [
    "ANSWER_QUOTE",
    "ASK_TIMEOUT_S",
    "GROOM_BRIEF",
    "NO_LIMIT_BROKEN",
    "SPLIT_BRIEF",
    "CommentBoard",
    "GroomProposer",
    "SplitSteps",
    "claude_print",
    "groom_comment",
    "limits_line",
    "split_comment",
    "split_data",
]

sys.modules[__name__] = proposer
