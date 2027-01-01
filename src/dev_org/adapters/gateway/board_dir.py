"""The board seam (GEN-R44): a board kept as files in a folder.

``DEVORG_BOARD_DIR`` names a folder holding the board the way ``gh issue
view`` prints it: ``issues/<n>.json`` for each issue (number, title, body,
labels, milestone, state, comments) and ``project.json`` with each card's
column and ``Now``. dev-org writes back to these files and adds one line
to ``writes.jsonl`` for each write, and never touches the hub (GEN-R44,
DEL-R38): a test stands this folder in for the real board, and the story's
board is kept exactly this way (story.md, "How the story is used as a
fixture").

The adapter speaks the same ``BoardAdapter`` contract as the GitHub board
adapter, so the loop cannot tell a folder from the hub — that is the
point of the seam.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path
from typing import TYPE_CHECKING

from dev_org.adapters.gateway.clock import Clock, parse_clock
from dev_org.model.board.board_states import redated
from dev_org.model.contracts.adapter_contracts import seam_names

if TYPE_CHECKING:
    from datetime import datetime

#: The setting that names the board folder (GEN-R44).
BOARD_DIR_ENV = seam_names.BOARD_DIR_ENV

#: The project file inside the board folder, with each card's column and Now.
PROJECT_FILENAME = "project.json"

#: The record of every write dev-org makes to the board folder (GEN-R44).
WRITES_FILENAME = "writes.jsonl"

#: The issue fields dev-org owns and writes back (the board contract).
OWNED_FIELDS = frozenset({"state", "labels", "body", "title", "comments", "milestone"})


class BoardDirError(RuntimeError):
    """The board folder cannot be read or does not hold the GEN-R44 shape."""


def _label_names(issue: Mapping[str, object]) -> list[str]:
    """The issue's label names, from ``gh`` label objects or plain strings."""
    labels = issue.get("labels")
    if not isinstance(labels, list):
        return []
    names: list[str] = []
    for label in labels:
        if isinstance(label, Mapping):
            names.append(str(label.get("name") or ""))
        elif isinstance(label, str):
            names.append(label)
    return [name for name in names if name]


def _as_gh_labels(names: list[str]) -> list[dict[str, str]]:
    """Label names back in the ``gh issue view`` shape the files hold."""
    return [{"name": name} for name in names]


def _json_line(text: str) -> dict[str, object]:
    """One line of the write log as an object; a broken line reads as empty."""
    try:
        parsed = json.loads(text)
    except ValueError:
        return {}
    return parsed if isinstance(parsed, dict) else {}


