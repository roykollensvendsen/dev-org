"""``dev-org top``: the command's entry, kept beside the other commands (issue #1027).

The terminal view owns its folder (ADR-DEV-036), so the command itself lives in
:mod:`dev_org.tui.command`; this module only hands it to the CLI's table.
"""

from __future__ import annotations

from dev_org.tui.command import top

__all__ = ["top"]
