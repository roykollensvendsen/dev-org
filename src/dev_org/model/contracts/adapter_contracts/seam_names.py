"""The names of the GEN-R44 seam settings, as plain text both layers read.

The gateway's board folder, scripted engine and GitHub folder each read one
setting, and loop control checks the same three before its one look. The
names live here, among the adapter contracts in the core's common part, so loop control need not import
the gateway, which changes more often than it does (issue #5006).
"""

from __future__ import annotations

#: The setting that names the board folder (GEN-R44).
BOARD_DIR_ENV = "DEVORG_BOARD_DIR"
#: The setting that names the scripted engine's file (GEN-R44).
SCRIPT_ENV = "DEVORG_ENGINE_SCRIPT"
#: The setting that names the GitHub folder (GEN-R44).
GITHUB_DIR_ENV = "DEVORG_GITHUB_DIR"

__all__ = ["BOARD_DIR_ENV", "GITHUB_DIR_ENV", "SCRIPT_ENV"]
