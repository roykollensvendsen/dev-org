"""Pin the three criteria of the folder file listing (issue #4317).

The list of a folder's files comes from each file's first sentence, not from a
hand-kept list in the folder guide. These tests pin that for the one folder
that has dropped its list, the loop wiring folder, which the delivery may
change; the other folders' guides follow later and are out of scope.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org import cli
from dev_org.core.plan.modules import folder_files, maintainers

if TYPE_CHECKING:
    import pathlib

ROOT = maintainers.default_root()
FOLDER = ROOT / "src" / "dev_org" / "service" / "loop" / "loop_wiring"


def test_the_brief_lists_each_file_from_its_first_sentence() -> None:
    """Criterion 1: an agent's brief names each file with the sentence it opens with."""
    picked = maintainers.pick(["src/dev_org/service/loop/loop_wiring/tmux.py"], ROOT)
    text = maintainers.brief(picked)

    assert "The files in `src/dev_org/service/loop/loop_wiring/`" in text
    assert "- `tmux.py`: The loop's tmux tick." in text


def test_a_file_without_a_first_sentence_is_named_in_a_check(tmp_path: pathlib.Path) -> None:
    """Criterion 1: a file that opens without a sentence is named, not skipped."""
    (tmp_path / "said.py").write_text('"""Says what it does.\n"""\n')
    (tmp_path / "silent.py").write_text("VALUE = 1\n")

    assert folder_files.undescribed(tmp_path) == ["silent.py"]


def test_the_loop_wiring_guide_keeps_no_list_by_hand() -> None:
    """Criterion 2: the folder guide has no hand-kept list and still tells its purpose, order and rules."""
    guide = (FOLDER / "AGENTS.md").read_text(encoding="utf-8")

    assert not folder_files.keeps_own_list(FOLDER / "AGENTS.md")
    for section in ("What it is for", "Its files", "The order they are used in one pass", "What it may use"):
        assert f"## {section}" in guide


def test_dev_org_modules_prints_the_same_list_as_the_brief(capsys) -> None:
    """Criterion 3: the modules command lists a folder for a person, as the brief does."""
    assert cli.main(["modules", str(FOLDER)]) == 0
    printed = capsys.readouterr().out.splitlines()

    picked = maintainers.pick(["src/dev_org/service/loop/loop_wiring/tmux.py"], ROOT)
    assert [lines for _folder, lines in picked.file_lists] == [tuple(printed[1:])]
