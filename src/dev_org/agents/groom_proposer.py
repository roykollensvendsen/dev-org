"""The old address of the groom proposer, now in :mod:`dev_org.agents.groom.proposer` (issue #3858).

The name stands for the new module itself, so a test that patches a name
here patches the code that runs.
"""

from __future__ import annotations

import sys

from dev_org.agents.groom import proposer
from dev_org.agents.groom.proposer import (
    GroomProposer,
    claude_print,
    groom_comment,
    split_comment,
    split_data,
)

__all__ = ["GroomProposer", "claude_print", "groom_comment", "split_comment", "split_data"]

sys.modules[__name__] = proposer
