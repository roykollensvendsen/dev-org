#!/usr/bin/env python3
"""Join the test times CI's groups measured into ``.test_durations`` (issue #3335).

CI splits the suite into groups of like length from the times in
``.test_durations``. Each group already writes the time of every test it ran to
``.devorg/junit.xml``, so after a green run on main this script reads those
files, joins them with the times already recorded, and writes the file in the
format ``pytest --store-durations`` writes. It also says how many test files had
no time before and after, so the workflow opens a refresh only when needed.

Usage: ``python scripts/ci_durations.py JUNIT_DIR TEXT_DIR`` from the
repository root. The workflow reads ``needed`` from ``GITHUB_OUTPUT``, and the
refresh's ``commit.txt`` and ``body.md`` from ``TEXT_DIR``.
"""

from __future__ import annotations

import json
import os
import sys
import tomllib
from pathlib import Path
from xml.etree.ElementTree import Element, XMLPullParser

#: A refresh is opened once this share of test files has no time, well before
#: the 25% limit of ``src/dev_org/core/delivery/tests/test_durations_cover_the_suite.py`` (issue #4425).
REFRESH_SHARE = 0.20
DURATIONS = ".test_durations"
VIEW_MODULE = "src/dev_org/entries/tui/module.toml"


def node_id(classname: str, name: str, root: Path) -> str | None:
    """The pytest node id of a JUnit test case, or None when no file matches.

    JUnit writes the module path with dots, so the longest dotted prefix that
    names a file under ``root`` is the file and the rest are classes.
    """
    parts = classname.split(".")
    for cut in range(len(parts), 0, -1):
        path = "/".join(parts[:cut]) + ".py"
        if (root / path).is_file():
            return "::".join([path, *parts[cut:], name])
    return None


def joined_durations(junit_files: list[Path], root: Path) -> dict[str, float]:
    """The time of every test case in ``junit_files``, keyed by node id."""
    durations: dict[str, float] = {}
    for junit in junit_files:
        for case in _cases(junit):
            found = node_id(case.get("classname", ""), case.get("name", ""), root)
            if found is not None:
                durations[found] = float(case.get("time", "0"))
    return durations


def _cases(junit: Path) -> list[Element]:
    """The test case elements of one JUnit file."""
    parser: XMLPullParser[Element] = XMLPullParser(events=("end",))
    parser.feed(junit.read_text(encoding="utf-8"))
    parser.close()
    return [
        event[-1]
        for event in parser.read_events()
        if isinstance(event[-1], Element) and event[-1].tag == "testcase"
    ]


def suite_files(root: Path) -> list[str]:
    """The test files pytest collects by default, as paths from ``root``."""
    settings = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
    folders = settings["tool"]["pytest"]["ini_options"]["testpaths"]
    # A folder may be a pattern, as pytest reads it: one tests folder per module.
    found = {path for folder in folders for home in root.glob(folder) for path in home.rglob("test_*.py")}
    return sorted(path.relative_to(root).as_posix() for path in found)


def unmeasured_share(root: Path, durations: dict[str, float]) -> float:
    """The share of the suite's test files with no time in ``durations``."""
    files = suite_files(root)
    measured = {name.split("::", 1)[0] for name in durations}
    missing = [name for name in files if name not in measured]
    return len(missing) / len(files) if files else 0.0


def view_test_prefixes(root: Path) -> tuple[str, ...]:
    """The test paths the terminal view's time ceiling sums, from its module file.

    ``tests/test_tui_suite_time.py`` fails when the recorded times of these
    tests rise, and CI's times can be slower than the ones recorded by hand,
    so the refresh leaves their entries as they are (issue #3342). A view test
    with no entry yet still gets CI's time, or it would never get one (issue #3634).
    """
    module = root / VIEW_MODULE
    if not module.is_file():
        return ()
    declared = tomllib.loads(module.read_text(encoding="utf-8"))
    return tuple(declared.get("module", {}).get("tests", []))


