"""List the written lessons by category (issue #1797).

Each lesson is one file in ``docs/lessons/`` with a small front matter.
``dev-org lessons`` counts them by category; :func:`unwritten` names a
closed "Lesson:" issue that no lesson file covers, for ``dev-org doctor``.
"""

from __future__ import annotations

import json
import subprocess
import sys
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import argparse
    from collections.abc import Iterable

CATEGORIES = (
    "false-complete",
    "stall-between-rules",
    "resource",
    "merge-flow",
    "engine",
    "quality",
)
FOUND_BY = ("loop", "supervisor", "owner")
FIELDS = ("id", "date", "found_by", "category", "cost", "issues", "fixed_by")
SECTIONS = ("What happened", "How it was found", "What it cost", "What changed", "Did it work")
FOLDER = Path("docs/lessons")


@dataclass(frozen=True)
class Lesson:
    """One lesson file's front matter, and the section headings of its body."""

    path: Path
    fields: dict[str, str]
    sections: tuple[str, ...]

    @property
    def issues(self) -> tuple[int, ...]:
        """The issue numbers the lesson covers."""
        return _numbers(self.fields.get("issues", ""))


def _numbers(text: str) -> tuple[int, ...]:
    return tuple(int(part) for part in text.strip("[] ").split(",") if part.strip().isdigit())


def parse(path: Path) -> Lesson:
    """Read one lesson file: ``key: value`` lines between ``---`` marks."""
    text = path.read_text(encoding="utf-8")
    head, _, body = text.removeprefix("---\n").partition("\n---\n")
    fields = {}
    for line in head.splitlines():
        key, sep, value = line.partition(":")
        if sep:
            fields[key.strip()] = value.split("#", 1)[0].strip()
    sections = tuple(line[3:].strip() for line in body.splitlines() if line.startswith("## "))
    return Lesson(path, fields, sections)


def load(folder: Path = FOLDER) -> list[Lesson]:
    """Every lesson file in the folder, its README left out."""
    return [parse(path) for path in sorted(folder.glob("*.md")) if path.name != "README.md"]


def problems(lesson: Lesson) -> list[str]:
    """What breaks the fixed shape of one lesson; empty when it holds."""
    found = [f"no {key}" for key in FIELDS if key not in lesson.fields]
    if lesson.fields.get("category") not in CATEGORIES:
        found.append(f"unknown category {lesson.fields.get('category')!r}")
    if lesson.fields.get("found_by") not in FOUND_BY:
        found.append(f"unknown found_by {lesson.fields.get('found_by')!r}")
    if lesson.sections != SECTIONS:
        found.append("sections are not " + ", ".join(SECTIONS))
    return found


def unwritten(closed_lesson_issues: Iterable[int], lessons: Iterable[Lesson]) -> list[int]:
    """The closed "Lesson:" issues no lesson file names."""
    covered = {number for lesson in lessons for number in lesson.issues}
    return sorted(set(closed_lesson_issues) - covered)


def closed_lesson_issues() -> list[int] | None:
    """The closed issues titled "Lesson: ...", or None when GitHub is out of reach."""
    try:
        done = subprocess.run(
            [
                "/usr/bin/env",
                "gh",
                "issue",
                "list",
                "--state",
                "closed",
                "--search",
                "Lesson: in:title",
                "--limit",
                "200",
                "--json",
                "number,title",
            ],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
    except OSError, subprocess.TimeoutExpired:
        return None
    if done.returncode != 0:
        return None
    return [item["number"] for item in json.loads(done.stdout) if item["title"].startswith("Lesson:")]


def report(lessons: list[Lesson]) -> list[str]:
    """The lines ``dev-org lessons`` prints: each category, its count, its lessons."""
    counts = Counter(lesson.fields.get("category", "") for lesson in lessons)
    lines = [f"{len(lessons)} lessons"]
    for category in CATEGORIES:
        names = [
            lesson.fields.get("id", lesson.path.stem)
            for lesson in lessons
            if lesson.fields.get("category") == category
        ]
        lines.append(f"{category:<20} {counts[category]:>3}  {', '.join(names)}".rstrip())
    return lines


def lessons(args: argparse.Namespace) -> int:
    """``dev-org lessons``: the written lessons by category with counts."""
    del args
    sys.stdout.write("\n".join(report(load())) + "\n")
    return 0


def doctor_note(folder: Path = FOLDER) -> tuple[str, str, str] | None:
    """The ``dev-org doctor`` note naming closed "Lesson:" issues with no file; None when all are."""
    closed = closed_lesson_issues()
    if closed is None or not folder.is_dir():
        return None
    missing = unwritten(closed, load(folder))
    if not missing:
        return None
    shown = ", ".join(f"issue #{number}" for number in missing)
    return ("lessons", "note", f"closed with no lesson file in {folder}: {shown}")
