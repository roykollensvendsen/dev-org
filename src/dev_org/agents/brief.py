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

#: The check that refuses a source file growing past the main it started from (t-GH-1064).
RATCHET_TEST: Final = "tests/test_complexity_ratchet.py"

#: On 15 December a delivery for #909 passed its own tests but grew five files,
#: and the ratchet turned its work into a closed draft: the engine never knew.
GROWTH_RULE: Final = (
    "A source file may never pass 800 lines, and one already past 800 may not "
    "grow at all; no file may gain a switched-off lint limit (`noqa`). Put new "
    "code for a large file in a new small module that the old file only imports "
    f"and calls. Run `{RATCHET_TEST}` before you finish."
)

#: On 16 December a delivery for issue #697 edited a source file with a shell
#: script whose text named the GitHub App key file; the credential guard refused it
#: twice and the delivery was lost (t-GH-1144).
EDITING_RULE: Final = (
    "Change files with your file-editing tool, not with shell scripts that embed "
    "file contents. A command the credential guard refuses must not be retried in "
    "another form to reach a credential; a second refusal ends the delivery."
)

#: On 16 December Claude Code ended its sessions after one step with most of the
#: budget left, and the issue became a draft (issue #1145).
SESSION_GOAL_RULE: Final = (
    "Start by writing a task list with your own task tool, one item per "
    "acceptance criterion. The whole issue is the goal of this session, not "
    "its first step: work in small logical steps towards every criterion."
)

MECHANICAL_FAULTS_RULE: Final = (
    f"Keep every commit subject, type included, at most {SUBJECT_LIMIT} "
    "characters long. Never stage a tool's cache folder: "
    + ", ".join(f"`{name}`" for name in NEVER_STAGED)
    + ". "
    + GROWTH_RULE
    + " "
    + EDITING_RULE
)
