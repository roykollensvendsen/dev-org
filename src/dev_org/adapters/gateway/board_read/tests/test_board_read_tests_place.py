"""The board reads' tests lie in the board-read folder, not the shared one (issue #6012)."""

from __future__ import annotations

from pathlib import Path

from dev_org.entries.commands import tests_owners

HERE = Path(__file__).parent
ROOT = HERE.parents[3]
MOVED = ("test_board_read.py", "test_board_read_kept_copy.py")


def test_the_test_owners_list_no_board_read_file_in_the_shared_folder() -> None:
    paths = {entry["path"] for entry in tests_owners.report(ROOT)["files"]}
    assert not paths & {f"tests/{name}" for name in MOVED}
    assert all((HERE / name).is_file() for name in MOVED)


def test_the_folder_guide_gives_the_command_that_runs_only_these_tests() -> None:
    guide = (HERE.parent / "AGENTS.md").read_text(encoding="utf-8")
    assert "`uv run pytest src/dev_org/adapters/gateway/board_read/tests`" in guide
