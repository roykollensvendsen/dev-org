"""Paths a pull request's text names that its change never touched (GIT-R34).

The engine writes ``## What changed`` from memory, and it can claim a file it
never edited. dev-org knows which files the branch changed, so for each path
the text names that is in the repository but not among those files, the
details get one fixed line. A path the branch changed, a folder holding a
changed file, and a word that is no path add nothing.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable

#: A word that may be a path: letters, digits and ``_.-`` joined by slashes.
_PATH_WORD = re.compile(r"[\w.-]+(?:/[\w.-]+)*/?")

#: A file ending, which makes a word without a slash read as a path.
_ENDING = re.compile(r"\.[A-Za-z]\w*$")


def untouched_line(path: str) -> str:
    """The one details line for a named path the change does not touch."""
    return f"- The text names {path}, which this change does not touch."


def named_paths(sentences: Iterable[str]) -> list[str]:
    """The words in ``sentences`` that read as a path, in order, each once."""
    found: list[str] = []
    for sentence in sentences:
        for word in _PATH_WORD.findall(sentence.replace("`", " ")):
            path = _bare(word)
            if _reads_as_path(path) and path not in found:
                found.append(path)
    return found


def _bare(word: str) -> str:
    """The word without a leading ``./`` and the sentence's closing dots."""
    return word.removeprefix("./").rstrip(".")


def _reads_as_path(word: str) -> bool:
    """Whether the word has a folder or a file ending, as a path does."""
    if "/" in word.rstrip("/"):
        return True
    return bool(_ENDING.search(word))


def _touched(path: str, changed: list[str]) -> bool:
    """Whether the change touched the path, a file under it, or a folder holding it."""
    folder = path.rstrip("/")
    return any(_within(folder, name) or _within(name, folder) for name in changed)


def _within(inner: str, outer: str) -> bool:
    """Whether ``inner`` is ``outer`` itself or a path under it."""
    return inner == outer or inner.startswith(f"{outer}/")


def untouched_paths(
    sentences: Iterable[str], touched: Iterable[str], exists: Callable[[str], bool]
) -> list[str]:
    """The repository paths the sentences name that the change did not touch.

    ``exists`` says whether a path is in the repository, so a function name
    or a made-up word is never flagged.
    """
    changed = [name.strip().rstrip("/") for name in touched if name.strip()]
    named = [path for path in named_paths(sentences) if not _touched(path, changed)]
    return [path for path in named if exists(path.rstrip("/"))]


def untouched_lines(
    sentences: Iterable[str], touched: Iterable[str], exists: Callable[[str], bool]
) -> list[str]:
    """The details lines for every named path the change does not touch, once each."""
    return [untouched_line(path) for path in untouched_paths(sentences, touched, exists)]


__all__ = ["named_paths", "untouched_line", "untouched_lines", "untouched_paths"]
