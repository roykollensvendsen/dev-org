#!/usr/bin/env python3
"""Refuse the gate when the groups' junit reports do not add up to the suite.

A group job only runs its own share of the tests, so a test that some day runs
in no group (or in two) would pass every group while the suite quietly loses
it. The planning job collects the whole suite once and hands the count down;
this script adds the test cases across every group's junit file and fails the
aggregate gate when the sum does not equal that collected count. A mismatch
means a test ran nowhere (or twice), so the change is refused with this
script's message. Counting the cases the groups really wrote is the ground
truth that complements the re-collection of ``ci_replay_check.py``, which only
proves the split would be a partition if the run went as planned.

Usage: ``python scripts/ci_test_count.py JUNIT_DIR COLLECTED_COUNT`` from the
repository root, where ``JUNIT_DIR`` holds each group's junit file and
``COLLECTED_COUNT`` is the whole-suite count the planning job collected.
"""

from __future__ import annotations

import sys
from pathlib import Path
from xml.etree.ElementTree import Element, XMLPullParser

#: The script's name plus its two arguments, the junit folder and the count.
_ARGC = 3


def sum_test_cases(junit_dir: Path) -> int:
    """The number of test cases across every junit file under ``junit_dir``.

    A junit file records every test that ran as a ``testcase`` element,
    including one that was skipped, so the sum is the total the groups actually
    executed. Missing files count as nothing; the caller fails on the shortfall.
    """
    total = 0
    for junit in sorted(junit_dir.rglob("*.xml")):
        parser: XMLPullParser[Element] = XMLPullParser(events=("end",))
        parser.feed(junit.read_text(encoding="utf-8"))
        parser.close()
        for event in parser.read_events():
            element = event[-1]
            if isinstance(element, Element) and element.tag == "testcase":
                total += 1
    return total


def main(argv: list[str]) -> int:
    """Sum the groups' junit cases and fail the gate on a mismatch."""
    if len(argv) != _ARGC:
        sys.stderr.write("usage: python scripts/ci_test_count.py JUNIT_DIR COLLECTED_COUNT\n")
        return 2
    junit_dir = Path(argv[1])
    try:
        collected = int(argv[2])
    except ValueError:
        sys.stdout.write(f"::error::the collected count '{argv[2]}' is not a whole number\n")
        return 2
    files = sorted(junit_dir.rglob("*.xml"))
    actual = sum_test_cases(junit_dir)
    sys.stdout.write(f"{len(files)} junit files report {actual} tests; the suite collects {collected}\n")
    if actual != collected:
        sys.stdout.write(
            "::error::the groups' junit files report "
            f"{actual} tests but the whole suite collects {collected}; "
            "a group dropped tests or a test ran twice\n"
        )
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
