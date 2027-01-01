"""A Rust delivery's evidence read from what ``cargo test`` prints (issue #3171).

``cargo test`` writes no JUnit file, so the checks keep its printed text and
the evidence step reads the results from there. The fixture is the output of
a small crate with a passing, a failing and two ignored tests.
"""

from __future__ import annotations

import pathlib

from dev_org.core.delivery.steps.delivery.evidence import read_junit_results
from dev_org.model.board.lifecycle import criterion_evidence
from dev_org.model.results.cargo_results import CARGO_OUTPUT, keep_cargo_output, results_from_output
from dev_org.model.results.junit_results import junit_result_for

_FIXTURE = (pathlib.Path(__file__).resolve().parents[7] / "tests") / "fixtures" / "cargo_test_output.txt"

#: The JUnit file pytest would write for the same five tests, for comparison.
_SAME_AS_JUNIT = (
    '<testsuite><testcase classname="tests.test_x" name="adds_two" />'
    '<testcase classname="tests.test_x" name="subtracts"><failure message="boom" /></testcase>'
    '<testcase classname="tests.test_x" name="slow_one"><skipped message="ignored" /></testcase>'
    '<testcase classname="tests.test_x" name="needs_network">'
    '<skipped message="needs the network" /></testcase>'
    '<testcase classname="tests.test_x" name="prints_help" /></testsuite>'
)


def _junit_results(folder: pathlib.Path) -> dict[str, str] | None:
    """The results the JUnit reader gives for the same tests, read the way the delivery reads them."""
    (folder / ".devorg").mkdir(parents=True, exist_ok=True)
    (folder / ".devorg" / "junit.xml").write_text(_SAME_AS_JUNIT, encoding="utf-8")
    return read_junit_results(folder)


def test_cargo_output_gives_the_same_results_as_junit(tmp_path: pathlib.Path) -> None:
    """Each cargo result reads as the JUnit reader would read it; an ignored test is skipped."""
    cargo = results_from_output(_FIXTURE.read_text(encoding="utf-8"))
    junit = _junit_results(tmp_path) or {}

    for bare in ("adds_two", "subtracts", "slow_one", "needs_network", "prints_help"):
        assert cargo[bare] == junit[bare], bare
    assert cargo["tests::adds_two"] == "passed"
    assert cargo["tests::needs_network"] == "skipped: needs the network"
    assert junit_result_for("tests::slow_one", cargo) == "skipped: ignored"


def _cargo_line(folder: pathlib.Path, named: str) -> str:
    """The evidence line for ``named`` when the checks ran cargo and left no JUnit file."""
    keep_cargo_output(folder, "cargo test --offline", _FIXTURE.read_text(encoding="utf-8"))
    results = read_junit_results(folder)
    return criterion_evidence(
        1,
        "adds",
        report_present=True,
        named_test=named,
        junit_present=results is not None,
        test_result=junit_result_for(named, results) or junit_result_for(named.rsplit("::", 1)[-1], results),
        test_changed=True,
        local_checks_passed=True,
    ).evidence


def test_a_rust_criterion_is_ticked_by_its_passed_cargo_test(tmp_path: pathlib.Path) -> None:
    """A criterion naming a passed Rust test is met, and one naming an ignored test is not missing."""
    keep_cargo_output(tmp_path, "uv run pytest", "test tests::adds_two ... FAILED\n")
    assert not (tmp_path / CARGO_OUTPUT).exists()

    passed = _cargo_line(tmp_path, "tests::adds_two")
    ignored = _cargo_line(tmp_path / "other", "tests::slow_one")

    assert passed == "Checked: `adds_two` passed."
    assert "not found" not in passed + ignored
    assert "skipped" in ignored
