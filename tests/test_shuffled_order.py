"""A daily side job runs the suite in shuffled order and names what fails (issue #5416)."""

from __future__ import annotations

import importlib.util
import re
import tomllib
from pathlib import Path

from dev_org.entries.commands import check

ROOT = Path(__file__).parent.parent
WORKFLOW = ROOT / ".github" / "workflows" / "shuffled-order.yml"
SCRIPT = ROOT / "scripts" / "shuffled_order_summary.py"

_spec = importlib.util.spec_from_file_location("shuffled_order_summary", SCRIPT)
assert _spec is not None
assert _spec.loader is not None
shuffled = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(shuffled)

_FAILED_RUN = """<?xml version="1.0" encoding="utf-8"?>
<testsuites><testsuite name="pytest">
<testcase classname="tests.test_a" name="test_alone"/>
<testcase classname="tests.test_b" name="test_after_another">
<failure message="assert 1 == 2">assert 1 == 2
more detail</failure></testcase>
</testsuite></testsuites>
"""


def _triggers() -> str:
    """The workflow's ``on:`` block, without its comments."""
    match = re.search(r"^on:\n(.*?)(?=^\S)", WORKFLOW.read_text(), re.MULTILINE | re.DOTALL)
    assert match, "shuffled-order.yml has no `on:` block"
    return re.sub(r"\s*#.*", "", match.group(1))


def test_the_whole_suite_runs_shuffled_every_day_and_prints_its_seed() -> None:
    """A daily time is set, pytest runs with pytest-randomly and a seed, and the seed is printed."""
    assert re.search(r'^    - cron: "\d+ \d+ \* \* \*"$', _triggers(), re.MULTILINE)
    text = WORKFLOW.read_text()
    run = re.search(r"^\s+uv run pytest (.*)$", text, re.MULTILINE)
    assert run, "the workflow runs no pytest"
    assert "-p randomly" in run.group(1)
    assert '--randomly-seed="$SHUFFLE_SEED"' in run.group(1)
    assert " tests" not in run.group(1), "the run names no path, so it takes the whole suite"
    assert "--splits" not in run.group(1)
    assert 'echo "replay: uv run pytest -p randomly --randomly-seed=$SHUFFLE_SEED"' in text


def test_the_job_summary_names_each_failing_test_with_its_seed(tmp_path: Path) -> None:
    """The summary step runs even after a red suite, and lists each failure with the seed."""
    text = WORKFLOW.read_text()
    assert re.search(r"if: always\(\)\n\s+run: uv run python scripts/shuffled_order_summary\.py", text)
    assert '--summary "$GITHUB_STEP_SUMMARY"' in text
    junit = tmp_path / "shuffled.xml"
    junit.write_text(_FAILED_RUN, encoding="utf-8")
    summary = tmp_path / "summary.md"
    assert shuffled.main(["--junit", str(junit), "--seed", "4711", "--summary", str(summary)]) == 0
    written = summary.read_text(encoding="utf-8")
    assert "- `tests/test_b.py::test_after_another` (seed 4711): `assert 1 == 2`" in written
    assert "test_alone" not in written
    assert "uv run pytest -p randomly --randomly-seed=4711" in written


_THREE_FAILED = """<?xml version="1.0" encoding="utf-8"?>
<testsuites><testsuite name="pytest">
<testcase classname="tests.test_a" name="test_plain"><failure message="boom">boom</failure></testcase>
<testcase classname="tests.test_a" name="test_coupled"><failure message="left over">x</failure></testcase>
<testcase classname="tests.test_a" name="test_flaky"><failure message="timing">x</failure></testcase>
</testsuite></testsuites>
"""


class _StubReplays:
    """Stands in for pytest: the plain fault fails alone, the coupled one only in the order."""

    def __init__(self) -> None:
        self.calls: list[list[str]] = []

    def __call__(self, args: list[str]) -> set[str]:
        self.calls.append(args)
        if "-p" in args and "no:randomly" in args:
            return {"tests/test_a.py::test_plain"} & set(args)
        return {"tests/test_a.py::test_plain", "tests/test_a.py::test_coupled"}


def test_each_failure_is_replayed_alone_and_in_order_and_gets_its_verdict(tmp_path: Path) -> None:
    """A plain fault, a coupling and a flake each get their own verdict, with seed and replay."""
    junit = tmp_path / "shuffled.xml"
    junit.write_text(_THREE_FAILED, encoding="utf-8")
    summary = tmp_path / "summary.md"
    stub = _StubReplays()
    argv = ["--junit", str(junit), "--seed", "4711", "--replay", "--summary", str(summary)]
    assert shuffled.main(argv, runner=stub) == 0
    written = summary.read_text(encoding="utf-8")
    replay = "uv run pytest -p randomly --randomly-seed=4711"
    assert "- `tests/test_a.py::test_plain` fails alone (seed 4711): `boom`\n  replay: `" in written
    assert "- `tests/test_a.py::test_coupled` fails only in this order (seed 4711)" in written
    assert "- `tests/test_a.py::test_flaky` passed when replayed (seed 4711)" in written
    assert f"replay: `{replay} tests/test_a.py::test_flaky`" in written
    assert stub.calls.count(["-n", "auto", "-p", "randomly", "--randomly-seed=4711"]) == 1
    assert ["-p", "no:randomly", "tests/test_a.py::test_coupled"] in stub.calls
    assert len(stub.calls) == 4


def test_the_daily_run_asks_for_the_replays() -> None:
    """The workflow's summary step passes ``--replay``, so each failure gets its verdict."""
    assert re.search(r"scripts/shuffled_order_summary\.py .*--replay", WORKFLOW.read_text())


def test_a_summary_tells_a_clean_run_from_one_that_wrote_no_report() -> None:
    """No failure and no report at all read differently, so a crash is not taken for green."""
    assert "No test failed" in shuffled.summary([], "1")
    assert "No test report was written" in shuffled.summary(None, "1")


def test_the_shuffled_run_never_starts_for_a_pull_request() -> None:
    """It starts by the clock or by hand, so it can never be a check a merge waits for.

    The checks that main requires are ``commits`` and ``checks (3.14)``.
    """
    started_by = re.findall(r"^  ([a-z_]+):", _triggers(), re.MULTILINE)
    assert sorted(started_by) == ["schedule", "workflow_dispatch"]
    jobs = WORKFLOW.read_text().partition("\njobs:\n")[2]
    assert re.findall(r"^  ([a-z-]+):$", jobs, re.MULTILINE) == ["shuffled-order"]
    assert not re.search(r"^    name:", jobs, re.MULTILINE)


def test_the_shuffle_plugin_is_a_dev_dependency_off_in_the_normal_local_suite() -> None:
    """pytest-randomly comes with the dev extra, and the local check runs the suite unshuffled."""
    project = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]
    dev = project["optional-dependencies"]["dev"]
    assert any(dependency.startswith("pytest-randomly") for dependency in dev)
    assert "-p no:randomly" in check.reverse_command(2)
