"""The instructions an ACP adapter adds to every delivery brief (slice A2, issue #1813).

ACP engines are told to commit each logical step themselves; the
convention is the project's real one (AGENTS.md, scripts/readable.py),
not a guessed variant. The adapter owns this text, so the core stays
engine-agnostic.
"""

from __future__ import annotations

from dev_org.adapters.agents.brief import MECHANICAL_FAULTS_RULE
from dev_org.adapters.agents.report_shape import REPORT_SHAPE
from dev_org.adapters.agents.test_scope import AFFECTED_TESTS_RULE


def delivery_directive() -> str:
    """The commit convention and report instruction for one delivery mandate."""
    return (
        "\n\nWork in small logical steps and commit each one yourself with "
        "`git commit`, following this repository's commit convention "
        "(AGENTS.md, scripts/readable.py): start with a type (feat:/fix:/"
        "docs:/test:/refactor:), then an intent-first subject in English "
        "that states what the change is for and where it stood before, in "
        "words a newcomer could follow. Do not name a file or setting "
        "before that sentence is explained. Keep every sentence under 30 "
        "words (the readable.py limit) and the whole message under 80 "
        "words. Stage only the files of the current step with "
        "`git add <files>` — never `git add -A` — and make one commit per "
        "logical change. Leave the tree clean when you are done. "
        f"{AFFECTED_TESTS_RULE} "
        f"{MECHANICAL_FAULTS_RULE} "
        "When the work is complete, write the delivery's report to "
        f"`.devorg/report.json` in the workspace: {REPORT_SHAPE}. "
        "Write the intent for someone who does not know the code in two "
        "to five sentences: what the change is for and where it stood "
        "before, and explain any word a newcomer would not know. Use no "
        "commit hashes, no file names up front, no AI phrasing. Do not "
        "commit that file; "
        "it stays untracked for the delivery to read and remove."
    )
