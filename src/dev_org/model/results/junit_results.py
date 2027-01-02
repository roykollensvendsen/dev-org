"""A test's result in the checks' JUnit names, across a parametrized test's runs (t-GH-976).

The delivery ties each acceptance criterion to the test the engine named. A
parametrized test runs once per value and is stored as ``name[value]``, so an
exact lookup of the bare name missed every run and a passing criterion was
read as unmet.

The second half reads the failed checks and tests from a verification
record, which the retry and the draft body both need (issue #6437).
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
    (``src/dev_org/entries/tui/tests/``) is found by the name the engine reports.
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


# What a verification record says failed (issue #944), read by the retry and
# the draft body alike, so it sits here below both (issue #6437).

#: The verification key marking a run in which no general check ran, so the head was not checked locally.
HEAD_NOT_CHECKED = "head_not_checked"
#: A pytest summary line naming one failed test and its error.
_FAILED_TEST = re.compile(r"^(?:FAILED|ERROR)\s+(\S+)(?:\s+-\s+(.*))?$")
#: A line that reads like an error, the first one wins.
_ERROR_LINE = re.compile(r"error|failed|assert|traceback|exception|timed out", re.IGNORECASE)
#: The most failures a prompt names, so a broken suite does not flood it.
MOST_NAMED = 12
#: pytest's closing count when it counted a failed or errored test, as ``1 failed`` (issue #5567).
#: A linter's ``Found 1 error.`` (ruff, mypy) is no test's count (issue #6329).
_PYTEST_COUNTED = re.compile(r"(?<!Found )\b[1-9]\d* (?:failed|errors?)\b")
#: A traceback's location line, as ``tests/test_x.py:310: AssertionError``.
_LOCATION = re.compile(r"^([\w./-]+\.py):\d+: \S.*$")


def _first_error_line(tail: list[str]) -> str:
    """The first line of a check's output that reads like an error, else its first line."""
    lines = [line.strip() for line in tail if line.strip()]
    for line in lines:
        if _ERROR_LINE.search(line):
            return line
    return lines[0] if lines else "(no output)"


def _check_failures(result: object) -> list[dict[str, str]]:
    """One failed check followed by the tests its output names; nothing when it passed or is malformed."""
    if not isinstance(result, dict) or result.get("passed"):
        return []
    raw_tail = result.get("tail")
    tail = [str(line) for line in raw_tail] if isinstance(raw_tail, list) else []
    check = {"kind": "check", "name": str(result.get("command", "")), "error": _first_error_line(tail)}
    matches = [match for line in tail if (match := _FAILED_TEST.match(line.strip()))]
    return [
        check,
        *({"kind": "test", "name": m.group(1), "error": m.group(2) or "(no message)"} for m in matches),
    ]


def failures(verification: dict[str, object]) -> list[dict[str, str]]:
    """The failed checks and tests of one verification, each with its first error line."""
    raw = verification.get("results")
    results = raw if isinstance(raw, list) else []
    found = [item for result in results for item in _check_failures(result)]
    if found and not any(item["kind"] == "test" for item in found):  # a count-only summary (issue #1175)
        found += junit_failures(verification) or located_failures(results)
    return found[:MOST_NAMED]


def counted_failures(results: list[object]) -> bool:
    """Whether a failed check's output holds pytest's count of a failed or errored test."""
    return any(_PYTEST_COUNTED.search(line) for line in _failed_tails(results))


def failed_on_tests(result: object) -> bool:
    """Whether one failed check's output names a failed test or holds pytest's count of one (DEL-R63)."""
    lines = [line.strip() for line in _failed_tails([result])]
    return any(_FAILED_TEST.match(line) or _PYTEST_COUNTED.search(line) for line in lines)


def located_failures(results: list[object]) -> list[dict[str, str]]:
    """The test files a counted failure's traceback names, each with its location line (issue #5567).

    PR #1270 printed only ``1 failed`` and ``tests/test_documented_commands.py:310:
    AssertionError``; that line still tells the retry where to look.
    """
    if not counted_failures(results):
        return []
    lines = dict.fromkeys(line.strip() for line in _failed_tails(results))
    found = [(match.group(1), line) for line in lines if (match := _LOCATION.match(line))]
    return [{"kind": "test", "name": name, "error": line} for name, line in found]


def _failed_tails(results: list[object]) -> list[str]:
    """Every output line of the checks that failed, in order."""
    failed = [result for result in results if isinstance(result, dict) and not result.get("passed")]
    tails = [result.get("tail") for result in failed]
    return [str(line) for tail in tails if isinstance(tail, list) for line in tail]


def results_of(verification: dict[str, object]) -> list[object]:
    """The verification's check results; anything but a list reads as none."""
    raw = verification.get("results")
    return raw if isinstance(raw, list) else []


def junit_failures(verification: dict[str, object]) -> list[dict[str, str]]:
    """The failed tests the checks' JUnit file named, as the delivery put them in ``verification``."""
    raw = verification.get(JUNIT_FAILED)
    cases = raw if isinstance(raw, list) else []
    return [
        {k: str(v) for k, v in case.items()} for case in cases if isinstance(case, dict) and "name" in case
    ]


def test_source(verification: dict[str, object]) -> str:
    """Where a verification's failing test names come from.

    That is ``output``, ``junit``, ``traceback`` (issue #5567) or ``unknown``.
    """
    results = results_of(verification)
    if any(_FAILED_TEST.match(line.strip()) for line in _failed_tails(results)):
        return "output"
    if junit_failures(verification):
        return "junit"
    return "traceback" if located_failures(results) else "unknown"
