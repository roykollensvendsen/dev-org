"""A clash only in a folder guide is resolved by writing both sides' edits (issue #4249).

Two deliveries that change files listed next to each other in a module's
``AGENTS.md`` each edit one line of the guide, and git counts those neighbouring
edits as a conflict even when they touch different base lines (``merge.conflict_returned``
on PR #4249, issue #4230). The right result is obvious and needs no judgement:
each side's edits are written together. A base line that changed on both sides
of a guide, or a clash in any other hand-written file, still aborts and sends
the PR back to its engine as before (t-GH-868).
"""

from __future__ import annotations

import subprocess
from typing import TYPE_CHECKING

import pytest

from dev_org.adapters.gateway.github import rebase_taking_main
from dev_org.model.names.branches import is_folder_guide, merge_guide_edits

if TYPE_CHECKING:
    import pathlib

GUIDE = "src/dev_org/adapters/agents/AGENTS.md"

# The base guide the two deliveries part from: the two ``quality_rust*`` lines
# sit directly above the two ``move_python*`` lines.
BASE_GUIDE = (
    "# The agents guide\n"
    "\n"
    "- quality_rust_a.py\n"
    "- quality_rust_b.py\n"
    "- move_python.py\n"
    "- move_python_typing.py\n"
    "- other.py\n"
)

# main (issue #4229) replaced the two ``quality_rust*`` lines with one ``quality_rust/`` line.
MAIN_GUIDE = "# The agents guide\n\n- quality_rust/\n- move_python.py\n- move_python_typing.py\n- other.py\n"

# PR #4249 deleted the two ``move_python*`` lines.
BRANCH_GUIDE = "# The agents guide\n\n- quality_rust_a.py\n- quality_rust_b.py\n- other.py\n"


def _git(where: pathlib.Path, *args: str) -> str:
    done = subprocess.run(["git", *args], cwd=where, capture_output=True, text=True, check=False)
    assert done.returncode == 0, done.stderr
    return done.stdout


def _write(repo: pathlib.Path, name: str, text: str) -> None:
    (repo / name).write_text(text, encoding="utf-8")


