"""Local file-based board adapter: the same board contract, on local files.

The board adapter's internal work model is provider-neutral and uses stable
internal project and issue IDs. A simple local adapter stores projects and
issues as readable files in the workspace and implements the same contract as
external board adapters (section 4). It is used first for development and
contract tests and small local workflows; it is not a parallel backlog when an
external board is the project's authoritative source.

This adapter shares the ``dev-org.work.v1`` export format and the
``BoardAdapter`` contract with the GitHub and Redmine adapters, so a project
can move between them and back (issue #102 / A72).
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

from dev_org.gateway.migration import WORK_V1

#: The local states that count as a closed issue, in lower case.
_CLOSED = frozenset({"done", "closed"})


def _milestone_title(milestone: object) -> str:
    """The title of a stored milestone, kept as a title or as a ``gh`` object."""
    if isinstance(milestone, dict):
        return str(milestone.get("title") or "")
    return str(milestone or "")


class LocalBoard:
    """A project's issues stored as one JSON file per issue in a directory.

    Directories and files are plain text so a human or agent can read the
    board's content without the adapter. A missing file is an absent issue.
    """

    def __init__(self, directory: str | Path) -> None:
        """Bind the store to a workspace directory, creating it if needed."""
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True)

    def list_issues(self) -> list[dict[str, object]]:
        """Return every stored issue; malformed files are skipped, never guessed."""
        issues: list[dict[str, object]] = []
        for path in sorted(self.directory.glob("*.json")):
            issue = self._load(path)
            if issue is not None:
                issues.append(issue)
        return issues

    def get_issue(self, external_id: str) -> dict[str, object]:
        """Return one stored issue; a missing or broken file is a KeyError."""
        issue = self._load(self._path(external_id))
        if issue is None:
            msg = f"no issue {external_id} in {self.directory}"
            raise KeyError(msg)
        return issue

    def save_issue(self, external_id: str, fields: dict[str, object]) -> None:
        """Merge owned fields into the issue's file, keeping its revision."""
        path = self._path(external_id)
        current = (self._load(path) or {}) if path.exists() else {}
        previous = int(str(current.get("revision", 0)))
        stored = {**current, **fields, "revision": str(previous + 1)}
        path.write_text(self._dump(stored))

    def _path(self, external_id: str) -> Path:
        """The file for one issue; the id is a single safe filename token."""
        if "/" in external_id or "\\" in external_id or external_id in {"", ".", ".."}:
            msg = f"unsafe external id for a local file: {external_id!r}"
            raise ValueError(msg)
        return self.directory / f"{external_id}.json"

    def _load(self, path: Path) -> dict[str, object] | None:
        """Read one issue file as a dict, or None when it cannot be parsed."""
        try:
            parsed = json.loads(path.read_text(encoding="utf-8"))
        except OSError, ValueError:
            return None
        if not isinstance(parsed, dict):
            return None
        return dict(parsed)

    def _dump(self, issue: dict[str, object]) -> str:
        """Serialize one issue to readable JSON."""
        return json.dumps(issue, indent=2, sort_keys=True, ensure_ascii=True)


class LocalBoardAdapter:
    """Talk to a local file-based board behind the board contract (section 4)."""

    def __init__(self, *, board: LocalBoard) -> None:
        """Bind the adapter to the local board store."""
        self.board = board

    # -- BoardAdapter contract (section 4) ---------------------------------

    def fetch_changes(self) -> list[dict[str, object]]:
        """Return open issues as the common work model."""
        return [
            self.read_issue(str(issue["external_id"]))
            for issue in self.board.list_issues()
            if issue.get("state") != "Done"
        ]

    def read_issue(self, external_id: str) -> dict[str, object]:
        """Return one issue in the common work model."""
        issue = self.board.get_issue(external_id)
        labels = issue.get("labels")
        row: dict[str, object] = {
            "external_id": str(issue["external_id"]),
            "revision": str(issue.get("revision", "")),
            "title": issue.get("title", ""),
            "state": issue.get("state", ""),
            "labels": list(labels) if isinstance(labels, list) else [""],
            "body": issue.get("body") or "",
        }
        if issue.get("milestone"):
            row["milestone"] = str(issue["milestone"])
        return row

    def update_issue(self, external_id: str, fields: dict[str, object]) -> None:
        """Update only the owned fields of an issue, linking its external id."""
        owned_names = {"state", "labels", "body", "title", "priority"}
        owned: dict[str, object] = {"external_id": external_id}
        owned.update({k: v for k, v in fields.items() if k in owned_names})
        self.board.save_issue(external_id, owned)

    def create_issue(self, *, title: str, body: str, labels: tuple[str, ...], milestone: str | None) -> str:
        """Create one issue with its labels and, when named, its milestone.

        The local board numbers its issues from the files it holds, so a new
        issue takes the next number past the largest one already stored and
        reuses the same owned-field write as an update (A09, A72). A milestone
        is stored as its title, as the board's read keeps it.
        """
        number = str(self._next_number())
        fields: dict[str, object] = {"title": title, "body": body, "state": "Open"}
        if labels:
            fields["labels"] = list(labels)
        self.update_issue(number, fields)
        if milestone:
            self.board.save_issue(number, {"milestone": milestone})
        return number

    def _next_number(self) -> int:
        """The next issue number: one past the largest numeric id stored."""
        highest = 0
        for issue in self.board.list_issues():
            external = str(issue.get("external_id") or "")
            if external.isdigit() and int(external) > highest:
                highest = int(external)
        return highest + 1

    # -- MilestoneBoard contract (BOARD-R26) -------------------------------

    def milestone_issues(self, title: str) -> list[dict[str, object]]:
        """Every stored issue whose milestone is ``title``, open and closed.

        A milestone is kept as its title or as ``gh``'s ``{"title": ...}``;
        an issue in ``Done`` or ``closed`` is closed, every other one open.
        ``number`` is the issue's own id, as its file names it.
        """
        return [
            {
                "number": issue["external_id"],
                "state": "closed" if str(issue.get("state", "")).lower() in _CLOSED else "open",
                "state_reason": str(issue.get("state_reason") or ""),
            }
            for issue in self.board.list_issues()
            if _milestone_title(issue.get("milestone")) == title
        ]

    # -- export (section 4: dev-org.work.v1) -------------------------------

    def export_work_v1(self) -> dict[str, object]:
        """Export every issue in the versioned format, preserving internal IDs.

        The format is ``dev-org.work.v1``: issues, status, priority, labels,
        and the provider's own external id as named metadata. Internal ids
        are preserved, so an import can keep the mapping (A09, A72).
        """
        issues = [
            {
                "external_id": str(issue["external_id"]),
                "internal_id": issue.get("internal_id"),
                "title": issue.get("title", ""),
                "status": issue.get("state", ""),
                "priority": issue.get("priority", "P2"),
                "labels": issue.get("labels", []),
                "body": issue.get("body", ""),
            }
            for issue in self.board.list_issues()
        ]
        return {
            "schema": WORK_V1,
            "project_id": "p-1",
            "exported_at": datetime.now(UTC).isoformat(),
            "issues": issues,
        }


__all__ = ["LocalBoard", "LocalBoardAdapter"]
