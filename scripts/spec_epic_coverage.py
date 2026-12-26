#!/usr/bin/env python3
"""Name the requirements a new project's specification leaves to no epic (issue #4310).

Before a project starts, the start-project skill writes a specification and a
set of epics, and says every requirement belongs to an epic. Today a person
compares the two by eye, and a requirement nobody planned stays invisible until
the project stalls. This check reads the requirement ids from a specification
folder and the bodies of the given epics, and names the ids no epic body
claims.

It reads the disk only: a specification folder of Markdown pages and one body
file per epic, named by its number (``12.md``). It talks to no network and no
live board, so it is safe to run before anything is filed.

    python scripts/spec_epic_coverage.py spec/ 12.md 45.md
    python scripts/spec_epic_coverage.py --json spec/ 12.md 45.md

Without ``--json`` it prints one line per requirement no epic claims, and a
single line that says all are claimed when nothing is missing; it exits 1 when
any id is unclaimed and 0 when all are claimed. With ``--json`` it prints one
document that lists every requirement id with the epic numbers that claim it,
an empty list for an unclaimed one, and exits the same way.
"""

from __future__ import annotations

import argparse
import json
import pathlib
import re
import sys

#: A line that defines a requirement: ``**R1.**`` or ``**GEN-R37**``, with a dropped mark.
_DEFINITION = re.compile(r"^\**\s*(?P<id>[A-Z]+-R\d+|R\d+)(?P<dropped>\s*\(dropped\))?\s*[.**]")
#: The one line a report prints when every requirement is claimed.
_ALL_CLAIMED = "every requirement belongs to an epic"


def requirements(folder: pathlib.Path) -> list[str]:
    """The requirement ids a specification folder defines, in order, unique.

    A dropped requirement (``R3 (dropped)``) was given up and so needs no epic,
    and is left out, the way the structure check treats a dropped number.
    """
    found: list[str] = []
    for page in sorted(folder.rglob("*.md")):
        for line in page.read_text(encoding="utf-8").splitlines():
            match = _DEFINITION.match(line)
            if match is not None and not match.group("dropped") and match.group("id") not in found:
                found.append(match.group("id"))
    return found


def epic_number(path: pathlib.Path) -> int:
    """The epic's number, from its body file's name (``12.md`` is epic 12)."""
    stem = path.stem
    if not stem.isdigit():
        message = f"{path} must be named by its epic number, like '12.md'"
        raise ValueError(message)
    return int(stem)


def claims(body: str, requirement: str) -> bool:
    """Whether an epic body names the requirement as a whole word."""
    return re.search(rf"\b{re.escape(requirement)}\b", body) is not None


def coverage(requirement_ids: list[str], epic_bodies: list[tuple[int, str]]) -> list[tuple[str, list[int]]]:
    """For each requirement, the numbers of the epics whose bodies name it."""
    out: list[tuple[str, list[int]]] = []
    for requirement in requirement_ids:
        claiming = [number for number, body in epic_bodies if claims(body, requirement)]
        out.append((requirement, claiming))
    return out


def unclaimed(facts: list[tuple[str, list[int]]]) -> list[str]:
    """The requirement ids no epic body claims, in their definition order."""
    return [requirement for requirement, claiming in facts if not claiming]


def lines(facts: list[tuple[str, list[int]]]) -> list[str]:
    """The report as text: one line per unclaimed id, or one line that all are claimed."""
    missing = unclaimed(facts)
    if not missing:
        return [_ALL_CLAIMED]
    return [f"{requirement}: no epic claims this requirement" for requirement in missing]


def document(facts: list[tuple[str, list[int]]]) -> dict[str, object]:
    """The report as one JSON-ready object: every id with the epics that claim it."""
    return {
        "requirements": [{"requirement": requirement, "epics": claiming} for requirement, claiming in facts]
    }


def _epic_bodies(paths: list[pathlib.Path]) -> list[tuple[int, str]]:
    """Each epic body file as its number and its text, in the given order."""
    bodies: list[tuple[int, str]] = []
    for path in paths:
        number = epic_number(path)
        bodies.append((number, path.read_text(encoding="utf-8")))
    return bodies


def main(argv: list[str] | None = None) -> int:
    """Read the specification folder and the epic bodies, and report the gaps."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("spec_folder", type=pathlib.Path, help="the project's specification folder")
    parser.add_argument("epic_bodies", nargs="+", type=pathlib.Path, help="an epic body file per epic")
    parser.add_argument("--json", action="store_true", help="print one document instead of lines")
    args = parser.parse_args(argv)

    if not args.spec_folder.is_dir():
        sys.stderr.write(f"error: no such specification folder: {args.spec_folder}\n")
        return 1
    requirement_ids = requirements(args.spec_folder)
    if not requirement_ids:
        sys.stderr.write(f"error: no requirement defined under {args.spec_folder}\n")
        return 1
    try:
        bodies = _epic_bodies(args.epic_bodies)
    except ValueError as error:
        sys.stderr.write(f"error: {error}\n")
        return 1
    facts = coverage(requirement_ids, bodies)
    missing = unclaimed(facts)
    if args.json:
        sys.stdout.write(json.dumps(document(facts), ensure_ascii=False) + "\n")
    else:
        for line in lines(facts):
            sys.stdout.write(line + "\n")
    sys.stdout.flush()
    return 1 if missing else 0


if __name__ == "__main__":
    sys.exit(main())
