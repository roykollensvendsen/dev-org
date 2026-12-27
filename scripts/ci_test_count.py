#!/usr/bin/env python3
"""Tell whether every collected test ran in exactly one CI group.

The suite runs split over several groups. A group that drops tests still
leaves each job green, so this script adds up the tests in the groups'
JUnit files (passed, failed and skipped) and compares the sum with the
number a collect-only run found. A test that appears in two files is named,
since a duplicate could hide a test that never ran, and a missing or
unreadable file fails the check instead of counting as zero.

Usage: ``python scripts/ci_test_count.py --collected <n> <junit.xml>...``

The aggregate job in ``.github/workflows/checks.yml`` still calls the older
form, ``python scripts/ci_test_count.py JUNIT_DIR COLLECTED_COUNT``, which
checks every ``*.xml`` under the folder; a folder with none fails the check.
"""

from __future__ import annotations

import argparse
import sys
from collections import Counter
from pathlib import Path
from xml.etree.ElementTree import Element, ParseError, XMLPullParser

#: The older call's two arguments: the JUnit folder and the collected count.
_FOLDER_ARGC = 2


class JunitError(Exception):
    """A JUnit file could not be read."""


def test_ids(path: Path) -> list[str]:
    """Return the id of every test case in one JUnit file.

    A missing, undecodable or malformed file raises ``JunitError`` naming the
    file, so it can never pass as a group that ran no tests.
    """
    parser: XMLPullParser[Element] = XMLPullParser(events=("end",))
    try:
        parser.feed(path.read_text(encoding="utf-8"))
        parser.close()
    except (OSError, UnicodeDecodeError, ParseError) as exc:
        message = f"cannot read JUnit file {path}: {exc}"
        raise JunitError(message) from exc
    elements = [event[-1] for event in parser.read_events()]
    return [_case_id(e) for e in elements if isinstance(e, Element) and e.tag == "testcase"]


def _case_id(case: Element) -> str:
    return f"{case.get('classname', '')}::{case.get('name', '')}"


def problems(collected: int, paths: list[Path]) -> list[str]:
    """Return every reason the groups' files do not match the collected count.

    An unreadable file stops the count, since any sum without it is wrong.
    Otherwise each test that ran in more than one group is named, and the
    sum is held against the collected count.
    """
    counts: Counter[str] = Counter()
    errors = []
    for path in paths:
        try:
            counts.update(test_ids(path))
        except JunitError as exc:
            errors.append(str(exc))
    if errors:
        return errors
    found = [f"test ran in more than one group: {tid}" for tid, n in sorted(counts.items()) if n > 1]
    ran = sum(counts.values())
    if ran != collected:
        found.append(f"groups ran {ran} of {collected} collected tests")
    return found


def _folder_call(argv: list[str]) -> list[str]:
    """Turn the older ``JUNIT_DIR COLLECTED_COUNT`` call into the new form.

    A folder with no JUnit file is passed on as itself, so the reader names it
    as unreadable rather than counting it as zero tests.
    """
    if len(argv) != _FOLDER_ARGC or argv[0].startswith("-"):
        return argv
    folder = Path(argv[0])
    files = [str(p) for p in sorted(folder.rglob("*.xml"))] or [str(folder)]
    return ["--collected", argv[1], *files]


def main(argv: list[str] | None = None) -> int:
    """Check the groups' JUnit files against the collected count."""
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--collected", type=int, required=True)
    parser.add_argument("junit", nargs="+", type=Path)
    args = parser.parse_args(_folder_call(sys.argv[1:] if argv is None else argv))
    found = problems(args.collected, args.junit)
    for line in found:
        sys.stdout.write(f"::error::{line}\n")
    if found:
        return 1
    sys.stdout.write(f"groups ran all {args.collected} collected tests\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