class BoardDirAdapter:
    """The board as a folder: read the files, write the files, log the writes."""

    def __init__(self, directory: str | Path, clock: Clock | None = None) -> None:
        """Bind the adapter to the board folder named by ``DEVORG_BOARD_DIR``."""
        self.directory = Path(directory)
        self.clock = clock if clock is not None else Clock()

    @property
    def issues_dir(self) -> Path:
        """The folder holding one ``issues/<n>.json`` per issue."""
        return self.directory / "issues"

    @property
    def project_path(self) -> Path:
        """The project file with each card's column and ``Now``."""
        return self.directory / PROJECT_FILENAME

    @property
    def writes_path(self) -> Path:
        """The file one line is appended to for each write."""
        return self.directory / WRITES_FILENAME

    # -- the board contract (core.adapter_contracts.board.BoardAdapter) ------

    def fetch_changes(self) -> list[dict[str, object]]:
        """Every issue in the folder, in the common work model the loop sees."""
        if not self.issues_dir.is_dir():
            msg = f"the board folder holds no issues directory: {self.issues_dir}"
            raise BoardDirError(msg)
        issues: list[dict[str, object]] = []
        for path in sorted(self.issues_dir.glob("*.json")):
            raw = self._load_json(path)
            number = str(raw.get("number") or path.stem)
            issues.append(
                {
                    "external_id": number,
                    "number": int(number) if number.isdigit() else number,
                    "title": str(raw.get("title") or ""),
                    "body": str(raw.get("body") or ""),
                    "state": str(raw.get("state") or "OPEN"),
                    "labels": _label_names(raw),
                    "milestone": raw.get("milestone"),
                    "comments": raw.get("comments") or [],
                }
            )
        return issues

    def read_issue(self, external_id: str) -> dict[str, object]:
        """One issue file as the common work model; a missing file is an error."""
        path = self.issues_dir / f"{external_id}.json"
        if not path.is_file():
            msg = f"the board folder holds no issue {external_id}"
            raise BoardDirError(msg)
        raw = self._load_json(path)
        return {
            "external_id": external_id,
            "number": int(external_id) if external_id.isdigit() else external_id,
            "title": str(raw.get("title") or ""),
            "body": str(raw.get("body") or ""),
            "state": str(raw.get("state") or "OPEN"),
            "labels": _label_names(raw),
            "milestone": raw.get("milestone"),
            "comments": raw.get("comments") or [],
        }

    def update_issue(self, external_id: str, fields: Mapping[str, object]) -> None:
        """Write the owned fields back to ``issues/<n>.json`` and log the write."""
        owned = {key: value for key, value in fields.items() if key in OWNED_FIELDS}
        if not owned:
            return
        path = self.issues_dir / f"{external_id}.json"
        raw: dict[str, object] = self._load_json(path) if path.is_file() else {"number": int(external_id)}
        for key, value in owned.items():
            if key == "labels" and isinstance(value, list):
                raw["labels"] = _as_gh_labels([str(name) for name in value])
            else:
                raw[key] = value
        self._dump_json(path, raw)
        self._append_write("issue", int(external_id) if external_id.isdigit() else external_id, owned)

    # -- the project board ---------------------------------------------------

    def read_project(self) -> dict[str, object]:
        """The project file: the project's name, the stamp and the cards."""
        if not self.project_path.is_file():
            return {"project": "", "stamp": None, "cards": []}
        return self._load_json(self.project_path)

    def project_name(self) -> str:
        """The project as ``owner/name``, from the project file."""
        return str(self.read_project().get("project") or "")

    def card_column(self, number: int) -> str:
        """The column an issue's card stands in, or an empty string when it has no card."""
        raw_cards = self.read_project().get("cards")
        for card in raw_cards if isinstance(raw_cards, list) else []:
            if isinstance(card, dict) and card.get("number") == number:
                return str(card.get("column") or "")
        return ""

    def write_card(self, number: int, column: str, now: str) -> None:
        """Move one card to its column with its ``Now``, and log the write."""
        project = self.read_project()
        raw_cards = project.get("cards")
        cards = [card for card in raw_cards if isinstance(card, dict)] if isinstance(raw_cards, list) else []
        cards = [card for card in cards if card.get("number") != number]
        cards.append({"number": number, "column": column, "now": now})
        cards.sort(key=lambda card: str(card.get("number")))
        project["cards"] = cards
        project["stamp"] = self._stamp()
        self._dump_json(self.project_path, project)
        self._append_write("card", number, {"column": column, "now": now})

    def redate_now_lines(self, now: datetime) -> list[int]:
        """Give each card's bare time from an earlier day its date, and return those cards (BOARD-R19).

        A card's line was written at its newest card write in ``writes.jsonl``;
        a card with no such write is left alone, since its day is unknown.
        """
        written = self._card_written_at()
        changed: list[int] = []
        for card in self._cards():
            number, line = card.get("number"), str(card.get("now") or "")
            at = written.get(number)
            if at is None or not isinstance(number, int):
                continue
            fresh = redated(line, at, now=now)
            if fresh != line:
                self.write_card(number, str(card.get("column") or ""), fresh)
                changed.append(number)
        return changed

    def _cards(self) -> list[dict[str, object]]:
        """The project file's cards, skipping anything that is not one."""
        raw_cards = self.read_project().get("cards")
        return [card for card in raw_cards if isinstance(card, dict)] if isinstance(raw_cards, list) else []

    def _card_written_at(self) -> dict[object, datetime]:
        """When each card's line was last written, from the write log."""
        if not self.writes_path.is_file():
            return {}
        written: dict[object, datetime] = {}
        for text in self.writes_path.read_text(encoding="utf-8").splitlines():
            line = _json_line(text)
            if line.get("write") == "card" and isinstance(line.get("at"), str):
                written[line.get("number")] = parse_clock(str(line["at"]))
        return written

    # -- the files -----------------------------------------------------------

    def _append_write(self, what: str, number: object, fields: dict[str, object]) -> None:
        """One line of JSON for each write dev-org makes to the folder."""
        line = {
            "at": self.clock.now().isoformat(),
            "write": what,
            "number": number,
            "fields": fields,
        }
        self.writes_path.parent.mkdir(parents=True, exist_ok=True)
        with self.writes_path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(line, ensure_ascii=True, sort_keys=True) + "\n")

    def _stamp(self) -> str:
        """The board's own stamp: when dev-org last made it true."""
        return self.clock.now().strftime("%Y-%m-%dT%H:%M:%SZ")

    @staticmethod
    def _load_json(path: Path) -> dict[str, object]:
        """Read one JSON file as an object; a broken file is an error, not a gap."""
        try:
            parsed = json.loads(path.read_text(encoding="utf-8"))
        except OSError, ValueError:
            msg = f"the board file cannot be read: {path}"
            raise BoardDirError(msg) from None
        if not isinstance(parsed, dict):
            msg = f"the board file is not an object: {path}"
            raise BoardDirError(msg)
        return parsed

    @staticmethod
    def _dump_json(path: Path, data: Mapping[str, object]) -> None:
        """Write one JSON file, readable, keys sorted."""
        path.parent.mkdir(parents=True, exist_ok=True)
        text = json.dumps(data, indent=2, sort_keys=True, ensure_ascii=True)
        path.write_text(text + "\n", encoding="utf-8")


__all__ = [
    "BOARD_DIR_ENV",
    "OWNED_FIELDS",
    "PROJECT_FILENAME",
    "WRITES_FILENAME",
    "BoardDirAdapter",
    "BoardDirError",
]
