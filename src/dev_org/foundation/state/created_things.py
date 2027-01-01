"""The record of what dev-org created, its proof of ownership (DEL-R36, BOX-R1).

``created.jsonl`` in the state folder holds one line of JSON per thing dev-org
created: its kind, its issue, and what identifies it. The line is written
before the thing is used, so a clean-up can tell dev-org's own things from
everybody else's. Every delivery path writes the same file (issue #5813).
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Final

if TYPE_CHECKING:
    import pathlib

#: The record's file name in the state folder.
CREATED_FILENAME: Final = "created.jsonl"

#: The kinds of things recorded. A working copy is identified by its folder's
#: full path, a branch by its name.
WORKING_COPY: Final = "working-copy"
LOCAL_BRANCH: Final = "local-branch"
REMOTE_BRANCH: Final = "remote-branch"


class CreatedThings:
    """The durable proof of what dev-org created (DEL-R36).

    ``owns`` answers whether the record proves dev-org created a thing, so a
    clean-up removes only what its own record backs, and names the rest
    ``left alone:``.
    """

    def __init__(self, state_dir: pathlib.Path) -> None:
        """Bind the record to the state folder's ``created.jsonl``."""
        self.path = state_dir / CREATED_FILENAME

    def record(self, kind: str, issue: str, identifier: str) -> None:
        """Record one created thing before it is used; ``issue`` is the bare number."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        line = {"kind": kind, "issue": issue, "identifier": identifier}
        with self.path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(line, sort_keys=True, ensure_ascii=True) + "\n")

    def owns(self, kind: str, issue: str, identifier: str) -> bool:
        """Whether the record proves dev-org created this thing."""
        try:
            raw = self.path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return False
        for line in raw.splitlines():
            if not line.strip():
                continue
            try:
                item = json.loads(line)
            except ValueError:
                continue
            if (
                item.get("kind") == kind
                and item.get("issue") == issue
                and item.get("identifier") == identifier
            ):
                return True
        return False


__all__ = ["CREATED_FILENAME", "LOCAL_BRANCH", "REMOTE_BRANCH", "WORKING_COPY", "CreatedThings"]
