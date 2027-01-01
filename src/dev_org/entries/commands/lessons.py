"""The ``lessons`` command: the written lessons, counted by category (t-GH-1797).

Every lesson is one file under ``docs/lessons/`` with a fixed front matter
(``docs/lessons/README.md``). This module reads those files, lists them by
category, and finds a closed "Lesson:" issue no lesson file names, which
``doctor`` shows as a note.
"""

from __future__ import annotations

import json
import pathlib
import shutil
from collections import defaultdict
from collections.abc import Callable
from typing import TYPE_CHECKING

from dev_org.entries.cli import cli_shell
from dev_org.model.machines import hub_checks

if TYPE_CHECKING:
    import argparse
    import subprocess

#: The folder the lesson files live in, in this checkout.
LESSONS_DIR = pathlib.Path(__file__).resolve().parents[4] / "docs" / "lessons"

#: The fixed list of categories ``docs/lessons/README.md`` explains.
CATEGORIES: tuple[str, ...] = (
    "false-complete",
    "stall-between-rules",
    "resource",
    "merge-flow",
    "engine",
    "quality",
)

#: How many unwritten lesson issues the doctor note names before the ellipsis.
MAX_SHOWN = 5

#: Who may have found a lesson.
FINDERS = frozenset({"loop", "supervisor", "owner"})

#: The front matter every lesson file carries.
FIELDS: tuple[str, ...] = ("id", "date", "found_by", "category", "cost", "issues", "fixed_by")

#: The body sections, in order.
SECTIONS: tuple[str, ...] = (
    "## What happened",
    "## How it was found",
    "## What it cost",
    "## What changed",
    "## Did it work",
)


def front_matter(text: str) -> dict[str, str]:
    """The ``key: value`` pairs between the first two ``---`` lines."""
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}
    fields: dict[str, str] = {}
    for line in lines[1:]:
        if line.strip() == "---":
            return fields
        key, sep, value = line.partition(":")
        if sep:
            fields[key.strip()] = value.strip()
    return {}


def numbers(value: str) -> list[int]:
    """The issue or PR numbers of a ``[1, 2]`` list."""
    inner = value.strip().strip("[]")
    return [int(part) for part in inner.replace("#", "").split(",") if part.strip().isdigit()]


def problems(path: pathlib.Path) -> list[str]:
    """What is wrong with one lesson file; empty when it has the shape."""
    text = path.read_text(encoding="utf-8")
    fields = front_matter(text)
    found = [f"missing {name}" for name in FIELDS if name not in fields]
    if fields.get("category") not in CATEGORIES:
        found.append(f"unknown category {fields.get('category')!r}")
    if fields.get("found_by") not in FINDERS:
        found.append(f"unknown found_by {fields.get('found_by')!r}")
    if fields.get("id") != path.stem:
        found.append("id is not the file name")
    found.extend(f"missing section {section}" for section in SECTIONS if section not in text)
    return found


def lesson_files(folder: pathlib.Path = LESSONS_DIR) -> list[pathlib.Path]:
    """Every lesson file in the folder, the README left out."""
    if not folder.is_dir():
        return []
    return sorted(path for path in folder.glob("*.md") if path.name != "README.md")


def by_category(folder: pathlib.Path = LESSONS_DIR) -> dict[str, list[str]]:
    """The lesson ids under each category."""
    grouped: dict[str, list[str]] = defaultdict(list)
    for path in lesson_files(folder):
        fields = front_matter(path.read_text(encoding="utf-8"))
        grouped[fields.get("category", "unknown")].append(fields.get("id", path.stem))
    return dict(grouped)


def listed_issues(folder: pathlib.Path = LESSONS_DIR) -> set[int]:
    """Every issue some lesson file names."""
    named: set[int] = set()
    for path in lesson_files(folder):
        named.update(numbers(front_matter(path.read_text(encoding="utf-8")).get("issues", "")))
    return named


def unwritten(closed: dict[int, str], folder: pathlib.Path = LESSONS_DIR) -> list[int]:
    """The closed "Lesson:" issues no lesson file names."""
    named = listed_issues(folder)
    return sorted(n for n, title in closed.items() if title.startswith("Lesson:") and n not in named)


#: Runs one short probe, as doctor's own ``_run`` does; None when it could not run.
Probe = Callable[[list[str]], "subprocess.CompletedProcess[str] | None"]


def _closed_lesson_issues(repo: str, run: Probe) -> dict[int, str] | None:
    """The closed "Lesson:" issues on GitHub; None when they cannot be read."""
    gh = shutil.which("gh")
    if gh is None:
        return None
    args = [gh, "issue", "list", "-R", repo, "--state", "closed", "--search", "Lesson: in:title"]
    done = run([*args, "-L", "200", "--json", "number,title"])
    if done is None or done.returncode != 0:
        return None
    return {int(item["number"]): str(item["title"]) for item in json.loads(done.stdout or "[]")}


def doctor_note(repo: str, run: Probe) -> hub_checks.Check | None:
    """The doctor note naming closed "Lesson:" issues with no lesson file."""
    if not LESSONS_DIR.is_dir():
        return None
    closed = _closed_lesson_issues(repo, run)
    if not closed:
        return None
    missing = unwritten(closed, LESSONS_DIR)
    if not missing:
        return None
    shown = ", ".join(f"issue #{n}" for n in missing[:MAX_SHOWN]) + (
        " ..." if len(missing) > MAX_SHOWN else ""
    )
    return hub_checks.Check("lessons", "note", f"closed without a lesson file: {shown}")


def lessons(args: argparse.Namespace) -> int:
    """List the written lessons by category, with counts (t-GH-1797).

    Each lesson is one file under ``docs/lessons/`` in the fixed shape its
    README describes; a category with no lesson is shown with 0.
    """
    del args
    grouped = by_category()
    total = sum(len(ids) for ids in grouped.values())
    cli_shell.result(f"{total} lessons in docs/lessons/")
    for category in (*CATEGORIES, *sorted(set(grouped) - set(CATEGORIES))):
        ids = grouped.get(category, [])
        cli_shell.result(f"{category}: {len(ids)}")
        for lesson_id in ids:
            cli_shell.result(f"  {lesson_id}")
    return int(cli_shell.Exit.OK)
