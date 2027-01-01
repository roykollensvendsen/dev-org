"""Let a terminal-view PR whose screens draw the same pass the likeness gate (issue #1789).

On 19.12 PR #1762 waited four hours for ``likeness:ok`` although it drew
nothing new. Before holding a PR, the merge pass asks the gateway for the
text of each screen rendered on main and on the PR head. Identical screens
earn the label from dev-org with a comment saying so; differing screens keep
the hold, and the comment shows both pictures. The core only compares text:
how the screens are rendered is the caller's job.

On 23.12 PR #3290 waited two hours, unasked, although it changed only the
code that takes the pictures (issue #3329). Such a PR is now compared like
any other, and every hold gets a comment naming the screens to look at.

On 25.12 PR #3974, a pure move of a Quality view, waited two and a half
hours (issue #4022). Each Quality view is now rendered on the approved
draft's numbers and compared, so its files no longer hold a PR unasked.

On 28.12 PR #4232, which changed only a test, was held because main had
changed two screens since its head was cut (issue #5714). "Main" is now
drawn where the head leaves main, the comment names that commit, and it
shows each changed screen's composed picture rather than its text.

On 31.12 PR #6465 waited for a person although it changed one import line of
the Stats tab (issue #6474). The Stats and Upkeep tabs, and each Stats chart,
are now rendered on fixed recorded numbers and compared like any other screen.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping, Sequence

_LOG = logging.getLogger(__name__)

SAME_TEXT = "dev-org rendered every screen on main and on this PR's head, and they are identical"
DIFFER_TEXT = "These screens differ from main's, so this PR waits for a person's likeness check"

#: The hidden first line that marks a comment as dev-org's own, so a later
#: ``likeness:no`` never sends it back as the person's words.
OWN_MARK = "<!-- dev-org:likeness-wait -->"
_ANSWER_TEXT = (
    "Compare them with the demo, then set the label `likeness:ok`, or `likeness:no` with a comment "
    "saying what to change."
)
#: GitHub refuses a comment over 65,536 characters; a longer one names the screens without their text.
_COMMENT_LIMIT = 60_000

#: The screens a person can be asked to compare, named as the PR's pictures are.
VIEW_SCREENS = ("org", "places", "needs", "follow", "moves", "versions")
PROJECT_TABS = ("tab-quality", "tab-stats", "tab-upkeep")
#: The first part of a Quality view's screen name, ``quality-<view>@<width>`` (issue #4022).
QUALITY_PREFIX = "quality-"
#: The first parts of the project tabs' and Stats charts' names, drawn on recorded numbers (issue #6474).
RECORDED_PREFIXES = ("tab-", "stats-")

#: Files that draw one known part of the view; any other file may draw every screen.
_DRAWN_BY = (
    ("src/dev_org/entries/tui/quality", ("tab-quality",)),
    ("src/dev_org/entries/tui/stats", ("tab-stats",)),
    ("src/dev_org/entries/tui/upkeep.py", ("tab-upkeep",)),
    ("src/dev_org/entries/tui/project_parts.py", PROJECT_TABS),
    ("src/dev_org/entries/tui/shots_", PROJECT_TABS),
    ("docs/design/tui-demo/shots/real/project-", PROJECT_TABS),
    ("docs/design/tui-demo/shots/real/stats-", ("tab-stats",)),
)

#: The code that takes the pictures, ``tui/shots*.py``; no user ever sees what it draws.
_PICTURE_CODE = "src/dev_org/entries/tui/shots"

#: Recorded pictures of a project tab, which the comparison never renders.
#: A change to one of these could look "identical" while its tab changed (issue
#: #3145, PR #3141). The Quality views are rendered on the approved draft's
#: numbers (issue #4022), and the project tabs and Stats charts on recorded
#: documents (issue #6474), so the files that draw them are compared like any other.
_UNRENDERED = (
    "docs/design/tui-demo/shots/stats/",
    "docs/design/tui-demo/shots/real/project-",
    "docs/design/tui-demo/shots/real/stats-",
)

UNRENDERED_TEXT = (
    "This PR changes a recorded picture the screen comparison never draws, so a person checks it"
)
NOT_COMPARED_TEXT = "dev-org could not draw this PR's screens beside main's, so a person checks them"


def is_picture_code(path: str) -> bool:
    """Whether a file only takes the pictures of the view (issue #3329)."""
    return path.startswith(_PICTURE_CODE) and path.endswith(".py")


def unrendered(paths: Sequence[str], drawing: Sequence[str]) -> str | None:
    """The first changed file that draws a screen the comparison never renders, or None.

    ``drawing`` is the part of ``paths`` that draws a screen. When all of it is
    picture code, no tab the user sees can have changed, so that code does not count.
    """
    if all(is_picture_code(path) for path in drawing):
        paths = [path for path in paths if not is_picture_code(path)]
    return next((path for path in paths if path.startswith(_UNRENDERED)), None)


def screens_of(drawing: Sequence[str]) -> list[str]:
    """The screens the changed drawing files may alter, in the order the view shows them."""
    named = {screen for path in drawing for screen in _screens_drawn_by(path)}
    return [screen for screen in (*VIEW_SCREENS, *PROJECT_TABS) if screen in named]


def _screens_drawn_by(path: str) -> tuple[str, ...]:
    every = (*VIEW_SCREENS, *PROJECT_TABS)
    return next((screens for prefix, screens in _DRAWN_BY if path.startswith(prefix)), every)


def wait_comment(reason: str, file: str, drawing: Sequence[str]) -> str:
    """The comment on a PR held without a comparison: why, and which screens to compare."""
    screens = ", ".join(screens_of(drawing))
    return f"{OWN_MARK}\n{reason} ({file}).\n\nScreens to compare: {screens}. {_ANSWER_TEXT}"


def compare(gateway: object, number: str) -> tuple[bool, str] | None:
    """Whether the PR's screens equal main's, and the comment to post; None when not rendered."""
    reader = getattr(gateway, "screen_texts", None)
    if not callable(reader):
        return None
    try:
        shots = reader(pr=number)
    except (RuntimeError, OSError, ValueError) as error:  # fail closed: the PR stays held
        _LOG.warning("screens of PR #%s not rendered: %s", number, error)
        return None
    main, head = _side(shots, "main"), _side(shots, "head")
    if main is None or head is None or not main:
        return None
    before = _before_line((_side(shots, "base") or {}).get("commit", ""))
    if main == head:
        return True, _same_comment(main, before)
    return False, _differ_comment(main, head, before, _side(shots, "pictures") or {})


def _before_line(commit: str) -> str:
    """Which commit "main" was drawn at: where the PR's head leaves main (issue #5714)."""
    if not commit:
        return ""
    return f"\n\nBefore is main at `{commit[:12]}`, where this PR's head leaves main."


def _same_comment(main: Mapping[str, str], before: str = "") -> str:
    """The comment on a PR that draws the same: every screen, and the Quality views by name (issue #4022)."""
    opening = f"{OWN_MARK}\n{SAME_TEXT} ({', '.join(sorted(main))}); no likeness wait is needed.{before}"
    views = sorted(name for name in main if name.startswith(QUALITY_PREFIX))
    tabs = sorted(name for name in main if name.startswith(RECORDED_PREFIXES))
    lines = [opening]
    if views:
        lines.append(f"Quality views compared on the approved draft's numbers: {', '.join(views)}.")
    if tabs:
        lines.append(f"Project tabs compared on recorded numbers: {', '.join(tabs)}.")
    return "\n\n".join(lines)


def _side(shots: object, name: str) -> dict[str, str] | None:
    if not isinstance(shots, Mapping):
        return None
    side = shots.get(name)
    if not isinstance(side, Mapping):
        return None
    return {str(key): str(value) for key, value in side.items()}


def _differ_comment(
    main: Mapping[str, str], head: Mapping[str, str], before: str, shown: Mapping[str, str]
) -> str:
    """The comment on a held PR: each changed screen's composed picture, else its text (issue #5714)."""
    changed = [name for name in sorted(set(main) | set(head)) if main.get(name, "") != head.get(name, "")]
    opening = f"{OWN_MARK}\n{DIFFER_TEXT}: {', '.join(changed)}. {_ANSWER_TEXT}{before}"
    pictured = list(dict.fromkeys(_picture_name(name) for name in changed if _picture_name(name) in shown))
    texts = [name for name in changed if _picture_name(name) not in shown]
    parts = [f"\n### {name}\n\n![{name}]({shown[name]})" for name in pictured]
    parts += [_both_sides(name, main.get(name, ""), head.get(name, "")) for name in texts]
    whole = "\n".join([opening, *parts])
    if len(whole) > _COMMENT_LIMIT:
        return f"{opening}\n\nTheir text is too long to show here."
    return whole


def _picture_name(screen: str) -> str:
    """A screen's picture name: the text's ``needs@80`` is the picture ``needs``."""
    return screen.split("@", 1)[0]


def _both_sides(screen: str, before: str, after: str) -> str:
    return f"\n### {screen}\n\nmain:\n\n```\n{before}\n```\n\nthis PR:\n\n```\n{after}\n```"
