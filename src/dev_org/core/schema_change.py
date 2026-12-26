"""Tell a schema change that only adds from one that removes or rewrites (issue #4662).

On 26 December PR #4402 and PR #4381 waited for the owner because a path
held the word ``migration``. The owner reads what deletes or rewrites data
(OD-BOARD-14); a change that only adds tables, columns, indexes or triggers
is the supervisor's to review. This module reads the lines a change adds
and says whether any of them removes or renames something.
"""

from __future__ import annotations

import re
from collections import Counter

#: The words of SQL that remove or rename: ``ALTER ... DROP`` is caught by ``DROP``.
DESTRUCTIVE = re.compile(r"\b(DROP|DELETE|TRUNCATE|RENAME)\b", re.IGNORECASE)

#: The word in a path that marks it a schema migration, as the risk rules read it.
MIGRATION_WORD = "migration"


def is_migration(path: str) -> bool:
    """Whether the risk rules read ``path`` as a schema migration."""
    return MIGRATION_WORD in path


def only_adds(path: str, before: str, after: str) -> bool:
    """Whether the lines ``after`` adds to ``before`` hold no word that removes or renames.

    A file under ``tests/`` only adds, whatever it says: a test may drop the
    tables it made.
    """
    if path.startswith("tests/"):
        return True
    added = Counter(after.splitlines()) - Counter(before.splitlines())
    return not any(DESTRUCTIVE.search(line) for line in added)


__all__ = ["DESTRUCTIVE", "MIGRATION_WORD", "is_migration", "only_adds"]