def refresh_needed(before: float, after: float) -> bool:
    """Whether the joined times should be committed: the share reached the line and fell."""
    return before >= REFRESH_SHARE and after < before


def refresh(root: Path, junit_files: list[Path]) -> tuple[float, float]:
    """Write the joined times to ``root``'s durations file; the share before and after."""
    path = root / DURATIONS
    old = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    held = view_test_prefixes(root)
    joined = joined_durations(junit_files, root)
    taken = {name: time for name, time in joined.items() if name not in old or not name.startswith(held)}
    new = {**old, **taken}
    with path.open("w", encoding="utf-8") as out:
        json.dump(new, out, sort_keys=True, indent=4)
    return unmeasured_share(root, old), unmeasured_share(root, new)


def commit_message(before: float, after: float, run: str) -> str:
    """The refresh's commit message, for CI run number ``run``.

    It merges on its own, so a fault in it would leave the refresh waiting for ever.
    """
    return f"""test: Keep CI's test groups even with the times main just measured

CI splits the suite into groups of like length by each test's measured time.
New tests had no time yet, so the groups came out uneven. This records the
times main's own run measured. Test files without a time went from {before:.1%}
to {after:.1%}.

Issue: #3335
Attempt: ci-run-{run}
Engine: github-actions
Model: none
Session: ci-run-{run}
"""


def pull_request_body(before: float, after: float, run: str) -> str:
    """The refresh's pull request body, in the layout every pull request follows."""
    return f"""## Intent

CI splits the test suite into groups of like length, using the time each test last took. \
New tests had no measured time, so the groups came out uneven, and main turns red once too many are missing. \
This records the times main's own run just measured.

## What changed

The share of test files without a measured time goes from {before:.1%} to {after:.1%}. \
The terminal view's own tests keep the times already recorded, because a ceiling on their sum could turn red.
A view test with no time yet gets the one just measured.

## How it was checked

The times come from a green run on main; nothing was measured again for this change.

## The details, for whoever maintains this

`scripts/ci_durations.py` wrote `.test_durations` (issue #3335). \
Either the `durations` job of `.github/workflows/checks.yml` or the night watch's \
`scripts/durations_upkeep.py` (issue #4425) ran it. \
Both rebuild this branch from the newest main each time, so do not add commits to it.

- Made by: github-actions, no model, session ci-run-{run}

No issue: the test times are refreshed by routine upkeep after a green run on main.
"""


def write_texts(texts: Path, before: float, after: float, run: str) -> None:
    """Write the refresh's ``commit.txt`` and ``body.md`` into the folder ``texts``."""
    (texts / "commit.txt").write_text(commit_message(before, after, run), encoding="utf-8")
    (texts / "body.md").write_text(pull_request_body(before, after, run), encoding="utf-8")


def main(argv: list[str]) -> int:
    """Refresh the durations from the junit files under ``argv[1]``; write the texts to ``argv[2]``."""
    junit_files = sorted(Path(argv[1]).rglob("*.xml"))
    before, after = refresh(Path.cwd(), junit_files)
    needed = refresh_needed(before, after)
    line = (
        f"{len(junit_files)} junit files; test files without a time: "
        f"{before:.1%} before, {after:.1%} after; refresh needed: {needed}"
    )
    sys.stdout.write(line + "\n")
    write_texts(Path(argv[2]), before, after, os.environ.get("GITHUB_RUN_ID", "local"))
    _append("GITHUB_OUTPUT", f"needed={'true' if needed else 'false'}")
    _append("GITHUB_STEP_SUMMARY", line)
    return 0


def _append(variable: str, line: str) -> None:
    """Add ``line`` to the file a GitHub variable names, when it is set."""
    target = os.environ.get(variable)
    if target:
        with Path(target).open("a", encoding="utf-8") as out:
            out.write(line + "\n")


if __name__ == "__main__":
    sys.exit(main(sys.argv))
