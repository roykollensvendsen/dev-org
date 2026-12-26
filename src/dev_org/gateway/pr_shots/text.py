"""The words of the comment that shows a pull request's pictures (issue #3109).

Plain text work: nothing here takes a picture, runs git or asks GitHub.
The folder's ``__init__`` does that, and posts the text this module writes.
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
    """The screens whose pictures differ, and those that are the same."""

    changed: tuple[str, ...]
    unchanged: tuple[str, ...]
    #: The changed screens the approved demo also draws, shown beside its picture (issue #3395).
    demos: tuple[str, ...] = ()


def raw_url(repo: str, path: str) -> str:
    """The raw address of a picture; ``sanitize`` makes GitHub serve an SVG as an image."""
    return f"https://raw.githubusercontent.com/{repo}/{BRANCH}/{path}?sanitize=true"


def comment_body(repo: str, folder: str, head: str, comparison: Comparison) -> str:
    """The comment: changed screens side by side, unchanged ones only named.

    When no screen changed, the comment is one line with no pictures (issue #1422).
    """
    if not comparison.changed:
        names = ", ".join(comparison.unchanged)
        return f"No screen of the view changed at {head[:12]}: {names} look the same before and after.\n"
    sides = ("before", "after", "demo") if comparison.demos else ("before", "after")
    titles = " | ".join(side.capitalize() for side in sides)
    lines = [f"### Pictures of the view at {head[:12]}", ""]
    lines += [f"| Screen | {titles} |", "| --- " * (len(sides) + 1) + "|"]
    for name in comparison.changed:
        cells = [_cell(repo, folder, name, side, comparison) for side in sides]
        lines.append(f"| {name} | {' | '.join(cells)} |")
    if comparison.demos:
        lines += ["", "Demo: the approved demo's picture of the same view, from `docs/design/tui-demo/`."]
    if comparison.unchanged:
        lines += ["", "Unchanged: " + ", ".join(comparison.unchanged) + "."]
    return "\n".join(lines) + "\n"


def _cell(repo: str, folder: str, name: str, side: str, comparison: Comparison) -> str:
    """One picture of the comment's table; empty in the demo column for a screen the demo lacks."""
    if side == "demo" and name not in comparison.demos:
        return ""
    return f"![{name} {side}]({raw_url(repo, f'{folder}/{side}/{name}.svg')})"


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
