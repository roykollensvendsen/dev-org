#!/usr/bin/env python3
"""Show which modules lost test coverage since main (issue #2722).

Every run on main keeps the coverage of each module in a small file, written
by ``ci_coverage.py`` and uploaded as an artifact. On a pull request the
workflow fetches the newest of those files, and this script compares the pull
request's own figures with it. Each module that fell by more than one
percentage point is listed on the run's summary page and named in a warning.

It only informs. How much the figures vary between two runs of the same code
is not known yet, so a fall is never refused here, and figures that are
missing or cannot be read are said on the page while the job passes.
"""

from __future__ import annotations

import json
import os
import sys
from dataclasses import dataclass
from pathlib import Path

#: The variable GitHub sets to the file that becomes the run's summary page.
_SUMMARY_ENV = "GITHUB_STEP_SUMMARY"
#: A module is listed when it fell by more than this many percentage points.
_ALLOWED_FALL = 1.0
_HEADING = "### Test coverage compared with main\n\n"
_ARGUMENTS = 3


@dataclass(frozen=True)
class Figures:
    """The coverage of each measured module at one commit."""

    commit: str
    modules: dict[str, float]


@dataclass(frozen=True)
class Fall:
    """One module that lost coverage, with its figure on main and its figure now."""

    module: str
    old: float
    new: float


class UnreadableError(Exception):
    """A file of figures is missing, or does not hold what ``ci_coverage.py`` writes."""


def read_figures(path: Path) -> Figures:
    """The figures kept in ``path``; a module that was not measured is left out."""
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
        modules = {str(name): float(cov) for name, cov in doc["modules"].items() if cov is not None}
        return Figures(commit=str(doc["commit"]), modules=modules)
    except FileNotFoundError as error:
        reason = "are missing"
        raise UnreadableError(reason) from error
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
        reason = f"cannot be read ({type(error).__name__})"
        raise UnreadableError(reason) from error


def falls(old: Figures, new: Figures) -> list[Fall]:
    """The modules measured on both sides that fell by more than allowed, largest fall first."""
    found = [Fall(name, old.modules[name], new.modules[name]) for name in old.modules.keys() & new.modules]
    # The figures have one decimal; rounding keeps a fall of exactly one point from counting as more.
    lost = [fall for fall in found if round(fall.old - fall.new, 1) > _ALLOWED_FALL]
    return sorted(lost, key=lambda fall: (fall.new - fall.old, fall.module))


def report(old: Figures, lost: list[Fall]) -> str:
    """The summary page's section: a table of the falls, or a line that says there are none."""
    since = f"since main's newest kept figures, at commit `{old.commit[:12]}`"
    if not lost:
        return f"{_HEADING}No module fell by more than {_ALLOWED_FALL:g} percentage point {since}.\n"
    rows = [f"| `{fall.module}` | {fall.old:.1f}% | {fall.new:.1f}% |" for fall in lost]
    intro = f"These modules fell by more than {_ALLOWED_FALL:g} percentage point {since}."
    return _HEADING + "\n".join([intro, "", "| Module | Main | Now |", "| --- | ---: | ---: |", *rows]) + "\n"


def write_page(text: str) -> None:
    """Add the text to the run's summary page, or print it when there is no such page."""
    summary = os.environ.get(_SUMMARY_ENV, "").strip()
    if not summary:
        sys.stdout.write(text)
        return
    with Path(summary).open("a", encoding="utf-8") as page:
        page.write(f"\n{text}")


def compare(main_file: Path, own_file: Path) -> None:
    """Compare the two files, show the result, and warn when a module fell."""
    whose = "Main's figures"
    try:
        old = read_figures(main_file)
        whose = "This run's figures"
        new = read_figures(own_file)
    except UnreadableError as error:
        write_page(f"{_HEADING}{whose} {error}, so nothing was compared.\n")
        return
    lost = falls(old, new)
    write_page(report(old, lost))
    if lost:
        names = ", ".join(fall.module for fall in lost)
        sys.stdout.write(f"::warning title=Test coverage fell::these modules lost test coverage: {names}\n")


def main(argv: list[str]) -> int:
    """Take main's file and this run's file; the answer is information, so it always passes."""
    if len(argv) != _ARGUMENTS:
        sys.stderr.write("usage: coverage_change.py <main's figures> <this run's figures>\n")
        return 2
    compare(Path(argv[1]), Path(argv[2]))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
