"""A test's result in the checks' JUnit names, across a parametrized test's runs (t-GH-976).

The delivery ties each acceptance criterion to the test the engine named. A
parametrized test runs once per value and is stored as ``name[value]``, so an
exact lookup of the bare name missed every run and a passing criterion was
read as unmet.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING
from xml.etree.ElementTree import Element, ParseError, XMLPullParser

if TYPE_CHECKING:
    import pathlib
    from collections.abc import Mapping

#: How a test the local run skipped is stored: this prefix and pytest's reason (issue #1289).
SKIPPED_PREFIX = "skipped:"
#: The verification key holding the failed cases the checks' JUnit file names (issue #1175).
JUNIT_FAILED = "junit_failed"
#: What ``failing_tests`` holds when a check failed on tests that no result names (DEL-R63).
UNKNOWN_TESTS = "failing tests unknown"
#: What the record says when the tests failed but their results could not be read (issue #5883).
UNREAD_RESULTS = "the test results could not be read"
#: Words a test step's command holds: pytest, its JUnit file, or cargo's test runner.
_TEST_RUNNERS = ("pytest", "--junitxml", "cargo test")


def runs_tests(result: object) -> bool:
    """Whether one local check's result is the test step, read from its command (issue #5883)."""
    command = str(result.get("command", "")) if isinstance(result, dict) else ""
    return any(word in command for word in _TEST_RUNNERS)


def named_tests(failing: object) -> tuple[str, ...]:
    """The tests a record's ``failing_tests`` names, without :data:`UNKNOWN_TESTS`.

    That text names no test, so two records that hold it did not fail the
    same one: the checks may have run out of time or never run (issue #5568).
    """
    names = map(str, failing) if isinstance(failing, list) else ()
    return tuple(name for name in names if name != UNKNOWN_TESTS)


def case_result(case: Element) -> str:
    """A JUnit test case that did not fail: ``passed``, or ``skipped: <reason>``.

    pytest writes a skipped test as a ``<skipped>`` element whose ``message``
    holds the skip reason, so the reason travels with the result.
    """
    skipped = case.find("skipped")
    if skipped is None:
        return "passed"
    reason = " ".join((skipped.get("message") or skipped.text or "").split())
    return f"{SKIPPED_PREFIX} {reason or 'no reason given'}"


def skip_reason(result: str | None) -> str | None:
    """The skip reason when ``result`` says the local run skipped the test, else None."""
    if result is None or not result.startswith(SKIPPED_PREFIX):
        return None
    return result.removeprefix(SKIPPED_PREFIX).strip()


def _test_id(case: Element) -> str:
    """A JUnit case as pytest names it: ``tests/test_x.py::TestY::test_z``.

    pytest's JUnit file stores the module and any class, dotted, in
    ``classname``; a part that starts in upper case is read as a class.
    """
    parts = (case.get("classname") or "").split(".")
    classes: list[str] = []
    while len(parts) > 1 and parts[-1][:1].isupper():
        classes.insert(0, parts.pop())
    module = "/".join(part for part in parts if part)
    head = f"{module}.py" if module else ""
    return "::".join(part for part in (head, *classes, case.get("name") or "") if part)


def failed_cases(path: pathlib.Path) -> list[dict[str, str]] | None:
    """Each failed or errored case in a JUnit file, with its first error line (issue #1175).

    None when there is no readable file, so a missing file is told apart
    from a run in which nothing failed.
    """
    try:
        parser: XMLPullParser[Element] = XMLPullParser(events=("start",))
        parser.feed(path.read_text(encoding="utf-8"))
        parser.close()
        root = next(event[-1] for event in parser.read_events() if isinstance(event[-1], Element))
    except OSError, ParseError, StopIteration:
        return None
    found: list[dict[str, str]] = []
    for case in root.iter("testcase"):
        fault = _fault(case)
        if fault is not None and case.get("name"):
            found.append({"kind": "test", "name": _test_id(case), "error": _first_line(fault)})
    return found


