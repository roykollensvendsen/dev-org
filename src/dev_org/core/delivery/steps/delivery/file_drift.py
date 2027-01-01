"""Where a pull request's words and its change disagree about files.

The engine writes a delivery's "What changed" from memory of what it meant
to do, and the issue names the files it expected to touch before the work
began. dev-org knows which files the branch really changed, so it can say
plainly where the three disagree (issue #668): a file touched outside the
expected list, an expected file left alone, and a file the engine's words
name that the change never touched. Nothing here judges the prose in any
other way, and nothing here decides whether a delivery is complete.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

from dev_org.model.board.board_files import expected_files

if TYPE_CHECKING:
    from collections.abc import Iterable

#: The fixed opening of the line that flags a named but untouched file.
UNTOUCHED_NAMED_PREFIX = "dev-org: What changed names a file this change did not touch:"

#: A word in prose that reads as a file: a name with a known file ending,
#: with or without folders in front of it.
_FILE_WORD = re.compile(
    r"(?<![\w./-])((?:[\w.-]+/)*[\w-]+(?:\.[\w-]+)*"
    r"\.(?:py|md|toml|json|ya?ml|sh|txt|lock|cfg|ini|js|ts|html|css))(?![\w/-])"
)


def issue_expected_files(issue_body: str) -> frozenset[str]:
    """The files an issue's ``## Expected files`` list names, or empty."""
    return expected_files(str(issue_body or ""))


def drift_lines(expected: Iterable[str], touched: Iterable[str]) -> list[str]:
    """The details bullets comparing the expected files with the touched ones.

    An issue that names no expected files gives no bullets: there is no
    guess to compare against. Otherwise each disagreement gets one bullet,
    and a change that matches its list exactly says so.
    """
    wanted = {name.strip() for name in expected if name.strip()}
    if not wanted:
        return []
    changed = {name.strip() for name in touched if name.strip()}
    outside = sorted(changed - wanted)
    untouched = sorted(wanted - changed)
    lines: list[str] = []
    if outside:
        lines.append(f"- Touched outside the issue's expected files: {', '.join(outside)}.")
    if untouched:
        lines.append(f"- Expected by the issue but not touched: {', '.join(untouched)}.")
    if not lines:
        lines.append("- The files touched are exactly the issue's expected files.")
    return lines


def named_but_untouched(sentences: Iterable[str], touched: Iterable[str]) -> list[str]:
    """The files the sentences name that the change did not touch, in order.

    A name matches a touched file when it is that file's path or the end of
    it after a folder, so ``delivery.py`` matches ``src/x/delivery.py``.
    """
    changed = [name.strip() for name in touched if name.strip()]
    missing: list[str] = []
    for sentence in sentences:
        for word in _FILE_WORD.findall(sentence.replace("`", " ")):
            name = word.removeprefix("./")
            if name in missing or any(path == name or path.endswith(f"/{name}") for path in changed):
                continue
            missing.append(name)
    return missing


def untouched_named_line(sentences: Iterable[str], touched: Iterable[str]) -> str | None:
    """The one fixed line flagging named but untouched files, or None."""
    missing = named_but_untouched(sentences, touched)
    if not missing:
        return None
    return f"{UNTOUCHED_NAMED_PREFIX} {', '.join(missing)}."


__all__ = [
    "UNTOUCHED_NAMED_PREFIX",
    "drift_lines",
    "issue_expected_files",
    "named_but_untouched",
    "untouched_named_line",
]
