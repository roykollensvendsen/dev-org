"""The old address of the groomer's proposer (issue #3858).

It lives in ``dev_org.adapters.agents.groom.proposer`` now. This module only re-exports
its names. The last line makes both addresses one module, so a test that
replaces a name here replaces it where the code runs.
"""

from __future__ import annotations

import sys

from dev_org.adapters.agents.groom import proposer
from dev_org.adapters.agents.groom.proposer import GroomProposer, claude_print, split_comment

__all__ = ["GroomProposer", "claude_print", "split_comment"]

sys.modules[__name__] = proposer
