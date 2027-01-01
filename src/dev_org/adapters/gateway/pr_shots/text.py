"""The words that show a pull request's pictures in its description (issues #3109, #5727).

The pictures stand in a "Before and after" section of the pull request's own
description, between two hidden marks, so each new head rewrites that
section and leaves the rest of the description as it was.

Plain text work: nothing here takes a picture, runs git or asks GitHub.
The folder's ``__init__`` does that, and writes the text this module makes.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

#: The branch every pull request's pictures are pushed to, and linked from.
BRANCH = "pr-shots"

#: A line that names a Python error, such as ``ModuleNotFoundError: ...``.
ERROR_LINE = re.compile(r"^[A-Za-z_][\w.]*(Error|Exception)\b")


@dataclass(frozen=True)
class Comparison:
    """The screens whose text differs, and those that look the same."""

    changed: tuple[str, ...]
    unchanged: tuple[str, ...]
    #: The changed screens the approved demo also draws, shown beside its picture (issue #3395).
    demos: tuple[str, ...] = ()


def raw_url(repo: str, path: str) -> str:
    """The raw address of a picture; ``sanitize`` makes GitHub serve an SVG as an image."""
    return f"https://raw.githubusercontent.com/{repo}/{BRANCH}/{path}?sanitize=true"


#: The folder on the pictures branch that holds each changed screen's composed picture (issue #5713).
COMPOSED = "compare"

#: How to read a composed picture, said once above them.
LEGEND = (
    "Each changed screen is one picture: the whole window before on the left under a red BEFORE (main),"
    " and after on the right under a green AFTER (this pull request). A red box marks each change."
)

#: The marks round the section, so a new head replaces it and the rest stays.
START, END = "<!-- before-and-after:start -->", "<!-- before-and-after:end -->"
HEADING = "## Before and after"
_SECTION = re.compile(re.escape(START) + ".*?" + re.escape(END) + r"\n?", re.DOTALL)


def framed(text: str) -> str:
    """``text`` under the "Before and after" heading, between the marks a new head rewrites."""
    return "\n".join([START, HEADING, "", text.rstrip("\n"), END]) + "\n"


def with_section(body: str, text: str) -> str:
    """``body`` with its "Before and after" section replaced by ``text``; empty ``text`` removes it."""
    rest = _SECTION.sub("", body).rstrip("\n")
    return f"{rest}\n\n{text}" if text else rest + "\n"


def pictures_body(repo: str, folder: str, head: str, comparison: Comparison) -> str:
    """The section's text: one composed picture per changed screen, unchanged ones only named.

    When no screen changed, the text is one line with no pictures (issue #1422).
    """
    if not comparison.changed:
        names = ", ".join(comparison.unchanged)
        return f"No screen of the view changed at {head[:12]}: {names} look the same before and after.\n"
    lines = [f"### Pictures of the view at {head[:12]}", "", LEGEND]
    for name in comparison.changed:
        lines += ["", f"#### {name}", "", _picture(repo, folder, name, COMPOSED)]
        if name in comparison.demos:
            lines += ["", "The approved demo's picture of the same view, from `docs/design/tui-demo/`:", ""]
            lines.append(_picture(repo, folder, name, "demo"))
    if comparison.unchanged:
        lines += ["", "Unchanged: " + ", ".join(comparison.unchanged) + "."]
    return "\n".join(lines) + "\n"


def _picture(repo: str, folder: str, name: str, side: str) -> str:
    """One picture of the section, linked from the pictures branch."""
    return f"![{name} {side}]({raw_url(repo, f'{folder}/{side}/{name}.svg')})"


def missing_body(head: str, reason: str) -> str:
    """The section's text that says the pictures are missing, and why.

    The missing piece is named in one line first, before the full reason
    with its traceback (issue #1844).
    """
    return (
        f"### Pictures of the view at {head[:12]} are missing\n\n"
        f"**Missing:** {missing_piece(reason)}\n\n"
        f"This pull request changes the view, but its pictures could not be taken:\n\n"
        f"```\n{reason}\n```\n"
    )


def missing_piece(reason: str) -> str:
    """The one line of a failure that names what is missing: its last error line."""
    lines = [line.strip() for line in reason.splitlines() if line.strip()]
    errors = [line for line in lines if ERROR_LINE.match(line)]
    if errors:
        return errors[-1]
    return lines[-1] if lines else "an unknown failure"
