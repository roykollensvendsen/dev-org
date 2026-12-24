"""Keep open a pull request red only from tests it never touched (issue #3829).

On 24 December dev-org closed PR #3771 (issue #3748) after it failed twice on
``tests/test_refill_sources.py::test_no_agents_module_holds_the_hotspot_cleanups``,
a test in a file the PR never changed. The failure was a race with another
test, fixed later by PR #3814, and the closed branch was lost.

Before the red-PR sweep holds a red pull request for its hand-back, it asks
:class:`UnrelatedReds` here. A failure is unrelated when every failing test's
file, and every module that file imports, is outside the files the PR changed.
Such a PR is rerun once and left open; when the same test fails again, one
issue names it as unstable with both run links. A source callable, wired by
the caller over its gateway (ADR-DEV-012), reads the failures.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping

#: The events written for an unrelated failure's rerun and for the unstable-test issue.
UNRELATED_RERUN_EVENT = "ci.unrelated_rerun"
UNRELATED_KEPT_EVENT = "ci.unrelated_kept_open"
UNSTABLE_FILED_EVENT = "ci.unstable_test_filed"

#: The start of the title of the issue filed for an unstable test.
UNSTABLE_TITLE = "Unstable test: "

#: How many runs a test must fail in before an issue names it unstable.
UNSTABLE_AFTER = 2

#: Changed files that can break any test, so no failure next to them is unrelated.
_EVERYWHERE = ("pyproject.toml", "uv.lock", ".github/", "conftest.py")

#: ``from a.b import c, d`` on one line, or ``from a.b import (`` with its names inside the brackets.
_FROM_IMPORT = re.compile(
    r"^[ \t]*from[ \t]+([\w.]+)[ \t]+import[ \t]+(?:\(([^)]*)\)|([\w \t,]+))", re.MULTILINE
)
_IMPORT = re.compile(r"^[ \t]*import[ \t]+([\w.]+)", re.MULTILINE)


@dataclass(frozen=True)
class RedFailures:
    """What a red pull request failed on its head, and what it changed."""

    #: Each failed test id, as ``tests/test_x.py::test_y``.
    tests: tuple[str, ...]
    #: The paths the pull request changes.
    changed: tuple[str, ...]
    #: Each failing test file's text, by path.
    texts: Mapping[str, str]
    #: The red run's link, and whether it was a rerun already (its attempt is past the first).
    link: str
    rerun: bool = False
    #: Whether a failed job named no test (a lint or setup step), which is never unrelated.
    unnamed: bool = False


def file_of(test: str) -> str:
    """The file a test id lives in: ``tests/test_x.py`` for ``tests/test_x.py::test_y``."""
    return test.split("::", 1)[0]


def imported_modules(text: str) -> frozenset[str]:
    """The dotted modules a Python file imports, with each name taken from a module as a module too."""
    found: set[str] = {match.group(1) for match in _IMPORT.finditer(text)}
    for match in _FROM_IMPORT.finditer(text):
        found.add(match.group(1))
        listed = match.group(2) or match.group(3)
        names = (name.strip().split(" as ")[0] for name in listed.split(","))
        found.update(f"{match.group(1)}.{name}" for name in names if name)
    return frozenset(found)


def dotted(path: str) -> str:
    """The module a Python path is, as ``dev_org.core.x`` for ``src/dev_org/core/x.py``."""
    stem = path.removeprefix("src/").removesuffix(".py").removesuffix("/__init__")
    return stem.replace("/", ".")


def touches(test: str, text: str, changed: Iterable[str]) -> bool:
    """Whether a pull request changing ``changed`` touches a test's own file or what it imports."""
    imports = imported_modules(text)
    for path in changed:
        if path == file_of(test) or path.endswith(_EVERYWHERE) or path.startswith(".github/"):
            return True
        if path.endswith(".py") and dotted(path) in imports:
            return True
    return False


def unrelated_tests(failures: RedFailures) -> tuple[str, ...]:
    """The failing tests when the PR touches none of them; empty when any one is the PR's own."""
    if failures.unnamed or not failures.tests:
        return ()
    for test in failures.tests:
        text = failures.texts.get(file_of(test))
        if text is None or touches(test, text, failures.changed):
            return ()
    return failures.tests


def unstable_body(test: str, links: Iterable[str], pr: str) -> str:
    """The issue's text: which test failed, where, and why the PR was kept open."""
    runs = "\n".join(f"- {link}" for link in links)
    return (
        "## Why\n\n"
        f"The test `{test}` failed twice on PR #{pr}, which changes neither its file "
        "nor anything it imports. The sweep kept the PR open and reran it once (issue #3829).\n\n"
        f"## Runs\n\n{runs}\n\n"
        "## Acceptance criteria\n\n"
        "- [ ] 1. The test passes on its own and next to every other test, every time.\n"
    )


@dataclass
class UnrelatedReds:
    """The sweep's answer for a red pull request failing only in tests it never touched."""

    #: Reads a red PR's failures, given its number; None when there is nothing to read.
    failures: Callable[[str], RedFailures | None]
    #: Reruns the PR's failed jobs once, given ``(issue, pr)``.
    rerun: Callable[[str, str], object]
    #: Files one issue, given ``(title, body)``; answers its number.
    file: Callable[[str, str], str]
    emit: Callable[[str, dict[str, object]], None]
    #: The run links each unrelated test failed in, and the tests an issue was filed for.
    _links: dict[str, list[str]] = field(default_factory=dict, init=False)
    _filed: set[str] = field(default_factory=set, init=False)
    _rerun: set[str] = field(default_factory=set, init=False)

    def keeps_open(self, issue: str, pr: str) -> bool:
        """Whether the PR's red is unrelated, so it is rerun or reported and left open."""
        failures = self.failures(pr)
        tests = unrelated_tests(failures) if failures is not None else ()
        if failures is None or not tests:
            return False
        for test in tests:
            links = self._links.setdefault(test, [])
            if failures.link not in links:
                links.append(failures.link)
        if not failures.rerun and failures.link not in self._rerun:
            self._rerun.add(failures.link)
            self.rerun(issue, pr)
            self.emit(UNRELATED_RERUN_EVENT, {"issue": issue, "pr": pr, "tests": list(tests)})
            return True
        self.emit(UNRELATED_KEPT_EVENT, {"issue": issue, "pr": pr, "tests": list(tests)})
        self._report(pr, tests)
        return True

    def _report(self, pr: str, tests: tuple[str, ...]) -> None:
        """File one issue for each test that failed in two runs, once per test."""
        for test in tests:
            links = self._links[test]
            if len(links) < UNSTABLE_AFTER or test in self._filed:
                continue
            number = self.file(f"{UNSTABLE_TITLE}{test}", unstable_body(test, links, pr))
            self._filed.add(test)
            self.emit(UNSTABLE_FILED_EVENT, {"pr": pr, "test": test, "issue": number, "runs": list(links)})


__all__ = [
    "UNRELATED_KEPT_EVENT",
    "UNRELATED_RERUN_EVENT",
    "UNSTABLE_FILED_EVENT",
    "UNSTABLE_TITLE",
    "RedFailures",
    "UnrelatedReds",
    "imported_modules",
    "touches",
    "unrelated_tests",
    "unstable_body",
]
