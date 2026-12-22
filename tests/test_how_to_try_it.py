"""An issue names the command a person runs to try the change, and the delivery runs it (issue #2855)."""

from __future__ import annotations

from pathlib import Path

import pytest

from dev_org.core.slice_parser import TRY_HEADING, parse_issue, try_command

ROOT = Path(__file__).resolve().parents[1]
SLICE = (
    "## Why\n\nWords.\n\n## Acceptance criteria\n\n- [ ] One\n- [ ] Two\n\n"
    "{part}## Expected files\n\n- src/a.py\n\n## Depends on\n\n- nothing\n"
)


@pytest.mark.parametrize(
    ("part", "command"),
    [
        ("`dev-org status`", "dev-org status"),
        ("Run this:\n\n- `dev-org status`", "dev-org status"),
        ("```bash\n$ dev-org status\n```", "dev-org status"),
        ("<!-- `dev-org status` -->", ""),
        ("Open `the page` and look.", ""),
    ],
)
def test_an_issue_names_the_command_to_try(part: str, command: str) -> None:
    """Criterion 1: the command is read, the issue still follows the grammar, and the form tells of it."""
    body = SLICE.format(part=f"{TRY_HEADING}\n\n{part}\n\n")

    assert try_command(body) == command
    assert parse_issue(body, labels=("type:delivery", "prio:1")).is_slice
    template = (ROOT / ".github/ISSUE_TEMPLATE/slice.md").read_text(encoding="utf-8")
    assert f"{TRY_HEADING}\n\n<!-- Optional. The one command a person runs" in template
    assert try_command(template) == ""
