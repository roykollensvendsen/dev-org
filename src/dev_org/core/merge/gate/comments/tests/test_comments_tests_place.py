"""The issue comments' tests lie in the comments folder, not the shared one (issue #6065)."""

from __future__ import annotations

from pathlib import Path

from dev_org.core.plan.modules import maintainers
from dev_org.entries.commands import tests_owners

HERE = Path(__file__).parent
ROOT = maintainers.default_root()
MODULE = "dev_org.core.merge.gate.comments"
MOVED = (
    "test_issue_comments.py",
    "test_not_a_slice.py",
    "test_no_rule_note.py",
    "test_comments_guide.py",
)

#: The shared test files that import only the comments module and have not
#: moved yet. Each later move takes its name off this list; nothing joins it.
NOT_YET_MOVED = frozenset(
    {
        "src/dev_org/core/merge/gate/comments/tests/test_comment_sentences.py",
        "src/dev_org/core/merge/gate/comments/tests/test_comment_text_helpers.py",
        "src/dev_org/core/merge/gate/comments/tests/test_github_text_width.py",
        "src/dev_org/core/merge/gate/comments/tests/test_inbox_comments.py",
    }
)


def _shared_files_of_comments_alone() -> set[str]:
    """Each shared test file whose only declared import is the comments module."""
    files = tests_owners.report(ROOT)["files"]
    return {entry["path"] for entry in files if set(entry["imports"]) == {MODULE}}


def test_the_test_owners_list_no_moved_comments_file_in_the_shared_folder() -> None:
    paths = {entry["path"] for entry in tests_owners.report(ROOT)["files"]}

    assert "tests/test_architecture.py" in paths
    assert not paths & {f"tests/{name}" for name in MOVED}
    assert all((HERE / name).is_file() for name in MOVED)


def _test_names(path: Path) -> list[str]:
    """The test functions a file defines, read from its text."""
    lines = path.read_text(encoding="utf-8").splitlines()
    return [line for line in lines if line.startswith("def test_")]


def test_the_moved_comment_tests_hold_their_tests_in_the_comments_folder() -> None:
    for name in MOVED:
        assert not (ROOT / "tests" / name).exists()
        assert _test_names(HERE / name)


def test_no_new_test_of_the_comments_module_alone_joins_the_shared_folder() -> None:
    assert _shared_files_of_comments_alone() <= NOT_YET_MOVED


def test_the_folder_guide_gives_the_command_that_runs_only_these_tests() -> None:
    guide = (HERE.parent / "AGENTS.md").read_text(encoding="utf-8")

    assert "- `tests/`:" in guide
    assert "`uv run pytest src/dev_org/core/merge/gate/comments/tests`" in guide
