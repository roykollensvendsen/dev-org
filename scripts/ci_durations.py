#!/usr/bin/env python3
"""Join the test times CI's groups measured into ``.test_durations`` (issue #3335).

CI splits the suite into groups of like length from the times in
``.test_durations``. Each group already writes the time of every test it ran to
``.devorg/junit.xml``, so after a green run on main this script reads those
files, joins them with the times already recorded, and writes the file in the
format ``pytest --store-durations`` writes. It also says how many test files had
no time before and after, so the workflow opens a refresh only when needed.

Usage: ``python scripts/ci_durations.py JUNIT_DIR`` from the repository root.
The workflow reads ``before``, ``after`` and ``needed`` from ``GITHUB_OUTPUT``.
"""

from __future__ import annotations

import json
import os
import sys
import tomllib
from pathlib import Path
from xml.etree.ElementTree import Element, XMLPullParser

#: A refresh is opened only when more than this share of test files has no time.
REFRESH_SHARE = 0.10
DURATIONS = ".test_durations"
VIEW_MODULE = "src/dev_org/tui/module.toml"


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
    found = {path for folder in folders for path in (root / folder).rglob("test_*.py")}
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
    so the refresh leaves their entries as they are (issue #3342).
    """
    module = root / VIEW_MODULE
    if not module.is_file():
        return ()
    declared = tomllib.loads(module.read_text(encoding="utf-8"))
    return tuple(declared.get("module", {}).get("tests", []))


def refresh(root: Path, junit_files: list[Path]) -> tuple[float, float]:
    """Write the joined times to ``root``'s durations file; the share before and after."""
    path = root / DURATIONS
    old = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    held = view_test_prefixes(root)
    joined = joined_durations(junit_files, root)
    new = {**old, **{name: time for name, time in joined.items() if not name.startswith(held)}}
    with path.open("w", encoding="utf-8") as out:
        json.dump(new, out, sort_keys=True, indent=4)
    return unmeasured_share(root, old), unmeasured_share(root, new)


def main(argv: list[str]) -> int:
    """Refresh the durations from the junit files under ``argv[1]`` and report the shares."""
    junit_files = sorted(Path(argv[1]).rglob("*.xml"))
    before, after = refresh(Path.cwd(), junit_files)
    needed = before > REFRESH_SHARE and after < before
    line = (
        f"{len(junit_files)} junit files; test files without a time: "
        f"{before:.1%} before, {after:.1%} after; refresh needed: {needed}"
    )
    sys.stdout.write(line + "\n")
    for key, value in {"before": f"{before:.3f}", "after": f"{after:.3f}"}.items():
        _append("GITHUB_OUTPUT", f"{key}={value}")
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
