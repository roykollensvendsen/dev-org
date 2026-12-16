"""A draft's text never closes its issue on merge (DEL-R6, GIT-R16).

GitHub closes an issue when a merged pull request's text has a closing word
(close, fix, resolve and their forms) right before the issue's number, and it
does not read a "not" in front of it: "it does not close #7" still closes
issue #7. A complete delivery ends on its ``Closes`` line; any other delivery
is a draft, whose text must hold no closing word before the issue's number in
any sentence, including the engine's own words quoted in it.
"""

from __future__ import annotations

import re

#: GitHub's closing words, which link a following issue number for closing.
_CLOSING = re.compile(
    r"\b(close[sd]?|fix(?:e[sd])?|resolve[sd]?)(\s*:?\s+)((?:[\w.-]+/[\w.-]+)?#(\d+))\b",
    re.IGNORECASE,
)


def closes(text: str, number: str) -> bool:
    """Whether ``text`` holds a closing word right before issue ``number``."""
    return any(match.group(4) == number for match in _CLOSING.finditer(text))


def defuse(text: str, number: str) -> str:
    """``text`` with every closing word before ``number`` cut off from it.

    "it does not close #7" reads "it does not close issue #7", which GitHub
    does not link for closing; the sentence keeps its meaning.
    """

    def _cut(match: re.Match[str]) -> str:
        if match.group(4) != number:
            return match.group(0)
        return f"{match.group(1)} issue {match.group(3)}"

    return _CLOSING.sub(_cut, text)


def part_of_line(external_id: str) -> str:
    """The last line of a body that does not close its issue (GIT-R16).

    The ``Part of`` form carries no closing word at all; the pull request
    rules accept it only as it stands, with nothing after the number.
    """
    number = external_id.removeprefix("GH-").removeprefix("#")
    return f"This change does not finish the issue, which stays open.\n\nPart of #{number}"


def finish_body(parts: list[str], number: str, *, complete: bool) -> str:
    """The body from ``parts`` with its last line, by whether it is complete.

    A complete body ends ``Closes #<issue>`` (issue #244); a draft ends on
    the ``Part of`` line, and every closing word before its number anywhere
    else in it is defused, so merging the draft never closes the issue.
    """
    if complete:  # the caller has added its ``Closes`` line last
        return "\n".join(parts).rstrip()
    body = defuse("\n".join(parts), number)
    return "\n".join([body, part_of_line(number)]).rstrip()