def _fault(case: Element) -> Element | None:
    """What went wrong in a case: its failure, else its error, else None."""
    failure = case.find("failure")
    return failure if failure is not None else case.find("error")


def _first_line(fault: Element) -> str:
    """The first line of a fault's message, or of its text when it has no message."""
    lines = (fault.get("message") or fault.text or "").strip().splitlines()
    return lines[0] if lines else "(no message)"


def with_failed_cases(verification: dict[str, object], folder: pathlib.Path) -> dict[str, object]:
    """``verification`` with the failed cases of ``folder``'s ``.devorg/junit.xml``, when it is there."""
    found = failed_cases(folder / ".devorg" / "junit.xml")
    return verification if found is None else verification | {JUNIT_FAILED: found}


def collection_skip(case: Element) -> tuple[str, str] | None:
    """A whole test file skipped while pytest collected it, as ``(path, skipped: <reason>)``.

    ``pytest.importorskip`` or a module-level ``pytest.skip`` skips every
    test in the file at once, and pytest then writes one case with no
    class, the dotted module as its name, and the reason only in the
    element's text, as ``('<file>', <line>, 'Skipped: <reason>')``
    (issue #2419).
    """
    skipped = case.find("skipped")
    name = case.get("name") or ""
    if skipped is None or case.get("classname") or not name:
        return None
    found = _COLLECTION_REASON.search(skipped.text or "")
    reason = " ".join((found.group(1) if found else skipped.get("message") or "").split())
    return f"{name.replace('.', '/')}.py", f"{SKIPPED_PREFIX} {reason or 'no reason given'}"


#: The reason inside the text pytest writes for a file skipped at collection.
_COLLECTION_REASON = re.compile(r"Skipped: (.*?)['\"]\)\s*$", re.DOTALL)


def module_skip_for(name: str, results: Mapping[str, str]) -> str | None:
    """The skip recorded for the file of ``path::test`` when pytest skipped it whole, else None."""
    path, sep, _ = name.partition("::")
    found = results.get(path) if sep else None
    return found if skip_reason(found) is not None else None


def results_by_name(root: Element) -> dict[str, str]:
    """Each case's result under its bare name and its full ``path::name`` (t-GH-1330).

    The full name holds the folder, so a test in a module's own folder
    (``src/dev_org/tui/tests/``) is found by the name the engine reports.
    A failure already recorded stands over a later run of the same name.
    """
    results: dict[str, str] = {}
    for case in root.iter("testcase"):
        module_skip = collection_skip(case)
        if module_skip is not None:
            results.setdefault(*module_skip)
        elif case.get("name"):
            _record_case(results, case)
    return results


def _record_case(results: dict[str, str], case: Element) -> None:
    """Record one named case under its bare and full names; a recorded failure stands."""
    failed = case.find("failure") is not None or case.find("error") is not None
    for key in (case.get("name") or "", _test_id(case)):
        if results.get(key) == "failed":
            continue
        if failed:
            results[key] = "failed"
        elif case.find("skipped") is None or key not in results:
            results[key] = case_result(case)


def junit_result_for(name: str, results: Mapping[str, str] | None) -> str | None:
    """One test's aggregate result from the checks' JUnit names, or None.

    A parametrized test runs once per value and its runs are stored under
    the bare name plus the value in brackets (``name[0]``, ``name[1]``),
    while the engine's report names only the bare test, so an exact lookup
    misses every run. When the bare name is not itself a key, the matching
    runs are read and combined: every run passing is ``passed``, any run
    failing is ``failed``, runs that were all skipped give the first skip,
    and a name matching no run is None (the checks name no run of it).
    """
    if results is None or not name:
        return None
    exact = results.get(name)
    if exact is not None:
        return exact
    runs = [result for key, result in results.items() if key.startswith(f"{name}[")]
    if not runs:
        return module_skip_for(name, results)
    if "failed" in runs:
        return "failed"
    if "passed" in runs:
        return "passed"
    return runs[0]
