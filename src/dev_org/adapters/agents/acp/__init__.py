"""Drive an engine over the agent client protocol (ACP).

The protocol client is in ``client``, the adapter that runs a delivery in
``adapter``, and the OpenCode and Hermes engines in ``variants`` (slice A1 of
the module map, issue #1596). Watching a running session until it ends is
in ``watch`` (slice A2, issue #1969), and asking once more for a missing
report in ``reminder`` (issue #2003).
"""

from __future__ import annotations

from dev_org.adapters.agents.acp.adapter import OWNER_ENV, AcpAdapter
from dev_org.adapters.agents.acp.variants import (
    HERMES_VERSION,
    OPENCODE_VERSION,
    HermesApcAdapter,
    OpenCodeApcAdapter,
)

__all__ = [
    "HERMES_VERSION",
    "OPENCODE_VERSION",
    "OWNER_ENV",
    "AcpAdapter",
    "HermesApcAdapter",
    "OpenCodeApcAdapter",
]
