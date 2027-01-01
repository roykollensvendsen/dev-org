"""The rule that names an issue whose last three attempts failed one test (issue #4030)."""

from __future__ import annotations

import ast
from pathlib import Path

from dev_org.core.observe.flow.flow import same_test_hold
from dev_org.core.observe.flow.flow.same_test_hold import OLD_RULE, RULE, relieved_record, same_test_runs
from dev_org.model.results.junit_results import UNKNOWN_TESTS

#: The test PR #3457 failed seven times in a row (issue #3526).
TEST = "tests/test_architecture.py::test_the_list_of_commands_importing_an_adapter_only_shrinks"
OTHER = "tests/test_cli.py::test_help"

Record = dict[str, object]


def _end(n: int, tests: list[str], issue: str = "GH-3377") -> Record:
    """One ``delivery.ended`` record as the loop writes it for a draft."""
    return {
        "event_type": "delivery.ended",
        "occurred_at": f"2026-12-20T10:{n:02d}:00+00:00",
        "attempt_id": f"a-t-{issue}-{n}",
        "payload": {"issue": issue, "pr": "3457", "draft": True, "pr_opened": True, "failing_tests": tests},
    }


def _relieved(item: str = "3377", rule: str = RULE) -> Record:
    return {"event_type": "flow.relieved", "payload": {"rule": rule, "item": item}}


def test_the_trace_of_issue_3526_holds_its_issue_naming_the_test_and_three_attempts() -> None:
    # The excerpt of issue #3526: seven attempts in a row, each failing the architecture test.
    records = [_end(n, [TEST]) for n in range(7)]
    (run,) = same_test_runs(records)
    assert run.external_id == "3377"
    assert run.test == TEST
    assert [a.attempt for a in run.attempts] == ["a-t-GH-3377-4", "a-t-GH-3377-5", "a-t-GH-3377-6"]


def test_attempts_failing_different_tests_give_no_hold() -> None:
    records = [_end(0, [TEST]), _end(1, [OTHER]), _end(2, [TEST])]
    assert same_test_runs(records) == []


def test_fewer_than_three_failures_in_a_row_give_no_hold() -> None:
    assert same_test_runs([_end(0, [TEST]), _end(1, [TEST])]) == []
    broken = [_end(0, [TEST]), _end(1, [TEST]), _end(2, []), _end(3, [TEST]), _end(4, [TEST])]
    assert same_test_runs(broken) == []


def test_attempts_whose_checks_named_no_test_give_no_hold() -> None:
    # Issue #5568: two attempts ran out of check time and the third ran no checks, so no test failed.
    unnamed = [UNKNOWN_TESTS]
    assert same_test_runs([_end(n, unnamed) for n in range(3)]) == []
    broken = [_end(0, [TEST]), _end(1, [TEST]), _end(2, unnamed), _end(3, [TEST])]
    assert same_test_runs(broken) == []


def test_a_relief_after_the_attempts_gives_no_hold_until_three_new_failures() -> None:
    three = [_end(n, [TEST]) for n in range(3)]
    assert same_test_runs([*three, _relieved()]) == []
    assert same_test_runs([*three, _relieved(rule=OLD_RULE)]) == []
    assert same_test_runs([*three, _relieved(rule="split-keeps-failing")]) != []
    again = [*three, _relieved(), *(_end(n, [TEST]) for n in range(10, 13))]
    assert [run.external_id for run in same_test_runs(again)] == ["3377"]


def test_the_relief_payload_names_the_issue_the_test_the_attempts_and_the_rule() -> None:
    (run,) = same_test_runs([_end(n, [TEST, OTHER]) for n in range(3)])
    payload = relieved_record(run)
    assert payload["rule"] == "same-test-keeps-failing"
    assert payload["item"] == "3377"
    evidence = payload["evidence"]
    assert isinstance(evidence, dict)
    assert evidence["test"] == TEST  # the first of the shared tests, by name
    assert [a["attempt"] for a in evidence["attempts"]] == [f"a-t-GH-3377-{n}" for n in range(3)]


def test_the_rule_imports_nothing_outside_the_core_and_the_state() -> None:
    """The core here is the core and its model, the two folders the old ``dev_org.core`` became."""
    tree = ast.parse(Path(same_test_hold.__file__).read_text(encoding="utf-8"))
    own = {node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom) and node.module}
    own |= {alias.name for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names}
    project = {name for name in own if name.startswith("dev_org")}
    assert project
    assert all(
        name.startswith(("dev_org.core", "dev_org.model", "dev_org.foundation.state")) for name in project
    )
