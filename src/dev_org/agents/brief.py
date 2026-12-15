"""The rule on the faults a script can mend, carried in every engine's brief (issue #943).

On 15 December deliveries with sound code stopped on a commit subject of 77
characters and on a staged cache folder. dev-org now mends both itself, but
an engine told the limits up front rarely makes them. Two adapters (Claude
Code and the ACP engines) add :data:`MECHANICAL_FAULTS_RULE` to their brief.
"""

from __future__ import annotations

from typing import Final

#: The longest commit subject the message table accepts (GIT-R3).
SUBJECT_LIMIT: Final = 72

#: Folders a tool writes while it runs; they are never part of a change.
NEVER_STAGED: Final = (".mypy_cache", ".pytest_cache", ".ruff_cache", "__pycache__")

MECHANICAL_FAULTS_RULE: Final = (
    f"Keep every commit subject, type included, at most {SUBJECT_LIMIT} "
    "characters long. Never stage a tool's cache folder: "
    + ", ".join(f"`{name}`" for name in NEVER_STAGED)
    + "."
)
