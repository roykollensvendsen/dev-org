"""Every lesson file keeps the fixed shape (issue #1797)."""

from __future__ import annotations

from pathlib import Path

import pytest

from dev_org import cli
from dev_org.commands import lessons

ROOT = Path(__file__).resolve().parent.parent
FILES = lessons.load(ROOT / "docs" / "lessons")


def test_lessons_are_written() -> None:
    assert len(FILES) >= 5


@pytest.mark.parametrize("lesson", FILES, ids=lambda lesson: lesson.path.stem)
def test_every_lesson_has_the_front_matter_and_a_known_category(lesson: lessons.Lesson) -> None:
    assert lessons.problems(lesson) == []
    assert lesson.fields["id"] == lesson.path.stem
    assert lesson.issues


def test_the_readme_lists_every_category() -> None:
    readme = (ROOT / "docs" / "lessons" / "README.md").read_text(encoding="utf-8")
    for category in lessons.CATEGORIES:
        assert f"`{category}`" in readme


def test_a_broken_lesson_is_named(tmp_path: Path) -> None:
    path = tmp_path / "x.md"
    path.write_text("---\nid: x\ncategory: luck\n---\n\n## What happened\n", encoding="utf-8")
    found = lessons.problems(lessons.parse(path))
    assert "unknown category 'luck'" in found
    assert "no fixed_by" in found


def test_report_counts_by_category() -> None:
    lines = lessons.report(FILES)
    assert lines[0] == f"{len(FILES)} lessons"
    assert any(line.startswith("engine") and "ran-out-of-time" in line for line in lines)


def test_a_closed_lesson_issue_without_a_file_is_unwritten() -> None:
    assert lessons.unwritten([1172, 99999], FILES) == [99999]


def test_the_cli_runs_lessons(capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(ROOT)
    assert cli.main(["lessons"]) == 0
    assert "lessons" in capsys.readouterr().out


def test_doctor_names_a_closed_lesson_issue_without_a_file(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(lessons, "closed_lesson_issues", lambda: [1172, 99999])
    note = lessons.doctor_note(ROOT / "docs" / "lessons")
    assert note is not None
    assert "issue #99999" in note[2]
    assert "1172" not in note[2]
