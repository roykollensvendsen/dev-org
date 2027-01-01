"""The loop wiring folder has a short guide that stays complete (issue #2812)."""

from __future__ import annotations

import argparse
import re
from typing import TYPE_CHECKING

from dev_org.core.plan.modules import folder_files, maintainers
from dev_org.entries.commands import who
from dev_org.model.board.board_files import EXPERT_LIMIT

if TYPE_CHECKING:
    from pathlib import Path

    import pytest

ROOT = maintainers.default_root()
FOLDER = ROOT / "src" / "dev_org" / "service" / "loop" / "loop_wiring"
SECTIONS = (
    "What it is for",
    "Its files",
    "The order they are used in one pass",
    "What it may use",
    "Skills it loads",
)


def _sections(guide: str) -> dict[str, str]:
    """The guide's text under each second-level heading."""
    parts = (part.partition("\n") for part in guide.split("\n## ")[1:])
    return {heading.strip(): body.strip() for heading, _, body in parts}


def test_the_guide_is_short_and_answers_each_question() -> None:
    guide = (FOLDER / "AGENTS.md").read_text(encoding="utf-8")
    sections = _sections(guide)
    skills = re.findall(r"\]\((\S+/SKILL\.md)\)", sections["Skills it loads"])

    assert len(guide.splitlines()) <= EXPERT_LIMIT
    assert [name for name in SECTIONS if not sections.get(name)] == []
    assert skills
    assert [link for link in skills if not (FOLDER / link).is_file()] == []


def test_who_names_the_guide_as_the_module_expert(capsys: pytest.CaptureFixture[str]) -> None:
    target = "src/dev_org/service/loop/loop_wiring/merge_pass.py"
    args = argparse.Namespace(target=target, repo="owner/repo", json=False)

    assert who.who(args, read_body=lambda _repo, _number: "", root=ROOT) == 0

    assert "module expert: src/dev_org/service/loop/loop_wiring/AGENTS.md" in capsys.readouterr().out


def test_the_guide_keeps_no_list_of_files_by_hand() -> None:
    assert not folder_files.keeps_own_list(FOLDER / "AGENTS.md")


def test_every_python_file_in_the_folder_opens_with_a_sentence() -> None:
    assert folder_files.undescribed(FOLDER) == [], "open each file with a docstring sentence"


def test_a_file_without_a_first_sentence_is_named(tmp_path: Path) -> None:
    (tmp_path / "said.py").write_text('"""Say what it does (issue #1).\n\nMore."""\n')
    (tmp_path / "silent.py").write_text("VALUE = 1\n")

    assert folder_files.undescribed(tmp_path) == ["silent.py"]
    assert folder_files.file_lines(tmp_path)[0] == "- `said.py`: Say what it does."


def test_the_brief_lists_the_folder_files_from_their_first_sentences() -> None:
    picked = maintainers.pick(["src/dev_org/service/loop/loop_wiring/merge_pass.py"], ROOT)
    text = maintainers.brief(picked)

    assert "The files in `src/dev_org/service/loop/loop_wiring/`" in text
    assert "- `tmux.py`: The loop's tmux tick." in text
