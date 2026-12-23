"""The words of the comment that shows a pull request's pictures (issue #3109).

Plain text work: nothing here takes a picture, runs git or asks GitHub.
``pr_shots`` does that, and posts the text this module writes.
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
    """The screens to show, because they differ or their code changed, and those only named."""

    changed: tuple[str, ...]
    unchanged: tuple[str, ...]
    #: Shown for their changed code, though both pictures are the same.
    alike: frozenset[str] = frozenset()
    #: Shown screens that main, or the pull request, does not have.
    no_before: frozenset[str] = frozenset()
    no_after: frozenset[str] = frozenset()
    #: Shown screens with a picture from the approved demo.
    demos: frozenset[str] = frozenset()
    #: Why the approved demo could not be drawn, in one line; empty when it could.
    demo_missing: str = ""


def raw_url(repo: str, path: str) -> str:
    """The raw address of a picture; ``sanitize`` makes GitHub serve an SVG as an image."""
    return f"https://raw.githubusercontent.com/{repo}/{BRANCH}/{path}?sanitize=true"


def _row(repo: str, folder: str, comparison: Comparison, name: str) -> str:
    """One screen's line of the table: its name, then a picture or a word per column."""

    def picture(side: str, missing: str, *, there: bool) -> str:
        return f"![{name} {side}]({raw_url(repo, f'{folder}/{side}/{name}.svg')})" if there else missing

    cells = [
        f"{name} (code changed, looks the same)" if name in comparison.alike else name,
        picture("before", "not there before", there=name not in comparison.no_before),
        picture("after", "removed", there=name not in comparison.no_after),
    ]
    if comparison.demos:
        cells.append(picture("demo", "not in the demo", there=name in comparison.demos))
    return "| " + " | ".join(cells) + " |"


def comment_body(repo: str, folder: str, head: str, comparison: Comparison) -> str:
    """The comment: changed screens side by side, unchanged ones only named.

    A changed sub-view the approved demo also has gets the demo's picture in a last column.
    When no screen changed, the comment is one line with no pictures (issue #1422).
    """
    if not comparison.changed:
        names = ", ".join(comparison.unchanged)
        return f"No screen of the view changed at {head[:12]}: {names} look the same before and after.\n"
    lines = [f"### Pictures of the view at {head[:12]}", ""]
    columns = ["Screen", "Before", "After"] + (["Approved demo"] if comparison.demos else [])
    lines += ["| " + " | ".join(columns) + " |", "| " + " | ".join(["---"] * len(columns)) + " |"]
    lines += [_row(repo, folder, comparison, name) for name in comparison.changed]
    if comparison.demo_missing:
        lines += ["", f"The approved demo could not be drawn: {comparison.demo_missing}"]
    if comparison.unchanged:
        lines += ["", "Unchanged: " + ", ".join(comparison.unchanged) + "."]
    return "\n".join(lines) + "\n"


def missing_body(head: str, reason: str) -> str:
    """The comment that says the pictures are missing, and why.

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
