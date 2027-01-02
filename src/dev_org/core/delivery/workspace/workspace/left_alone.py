"""What the start-up clean-up has already said it left alone, so it says so once (BOX-R1, DEL-R36).

A working copy or branch the clean-up may not remove stays in place for
weeks. Naming it in every start's ``cleanup.done`` would bury the news, so
``left-alone.json`` in the state folder keeps what was told last time, with
its reason. A thing is named again only when its reason changes, or when it
was gone at a look and came back.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Final

if TYPE_CHECKING:
    import pathlib

#: The memory's file name in the state folder.
TOLD_FILENAME: Final = "left-alone.json"


def _key(entry: dict[str, str]) -> str:
    """One left-alone thing's identity: its kind and name."""
    return f"{entry.get('kind', '')} {entry.get('name', '')}"


class LeftAloneMemory:
    """The things the clean-up named as left alone at its last look, with their reasons."""

    def __init__(self, state_dir: pathlib.Path) -> None:
        """Bind the memory to the state folder's ``left-alone.json``."""
        self.path = state_dir / TOLD_FILENAME

    def _told(self) -> dict[str, str]:
        """The last look's things and reasons; empty when there is no readable memory."""
        try:
            told = json.loads(self.path.read_text(encoding="utf-8"))
        except OSError, ValueError:
            return {}
        return told if isinstance(told, dict) else {}

    def news(self, left_alone: list[dict[str, str]]) -> list[dict[str, str]]:
        """The entries not told before with the same reason; this look becomes the memory."""
        told = self._told()
        fresh = [entry for entry in left_alone if told.get(_key(entry)) != entry.get("reason", "")]
        now = {_key(entry): entry.get("reason", "") for entry in left_alone}
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps(now, sort_keys=True, ensure_ascii=True), encoding="utf-8")
        except OSError:
            return list(left_alone)  # no memory to keep: tell everything, as before
        return fresh


__all__ = ["TOLD_FILENAME", "LeftAloneMemory"]
