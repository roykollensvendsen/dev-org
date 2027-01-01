"""The list of a folder's files, each with the first sentence of its docstring (issue #4317).

A folder guide (``AGENTS.md``) used to keep this list by hand, so every new
file edited the guide too. Each Python file already opens with a sentence that
says what it does; this module reads those sentences, so the list is made when
it is needed and a fact about one file is written in that file only.
"""

from __future__ import annotations

import ast
import re
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path

#: The heading of a guide that still keeps its own list of files.
LIST_HEADING = "## What is here"

#: A reference in brackets at the end of a sentence, such as ``(issue #12)``.
_TRAILING_REFERENCE = re.compile(r"\s*\([^()]*\)\s*$")

#: The end of the first sentence: a full stop followed by a space.
_SENTENCE_END = re.compile(r"(?<=\.)\s")


def first_sentence(path: Path) -> str | None:
    """The first sentence of a Python file's docstring, without its closing reference.

    None when the file has no docstring or cannot be read as Python.
    """
    try:
        docstring = ast.get_docstring(ast.parse(path.read_text(encoding="utf-8")))
    except OSError, SyntaxError, ValueError:
        return None
    paragraph = " ".join((docstring or "").split("\n\n", 1)[0].split())
    sentence = _SENTENCE_END.split(paragraph, maxsplit=1)[0].removesuffix(".")
    sentence = _TRAILING_REFERENCE.sub("", sentence).strip()
    return f"{sentence}." if sentence else None


def python_files(folder: Path) -> list[Path]:
    """The Python files directly in ``folder``, by name."""
    return sorted(folder.glob("*.py"))


def file_lines(folder: Path) -> list[str]:
    """One line per Python file in ``folder``: its name and its first sentence."""
    return [
        f"- `{path.name}`: {first_sentence(path) or '(no first sentence)'}" for path in python_files(folder)
    ]


def undescribed(folder: Path) -> list[str]:
    """The name of each Python file in ``folder`` whose docstring gives no first sentence."""
    return [path.name for path in python_files(folder) if first_sentence(path) is None]


def keeps_own_list(guide: Path) -> bool:
    """Whether a folder guide still keeps its own list of files under ``## What is here``."""
    try:
        text = guide.read_text(encoding="utf-8")
    except OSError:
        return False
    return any(line.strip() == LIST_HEADING for line in text.splitlines())


__all__ = ["LIST_HEADING", "file_lines", "first_sentence", "keeps_own_list", "python_files", "undescribed"]
