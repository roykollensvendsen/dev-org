"""A body that keeps its issue open carries no closing keyword (GIT-R16, issue #6254).

GitHub closes an issue when a merged pull request's body holds ``Closes``,
``Fixes`` or ``Resolves`` (in any of their forms) followed by an issue
reference, wherever in the body the words stand. A draft's own last line is
``Part of #N``, but the engine's words above it may still say "this fixes
#77", and merging the draft would then close an issue whose work is not
finished. This module turns such words into ones GitHub does not read.
"""

from __future__ import annotations

import re

#: A closing keyword as GitHub reads it, its colon and spaces, just before an issue reference.
CLOSING_REFERENCE = re.compile(
    r"\b(close[sd]?|fix(?:e[sd])?|resolve[sd]?)(?::\s*|\s+:?\s*)"
    r"(?=(?:[\w.-]+/[\w.-]+)?#\d|https?://\S+/issues/\d)",
    re.IGNORECASE,
)


def kept_open(body: str) -> str:
    """``body`` with each closing keyword before a reference written ``<keyword> issue``.

    ``Fixes #77`` becomes ``Fixes issue #77``: the sentence still names the
    issue, and GitHub no longer reads it as closing it.
    """
    return CLOSING_REFERENCE.sub(lambda found: f"{found.group(1)} issue ", body)
