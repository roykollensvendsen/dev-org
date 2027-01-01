"""The old address of the grooming rules (issue #3858).

They live in ``dev_org.adapters.agents.groom.rules`` now. This module only re-exports
their names. The last line makes both addresses one module, so a test that
replaces a name here replaces it where the code runs.
"""

from __future__ import annotations

import sys

from dev_org.adapters.agents.groom import rules
from dev_org.adapters.agents.groom.rules import SKILL_PATH, grooming_section, with_rules

__all__ = ["SKILL_PATH", "grooming_section", "with_rules"]

sys.modules[__name__] = rules
