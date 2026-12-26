"""Keep the one edit proposal that waits in the inbox for each outside issue.

An outside author may edit an issue after the owner accepted it (epic #4283).
The edit never reaches the accepted task; it waits here as a proposal, one
per issue, in a small JSON file the caller chooses.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import pathlib


@dataclass(frozen=True)
class EditProposal:
    """An edit an outside author made after acceptance; never trusted."""

    issue: int
    title: str
    body: str
    untrusted: bool = True


class ProposalFile:
    """The proposals that wait, one per issue, kept in one JSON file."""

    def __init__(self, path: pathlib.Path) -> None:
        """Keep the proposals in ``path``; the file appears on the first write."""
        self._path = path

    def _read(self) -> dict[str, dict[str, object]]:
        if not self._path.exists():
            return {}
        loaded = json.loads(self._path.read_text(encoding="utf-8"))
        return loaded if isinstance(loaded, dict) else {}

    def get(self, issue: int) -> EditProposal | None:
        """The proposal that waits for ``issue``, if any."""
        raw = self._read().get(str(issue))
        if raw is None:
            return None
        return EditProposal(issue=issue, title=str(raw.get("title", "")), body=str(raw.get("body", "")))

    def put(self, proposal: EditProposal) -> None:
        """Let ``proposal`` wait for its issue, replacing any older one."""
        data = self._read()
        data[str(proposal.issue)] = asdict(proposal)
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._path.write_text(json.dumps(data, indent=2, sort_keys=True), encoding="utf-8")


__all__ = ["EditProposal", "ProposalFile"]
