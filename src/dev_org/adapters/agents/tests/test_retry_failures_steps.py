"""What a retry is told about the last try's failures, word for word (issue #2628)."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import pytest

from dev_org.adapters.agents.quality_python import PythonAdapter
from dev_org.core.delivery.attempts import retry_failures
from dev_org.model.board.lifecycle import AttemptOutcome, criterion_evidence
from dev_org.model.results import junit_results
from dev_org.model.results.junit_results import JUNIT_FAILED

_LIMIT = 10
_OPENING = (
    "\n\n## What failed last time\n\n"
    "This attempt continues earlier work whose checks failed. Fix these first, "
    "before any other work, and run them again to show they pass:\n\n"
)
_SKIP_OPENING = "\nThese criteria's tests exist; this machine skipped them, and CI decides them:\n\n"


@dataclass(frozen=True)
class _Case:
    """One verification, the failures it must give, and the text the retry must read."""

    verification: dict[str, object]
    failures: list[tuple[str, str, str]]
    text: str
    skipped_test: str | None = None


def _outcome(skipped_test: str | None) -> AttemptOutcome | None:
    """An attempt whose second criterion names a test this machine skipped."""
    if skipped_test is None:
        return None
    skipped = criterion_evidence(
        2,
        "works",
        report_present=True,
        named_test=skipped_test,
        junit_present=True,
        test_result="skipped: needs PostgreSQL",
        test_changed=False,
        local_checks_passed=True,
    )
    return AttemptOutcome(kind="draft", evidence=(skipped,))


_NAMED_TESTS = _Case(
    {
        "results": [
            {"command": "ruff check", "passed": True, "tail": ["FAILED t::ignored - it passed"]},
            {
                "command": "pytest",
                "passed": False,
                "tail": ["", "collected 3", "  E  assert 1 == 2 ", "FAILED t::a - boom", " ERROR t::b "],
            },
            {"command": "mypy src", "passed": False, "tail": ["  ", " all quiet ", "still quiet"]},
        ],
        # The output named its tests, so this second source is not asked.
        JUNIT_FAILED: [{"kind": "test", "name": "t::unused", "error": "x"}],
    },
    [
        ("check", "pytest", "E  assert 1 == 2"),
        ("test", "t::a", "boom"),
        ("test", "t::b", "(no message)"),
        ("check", "mypy src", "all quiet"),
    ],
    # The checks come first, whatever order they were found in.
    _OPENING + "- check `pytest`: E  assert 1 == 2\n"
    "- check `mypy src`: all quiet\n"
    "- test `t::a`: boom\n"
    "- test `t::b`: (no message)\n",
)
_COUNT_ONLY = _Case(
    {
        "results": [{"command": "pytest", "passed": False, "tail": ["1 failed, 9 passed"]}],
        JUNIT_FAILED: [{"kind": "test", "name": "t::a", "error": "boom"}],
    },
    [("check", "pytest", "1 failed, 9 passed"), ("test", "t::a", "boom")],
    _OPENING + "- check `pytest`: 1 failed, 9 passed\n- test `t::a`: boom\n",
)
_SKIPPED = _Case(
    {"results": [{"command": "mypy src", "passed": False, "tail": ["error: bad"]}]},
    [
        ("check", "mypy src", "error: bad"),
        ("skipped", "2", "Skipped here: `test_store` was skipped: needs PostgreSQL; CI decides."),
    ],
    _OPENING + "- check `mypy src`: error: bad\n" + _SKIP_OPENING + "- criterion 2: "
    "Skipped here: `test_store` was skipped: needs PostgreSQL; CI decides.\n",
    skipped_test="tests/test_db.py::test_store",
)
_TOO_MANY = _Case(
    {
        "results": [
            {"command": "pytest", "passed": False, "tail": [f"FAILED t::{n} - boom" for n in range(20)]},
            {"command": "mypy src", "passed": False, "tail": ["error: bad"]},
        ]
    },
    # Twelve are kept in all, and the text names three of the tests.
    [("check", "pytest", "FAILED t::0 - boom"), *(("test", f"t::{n}", "boom") for n in range(11))],
    _OPENING + "- check `pytest`: FAILED t::0 - boom\n"
    "- test `t::0`: boom\n"
    "- test `t::1`: boom\n"
    "- test `t::2`: boom\n",
)
_MALFORMED_ENTRIES = _Case(
    {
        "results": ["not a result", None, {"tail": "not a list"}, {"command": 7, "tail": [3]}],
        JUNIT_FAILED: ["not a case", {"kind": "test"}, {"kind": "test", "name": 5, "error": None}],
    },
    [("check", "", "(no output)"), ("check", "7", "3"), ("test", "5", "None")],
    _OPENING + "- check ``: (no output)\n- check `7`: 3\n- test `5`: None\n",
)
_MALFORMED_LISTS = _Case({"results": "not a list", JUNIT_FAILED: "not a list"}, [], "")
_NO_FAILURE = _Case(
    {
        "results": [{"command": "pytest", "passed": True, "tail": ["9 passed"]}],
        JUNIT_FAILED: [{"kind": "test", "name": "t::unused", "error": "x"}],
    },
    [],
    "",
)


@pytest.mark.parametrize(
    "case",
    [
        pytest.param(_NAMED_TESTS, id="a failed check with named tests"),
        pytest.param(_COUNT_ONLY, id="a summary that only counts failures"),
        pytest.param(_SKIPPED, id="skipped criteria"),
        pytest.param(_TOO_MANY, id="more failures than the limit"),
        pytest.param(_MALFORMED_ENTRIES, id="malformed entries"),
        pytest.param(_MALFORMED_LISTS, id="malformed lists"),
        pytest.param(_NO_FAILURE, id="no failure at all"),
    ],
)
def test_the_retry_gets_exactly_these_failures_and_this_text(case: _Case, tmp_path: Path) -> None:
    """AC1: the kept failures and the retry's text, through the same save and load a delivery uses."""

    def git(*_: str) -> str:
        return str(tmp_path)

    retry_failures.save(git, "devorg/1-x", case.verification, _outcome(case.skipped_test))
    kept = retry_failures.load(git, "devorg/1-x")
    assert kept == [{"kind": kind, "name": name, "error": error} for kind, name, error in case.failures]
    assert retry_failures.prompt(kept) == case.text


def test_reading_and_choosing_are_steps_of_their_own_and_none_is_over_ten() -> None:
    """AC2: the two jobs have their own function, and every function in their files stays within the limit.

    The reading moved below the draft steps (issue #6437); the choosing stays with the retry.
    """
    paths = [Path(retry_failures.__file__), Path(junit_results.__file__)]
    functions = [f for path in paths for f in PythonAdapter().read(path.parents[2], path).functions or ()]
    steps = {function.name: function.complexity or 0 for function in functions}
    assert {"_check_failures", "_shown_and_skipped", "failures", "prompt"} <= steps.keys()
    assert {name: count for name, count in steps.items() if count > _LIMIT} == {}
