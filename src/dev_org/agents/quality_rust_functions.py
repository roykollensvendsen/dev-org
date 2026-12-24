"""The old address of the Rust function reader (issue #3799).

It lives in :mod:`dev_org.agents.quality.rust_functions` now.
"""

from __future__ import annotations

from dev_org.agents.quality.rust_functions import complexity, mask, read_functions

__all__ = ["complexity", "mask", "read_functions"]
