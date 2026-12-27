#!/usr/bin/env python3
"""Tell whether every collected test ran in exactly one CI group.

The suite runs split over several groups. A group that drops tests still
leaves each job green, so this script adds up the tests in the groups'
JUnit files (passed, failed and skipped) and compares the sum with the
number a collect-only run found. A test that appears in two files is named,
since a duplicate could hide a test that never ran, and a missing or
unreadable file fails the check instead of counting as zero.

Usage: python scripts/ci_test_count.py --collected <n> <junit.xml>...
"""

from __future__ import annotations

import argparse
import sys
from collections import Counter
from pathlib import Path
from xml.etree.ElementTree import Element, ParseError, XMLPullParser


class JunitError(Exception):
    """A JUnit file could not be read."""


def test_ids(path: Path) -> list[str]:
    """Return the id of every test case in one JUnit file."""
    parser: XMLPullParser[Element] = XMLPullParser(events=("end",))
    try:
        parser.feed(path.read_text(encoding="utf-8"))
        parser.close()
    except (OSError, UnicodeDecodeError, ParseError) as exc:
        message = f"cannot read JUnit file {path}: {exc}"
        raise JunitError(message) from exc
    cases = [e[-1] for e in parser.read_events() if isinstance(e[-1], Element)]
    return [_case_id(c) for c in cases if c.tag == "testcase"]


def _case_id(case: Element) -> str:
    return f"{case.get('classname', '')}::{case.get('name', '')}"


def problems(collected: int, paths: list[Path]) -> list[str]:
    """Return every reason the groups do not match the collected count."""
    counts: Counter[str] = Counter()
    errors = []
    for path in paths:
        try:
            counts.update(test_ids(path))
        except JunitError as exc:
            errors.append(str(exc))
    if errors:
        return errors
    found = [f"test ran in more than one group: {tid}" for tid, n in counts.items() if n > 1]
    ran = sum(counts.values())
    if ran != collected:
        found.append(f"groups ran {ran} of {collected} collected tests")
    return found


def main(argv: list[str] | None = None) -> int:
    """Check the groups' JUnit files against the collected count."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--collected", type=int, required=True)
    parser.add_argument("junit", nargs="+", type=Path)
    args = parser.parse_args(argv)
    found = problems(args.collected, args.junit)
    for line in found:
        sys.stderr.write(f"{line}\n")
    if found:
        return 1
    sys.stdout.write(f"groups ran all {args.collected} collected tests\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