def _diverged(
    tmp_path: pathlib.Path,
    *,
    main_text: str = MAIN_GUIDE,
    branch_text: str = BRANCH_GUIDE,
    base_text: str = BASE_GUIDE,
) -> pathlib.Path:
    """A repository whose ``work`` branch and ``main`` each changed a guide's own lines."""
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.email", "t@example.org")
    _git(repo, "config", "user.name", "t")
    (repo / "src" / "dev_org" / "adapters" / "agents").mkdir(parents=True)
    _write(repo, GUIDE, base_text)
    _write(repo, "code.py", "x = 1\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "base")
    _git(repo, "checkout", "-b", "work")
    _write(repo, GUIDE, branch_text)
    _write(repo, "new.py", "y = 1\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "work")
    _git(repo, "checkout", "main")
    _write(repo, GUIDE, main_text)
    _write(repo, "code.py", "x = 3\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "main moved")
    _git(repo, "checkout", "work")
    return repo


# -- the merge rule ----------------------------------------------------------


def test_only_folder_guides_are_resolvable_by_line() -> None:
    assert is_folder_guide("AGENTS.md")
    assert is_folder_guide("src/dev_org/adapters/agents/AGENTS.md")
    assert not is_folder_guide("spec/README.md")
    assert not is_folder_guide("src/dev_org/adapters/agents/README.md")


def test_merge_writes_both_sides_of_neighbouring_guide_edits() -> None:
    merged = merge_guide_edits(MAIN_GUIDE, BRANCH_GUIDE, BASE_GUIDE)
    assert merged == MAIN_GUIDE.replace("- move_python.py\n- move_python_typing.py\n", "")


def test_merge_returns_none_when_both_sides_change_the_same_base_line() -> None:
    main = MAIN_GUIDE.replace("- quality_rust/\n", "- quality_rust_a_and_b.py\n")
    branch = BRANCH_GUIDE.replace("- quality_rust_a.py\n- quality_rust_b.py\n", "- quality_rust_c.py\n")
    # Both sides rewrote the ``quality_rust*`` base lines, so no obvious answer.
    assert merge_guide_edits(main, branch, BASE_GUIDE) is None


def test_merge_returns_none_when_one_side_inserts_inside_the_others_rewrite() -> None:
    main = BASE_GUIDE.replace("- quality_rust_a.py\n- quality_rust_b.py\n", "- quality_rust/\n")
    branch = BASE_GUIDE.replace("- quality_rust_a.py\n", "- quality_rust_a.py\n- quality_rust_c.py\n")
    # The branch added a line between two lines main replaced, so its place is unclear.
    assert merge_guide_edits(main, branch, BASE_GUIDE) is None


def test_merge_keeps_the_guide_newline() -> None:
    merged = merge_guide_edits(MAIN_GUIDE, BRANCH_GUIDE, BASE_GUIDE)
    assert merged is not None
    assert merged.endswith("\n")


# -- the rebase --------------------------------------------------------------


def test_the_rebase_writes_both_sides_of_a_guide_clash_and_continues(tmp_path: pathlib.Path) -> None:
    # PR #4249's three versions of the guide: the branch keeps its deletion and
    # main's merged ``quality_rust/`` line survives.
    repo = _diverged(tmp_path)
    rebase_taking_main(str(repo), frozenset(), base="main")
    assert (repo / GUIDE).read_text(encoding="utf-8") == (
        "# The agents guide\n\n- quality_rust/\n- other.py\n"
    )
    assert _git(repo, "merge-base", "HEAD", "main").strip() == _git(repo, "rev-parse", "main").strip()
    assert (repo / "new.py").read_text(encoding="utf-8") == "y = 1\n"


def test_a_shared_guide_line_still_aborts_the_rebase(tmp_path: pathlib.Path) -> None:
    main = BASE_GUIDE.replace("- quality_rust_a.py\n- quality_rust_b.py\n", "- quality_rust_x.py\n")
    branch = BASE_GUIDE.replace("- quality_rust_a.py\n- quality_rust_b.py\n", "- quality_rust_y.py\n")
    repo = _diverged(tmp_path, main_text=main, branch_text=branch)
    before = _git(repo, "rev-parse", "HEAD")
    with pytest.raises(RuntimeError, match=GUIDE):
        rebase_taking_main(str(repo), frozenset(), base="main")
    assert _git(repo, "rev-parse", "HEAD") == before
    assert _git(repo, "status", "--porcelain") == ""


def test_a_clash_in_a_python_file_beside_a_guide_is_still_refused(tmp_path: pathlib.Path) -> None:
    repo = _diverged(tmp_path)
    _write(repo, "code.py", "x = 2\n")  # the branch changes code too, so its rebase stops there
    _git(repo, "add", "code.py")
    _git(repo, "commit", "-m", "hand edit")
    before = _git(repo, "rev-parse", "HEAD")
    with pytest.raises(RuntimeError, match=r"code\.py"):
        rebase_taking_main(str(repo), frozenset(), base="main")
    assert _git(repo, "rev-parse", "HEAD") == before
    assert _git(repo, "status", "--porcelain") == ""


# -- both sides appended words to one line (issue #5149) ---------------------

COMMAND = "`uv run python -m pytest tests/test_a.py`"
COMMAND_GUIDE = f"# The agents guide\n\n## How to run its tests\n\n{COMMAND}\n\n- other.py\n"


def test_merge_joins_words_both_sides_appended_to_the_test_command() -> None:
    main = COMMAND_GUIDE.replace("test_a.py`", "test_a.py tests/test_restore.py`")
    branch = COMMAND_GUIDE.replace("test_a.py`", "test_a.py tests/test_differences.py`")
    merged = merge_guide_edits(main, branch, COMMAND_GUIDE)
    assert merged == COMMAND_GUIDE.replace(
        "test_a.py`", "test_a.py tests/test_restore.py tests/test_differences.py`"
    )


def test_merge_still_refuses_a_line_one_side_changed_otherwise() -> None:
    main = COMMAND_GUIDE.replace("test_a.py`", "test_a.py tests/test_restore.py`")
    branch = COMMAND_GUIDE.replace("uv run python -m pytest", "pytest")
    assert merge_guide_edits(main, branch, COMMAND_GUIDE) is None


def test_the_rebase_joins_two_new_tests_on_one_guide_command(tmp_path: pathlib.Path) -> None:
    main = BASE_GUIDE + COMMAND.replace("test_a.py", "test_a.py tests/test_restore.py") + "\n"
    branch = BASE_GUIDE + COMMAND.replace("test_a.py", "test_a.py tests/test_differences.py") + "\n"
    repo = _diverged(tmp_path, main_text=main, branch_text=branch, base_text=BASE_GUIDE + COMMAND + "\n")
    rebase_taking_main(str(repo), frozenset(), base="main")
    last = (repo / GUIDE).read_text(encoding="utf-8").splitlines()[-1]
    assert last == "`uv run python -m pytest tests/test_a.py tests/test_restore.py tests/test_differences.py`"
    assert _git(repo, "merge-base", "HEAD", "main").strip() == _git(repo, "rev-parse", "main").strip()
