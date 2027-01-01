"""Keep the issues from outside that wait for the owner, one entry per issue.

An issue whose author is neither the owner nor dev-org is not work until the
owner accepts it (epic #4283, issue #4307). Each one is kept here with its
text, author and tracker link, marked untrusted, in a JSON file the caller
chooses. An issue already kept is not stored twice.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass
from typing import TYPE_CHECKING

from dev_org.foundation.state import forms

if TYPE_CHECKING:
    import pathlib
    from collections.abc import Mapping

SCHEMA = "dev-org.inbox.v1"


@dataclass(frozen=True)
class InboxEntry:
    """One issue from outside, as the look first saw it; never trusted."""

    issue: int
    title: str
    body: str
    author: str
    url: str
    seen_at: str
    untrusted: bool = True


class InboxFile:
    """The waiting entries, keyed by issue number, kept in one JSON file."""

    def __init__(self, path: pathlib.Path | None = None) -> None:
        """Keep the entries in ``path``, by default dev-org's own; the file appears on the first write."""
        self._path = path if path is not None else forms.outside_inbox_path()

    def _read(self) -> dict[str, dict[str, object]]:
        if not self._path.exists():
            return {}
        loaded = json.loads(self._path.read_text(encoding="utf-8"))
        return loaded if isinstance(loaded, dict) else {}

    def entries(self) -> list[InboxEntry]:
        """Every waiting entry, oldest issue number first."""
        return [_entry(raw) for _, raw in sorted(self._read().items(), key=lambda item: int(item[0]))]

    def add(self, entry: InboxEntry) -> bool:
        """Store ``entry`` unless its issue is already held; say whether it was stored."""
        data = self._read()
        if str(entry.issue) in data:
            return False
        data[str(entry.issue)] = asdict(entry)
        _write(self._path, data)
        return True

    def put(self, entry: InboxEntry) -> None:
        """Store ``entry``, replacing what was kept for its issue: an edit waits as the new text."""
        data = self._read()
        data[str(entry.issue)] = asdict(entry)
        _write(self._path, data)

    def get(self, issue: int) -> InboxEntry | None:
        """The entry kept for ``issue``, or None when it does not wait."""
        raw = self._read().get(str(issue))
        return _entry(raw) if raw is not None else None

    def remove(self, issue: int) -> None:
        """Let ``issue`` stop waiting; an issue not kept is passed by."""
        data = self._read()
        if data.pop(str(issue), None) is not None:
            _write(self._path, data)

    def document(self) -> dict[str, object]:
        """The waiting entries as one ``dev-org.inbox.v1`` document."""
        return {"schema": SCHEMA, "entries": [asdict(entry) for entry in self.entries()]}


def keep_outside(inbox: InboxFile, issues: list[InboxEntry], trusted: frozenset[str]) -> list[int]:
    """Store each issue whose author is not trusted; return the numbers the loop may pick."""
    pickable: list[int] = []
    for issue in issues:
        if issue.author in trusted:
            pickable.append(issue.issue)
        else:
            inbox.add(issue)
    return pickable


def body_fingerprint(body: str) -> str:
    """The fingerprint of an issue's body: its SHA-256, so any edit changes it."""
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


class AcceptedBodies:
    """The body fingerprint each accepted issue from outside had when accepted (issue #5283)."""

    def __init__(self, path: pathlib.Path | None = None) -> None:
        """Keep the fingerprints in ``path``, by default dev-org's own; it appears on the first write."""
        self._path = path if path is not None else forms.outside_accepted_path()

    def _read(self) -> dict[str, str]:
        if not self._path.exists():
            return {}
        loaded = json.loads(self._path.read_text(encoding="utf-8"))
        return {str(key): str(value) for key, value in loaded.items()} if isinstance(loaded, dict) else {}

    def fingerprint(self, issue: int) -> str | None:
        """The fingerprint kept for ``issue``, or None before its first look as accepted."""
        return self._read().get(str(issue))

    def keep(self, issue: int, body: str) -> None:
        """Keep the fingerprint of ``body`` as the accepted text of ``issue``."""
        data = self._read()
        data[str(issue)] = body_fingerprint(body)
        _write(self._path, data)


def _write(path: pathlib.Path, data: Mapping[str, object]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, sort_keys=True), encoding="utf-8")


def _entry(raw: dict[str, object]) -> InboxEntry:
    return InboxEntry(
        issue=int(str(raw.get("issue", 0))),
        title=str(raw.get("title", "")),
        body=str(raw.get("body", "")),
        author=str(raw.get("author", "")),
        url=str(raw.get("url", "")),
        seen_at=str(raw.get("seen_at", "")),
    )


__all__ = ["SCHEMA", "AcceptedBodies", "InboxEntry", "InboxFile", "body_fingerprint", "keep_outside"]
