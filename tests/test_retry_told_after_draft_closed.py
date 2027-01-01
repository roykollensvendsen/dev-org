"""A retry is told what failed even when its red draft was closed (issue #5214).

On 27 December PR #5273 went red on a view test with no recorded time. The
loop closed that draft and kept its branch. The next attempt continued the
branch with no open draft, so its prompt said nothing of the failure. It
changed nothing, opened PR #5288 on the same work, and CI went red again.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.core.delivery.attempts import retry_failures

if TYPE_CHECKING:
    import pathlib

_BRANCH = "devorg/5214-the-quality-tab-draws"
_TEST = "src/dev_org/core/delivery/steps/delivery/tests/test_durations_cover_the_suite.py::test_every_view_test_has_a_recorded_time"


def _git(common: pathlib.Path) -> object:
    """A git that answers only the question of where the repository's own data is."""

    def git(*args: str) -> str:
        assert args[0] == "rev-parse"
        return f"{common}\n"

    return git


def _kept(common: pathlib.Path) -> None:
    """The record PR #5273's attempt kept when its local checks failed."""
    failed = {"passed": False, "command": "uv run dev-org check", "tail": [f"FAILED {_TEST} - no time"]}
    retry_failures.save(_git(common), _BRANCH, {"results": [failed]})  # type: ignore[arg-type]


def test_a_retry_without_an_open_draft_is_told_what_failed_on_its_branch(tmp_path: pathlib.Path) -> None:
    _kept(tmp_path)

    text = retry_failures.note(_git(tmp_path), _BRANCH, None)  # type: ignore[arg-type]

    assert "## What failed last time" in text
    assert _TEST in text


def test_a_branch_with_nothing_kept_gives_no_paragraph(tmp_path: pathlib.Path) -> None:
    assert retry_failures.note(_git(tmp_path), _BRANCH, None) == ""  # type: ignore[arg-type]
