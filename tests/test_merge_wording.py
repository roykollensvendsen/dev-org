"""The merge pass is described as it runs, never as a serial queue (issue #4124).

Since issue #1376 one merge pass arms every PR that clears the gates. On
25.12 a wait message that still claimed "one PR at a time" was read as the
behaviour and led to issue #4115 on a false premise.
"""

from __future__ import annotations

from pathlib import Path

from dev_org.entries.cli import completion

SOURCE = Path(__file__).resolve().parent.parent / "src" / "dev_org"
STALE = "one PR at a time"


def test_no_source_file_claims_one_pr_at_a_time() -> None:
    """AC3: no file under src/dev_org says the merge pass takes one PR at a time."""
    stale = [
        str(path.relative_to(SOURCE))
        for path in sorted(SOURCE.rglob("*.py"))
        if "tests" not in path.relative_to(SOURCE).parts and STALE in path.read_text(encoding="utf-8")
    ]
    assert stale == []


def test_the_merge_help_line_says_every_gated_pr_is_armed() -> None:
    """AC2: the merge command's help line describes arming every PR that clears the gates."""
    line = completion.COMMAND_HELP["merge"]
    assert "every PR that clears the gates" in line
