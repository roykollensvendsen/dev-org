#!/usr/bin/env python3
"""List the accepted decision records that no specification page names (issue #5617).

dev-org is meant to be built again from its specification alone. A decision
record, a short page under ``decisions/`` that says what was chosen and why,
binds the next builder only once a specification page states it (GEN-R53).
This list names each accepted record whose number stands neither in
``dev-org-specification.md`` nor in a page under ``spec/``.

A page that names a record may still leave out its rule, so the list shows the
clear gaps and does not claim to find them all.

    python scripts/unstated_decisions.py
    python scripts/unstated_decisions.py --json

A record that is proposed, rejected or replaced is left out. A record whose
status cannot be read is listed as unreadable, whether or not a page names it.
The list is a report and not a gate: it exits 0 whatever it finds, and 2 when
the records or the specification are not there to read.
"""

from __future__ import annotations

import argparse
import json
import pathlib
import re
import sys
from dataclasses import dataclass

SCHEMA = "dev-org.unstated-decisions.v1"
ACCEPTED = "accepted"
UNREADABLE = "unreadable"
REPLACED = "replaced"
#: The first word of a status, and what it means for this list.
_MEANINGS = {
    "accepted": ACCEPTED,
    "proposed": "proposed",
    "rejected": "rejected",
    "superseded": REPLACED,
    "replaced": REPLACED,
}
_NUMBER = re.compile(r"\bADR-DEV-\d+\b")
_TITLE = re.compile(r"^# (?:ADR-DEV-\d+:\s*)?(.+)$", re.MULTILINE)
#: A status is a section of its own, or a row of the record's table.
_STATUS_SECTION = re.compile(r"^## Status[ \t]*\n(.*?)(?=^## |\Z)", re.MULTILINE | re.DOTALL)
_STATUS_ROW = re.compile(r"^\| *Status *\|(.*)\|[ \t]*$", re.MULTILINE)
#: A sentence that opens with this replaces the whole record, not a part of it.
_REPLACED_LATER = re.compile(r"[.;]\s+(?:Superseded|Replaced) by\b")
_NONE = "A specification page names every accepted decision record."


@dataclass(frozen=True)
class Record:
    """One decision record: its number, its title and what its status means."""

    number: str
    title: str
    status: str


def status_of(text: str) -> str:
    """What a record's status means, or ``unreadable`` when it has none this list knows."""
    found = _STATUS_SECTION.search(text) or _STATUS_ROW.search(text)
    status = found.group(1).strip() if found else ""
    first = re.match(r"[A-Za-z]+", status)
    meaning = _MEANINGS.get(first.group(0).lower(), UNREADABLE) if first else UNREADABLE
    if meaning == ACCEPTED and _REPLACED_LATER.search(status):
        return REPLACED
    return meaning


def read_record(path: pathlib.Path) -> Record:
    """The record in one file; a broken character never hides the file."""
    text = path.read_text(encoding="utf-8", errors="replace")
    number = _NUMBER.match(path.name)
    title = _TITLE.search(text)
    return Record(
        number=number.group(0) if number else path.stem,
        title=title.group(1).strip() if title else path.stem,
        status=status_of(text),
    )


def named_numbers(root: pathlib.Path) -> set[str]:
    """Every record number the specification and its pages name."""
    pages = [root / "dev-org-specification.md", *sorted((root / "spec").rglob("*.md"))]
    return {
        number
        for page in pages
        for number in _NUMBER.findall(page.read_text(encoding="utf-8", errors="replace"))
    }


def findings(records: list[Record], named: set[str]) -> tuple[list[Record], list[Record]]:
    """The accepted records no page names, and the records whose status cannot be read."""
    unstated = [record for record in records if record.status == ACCEPTED and record.number not in named]
    unreadable = [record for record in records if record.status == UNREADABLE]
    return unstated, unreadable


def lines(unstated: list[Record], unreadable: list[Record]) -> list[str]:
    """The list as text: one line per record, and words when no accepted one is missing."""
    said = [f"{record.number}: {record.title}" for record in unstated] or [_NONE]
    said.extend(f"{record.number}: {record.title} (unreadable status)" for record in unreadable)
    return said


def document(unstated: list[Record], unreadable: list[Record]) -> dict[str, object]:
    """The same facts as one JSON-ready object with a schema name."""
    return {
        "schema": SCHEMA,
        "unstated": [{"number": record.number, "title": record.title} for record in unstated],
        "unreadable": [{"number": record.number, "title": record.title} for record in unreadable],
    }


def main(argv: list[str] | None = None) -> int:
    """Read the records and the specification under the root, and print the list."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--root",
        type=pathlib.Path,
        default=pathlib.Path(__file__).resolve().parents[1],
        help="the repository to read, this one unless given",
    )
    parser.add_argument("--json", action="store_true", help="print one document instead of lines")
    args = parser.parse_args(argv)

    paths = sorted((args.root / "decisions").glob("ADR-*.md"))
    if not paths:
        sys.stderr.write(f"error: no decision record under {args.root / 'decisions'}\n")
        return 2
    try:
        named = named_numbers(args.root)
    except OSError as error:
        sys.stderr.write(f"error: the specification cannot be read: {error}\n")
        return 2
    unstated, unreadable = findings([read_record(path) for path in paths], named)
    if args.json:
        sys.stdout.write(json.dumps(document(unstated, unreadable), ensure_ascii=False) + "\n")
    else:
        sys.stdout.write("\n".join(lines(unstated, unreadable)) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
