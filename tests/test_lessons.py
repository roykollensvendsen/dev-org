"""Every lesson is written down in one fixed shape (t-GH-1797)."""

from __future__ import annotations

import subprocess
from typing import TYPE_CHECKING

from dev_org import cli
from dev_org.entries.commands import lessons

if TYPE_CHECKING:
    import pathlib

    import pytest

LESSON = """---
id: {id}
date: 2026-12-16
found_by: loop
category: {category}
cost: unknown
issues: [{issues}]
fixed_by: []
---

## What happened
## How it was found
## What it cost
## What changed
## Did it work
"""


def test_every_lesson_file_has_the_front_matter_and_a_known_category() -> None:
    files = lessons.lesson_files()
    assert files, "docs/lessons/ holds no lesson"
    for path in files:
        assert lessons.problems(path) == [], path.name


def test_the_readme_names_every_category() -> None:
    readme = (lessons.LESSONS_DIR / "README.md").read_text(encoding="utf-8")
    for category in lessons.CATEGORIES:
        assert f"`{category}`" in readme


def test_an_unknown_category_is_a_problem(tmp_path: pathlib.Path) -> None:
    path = tmp_path / "x.md"
    path.write_text(LESSON.format(id="x", category="weather", issues="1"), encoding="utf-8")
    assert lessons.problems(path) == ["unknown category 'weather'"]


def test_a_file_without_front_matter_is_a_problem(tmp_path: pathlib.Path) -> None:
    path = tmp_path / "y.md"
    path.write_text("# nothing\n", encoding="utf-8")
    assert "missing id" in lessons.problems(path)


def test_the_command_lists_lessons_by_category_with_counts(capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["lessons"]) == 0
    out = capsys.readouterr().out
    for category in lessons.CATEGORIES:
        assert f"{category}: " in out


def test_a_closed_lesson_issue_without_a_file_is_named_in_doctor(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "a.md").write_text(LESSON.format(id="a", category="engine", issues="5, 6"), encoding="utf-8")
    monkeypatch.setattr(lessons, "LESSONS_DIR", tmp_path)
    monkeypatch.setattr("dev_org.entries.commands.lessons.shutil.which", lambda _name: "/usr/bin/gh")
    body = (
        '[{"number": 5, "title": "Lesson: a"}, {"number": 9, "title": "Lesson: b"},'
        ' {"number": 10, "title": "Other"}]'
    )

    def run(args: list[str]) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(args, 0, stdout=body, stderr="")

    note = lessons.doctor_note("o/r", run)
    assert note is not None
    assert note.name == "lessons"
    assert note.state == "note"
    assert "issue #9" in note.found
    assert "issue #5" not in note.found


def test_doctor_has_no_lesson_note_when_github_cannot_be_read(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("dev_org.entries.commands.lessons.shutil.which", lambda _name: "/usr/bin/gh")
    assert lessons.doctor_note("o/r", lambda _args: None) is None
