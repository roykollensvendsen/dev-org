"""The old address of the grooming rules, now in :mod:`dev_org.agents.groom.rules` (issue #3858).

The name stands for the new module itself, so a test that patches a name
here patches the code that runs.
"""

from __future__ import annotations

import sys

from dev_org.agents.groom import rules
from dev_org.agents.groom.rules import SECTION, SKILL_PATH, grooming_section, with_rules

__all__ = ["SECTION", "SKILL_PATH", "grooming_section", "with_rules"]

sys.modules[__name__] = rules
