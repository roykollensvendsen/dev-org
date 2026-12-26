"""The grooming rules an idle lane's engine follows now live in the ``groom`` folder (issue #3858).

This top-level module keeps its old address so every importer and patch keeps
working; it only re-exports the names from ``dev_org.agents.groom.rules``. The
old address is the same module object, so a patch here reaches the running code.
"""

from __future__ import annotations

import sys

from dev_org.agents.groom import rules
from dev_org.agents.groom.rules import SECTION, SKILL_PATH, grooming_section, with_rules

__all__ = ["SECTION", "SKILL_PATH", "grooming_section", "with_rules"]

sys.modules[__name__] = rules
