"""The epic-close check reads only the number right after ``Closes #`` (issue #6199).

The ``epic-close`` job in CI refuses a pull request that closes an epic with
open children. It once took every number on a closing line, so
``Closes #6169 (issue #6169), which is part of epic #198.`` was read as closing
epic #198 too, and PR #6198 failed although it closed only issue #6169. These
tests run the job's own extraction line from the workflow, through bash, on
sample bodies.
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent
WORKFLOW = (ROOT / ".github/workflows/checks.yml").read_text()


def _extraction() -> str:
    """The ``closes=$(...)`` command of the epic-close job, joined to one line."""
    job = re.search(r"^  epic-close:\n(.*?)(?=^  [a-z][a-z0-9-]*:\n)", WORKFLOW, re.MULTILINE | re.DOTALL)
    assert job, "no `epic-close` job in .github/workflows/checks.yml"
    command = re.search(r"^\s*(closes=\$\(.*?\| sort -u\))", job.group(1), re.MULTILINE | re.DOTALL)
    assert command, "no `closes=` line in the epic-close job"
    return re.sub(r"\\\n\s*", "", command.group(1))


def _closes(body: str) -> list[str]:
    script = f'{_extraction()}\nprintf "%s" "$closes"'
    done = subprocess.run(
        ["bash", "-c", script],
        env={"body": body, "PATH": "/usr/bin:/bin"},
        capture_output=True,
        text=True,
        check=True,
    )
    return done.stdout.split()


def test_a_closing_line_that_names_its_epic_closes_only_the_issue() -> None:
    body = "Intent.\nCloses #6169 (issue #6169), which is part of epic #198.\n"
    assert _closes(body) == ["6169"]


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        ("Closes #12", ["12"]),
        ("- Closes #12", ["12"]),
        ("Closes #12\nCloses #7", ["12", "7"]),
        ('A sentence where "Closes #14" fails.', []),
    ],
)
def test_the_closing_lines_still_read_as_before(body: str, expected: list[str]) -> None:
    assert sorted(_closes(body)) == sorted(expected)
