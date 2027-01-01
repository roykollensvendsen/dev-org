"""The measured test times cover most of the suite's files (issue #2633).

CI splits the suite into groups of like length from the times recorded in
``.test_durations``. A test without a recorded time is assumed to take the
average, so a file left behind by the suite gives uneven groups, and every
pull request waits for the slowest one. On 21 December 394 of 606 test files
had no recorded time, and nothing had said so.

The limit is generous on purpose: a delivery that adds a few test files must
never fail here, only a file that has fallen far behind.
"""

from __future__ import annotations

import importlib.util
import json
import tomllib
from pathlib import Path
from typing import TYPE_CHECKING

from _view_test_ids import view_test_ids

from dev_org.core.delivery.steps.delivery.messages import message_faults

if TYPE_CHECKING:
    from types import ModuleType

    import pytest

ROOT = Path(__file__).resolve().parents[7]
LIMIT_SHARE = 0.25
REFRESH_COMMAND = "uv run pytest --store-durations --durations-path .test_durations"


def suite_files(root: Path) -> list[str]:
    """The test files pytest collects by default, as paths from ``root``."""
    settings = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
    folders = settings["tool"]["pytest"]["ini_options"]["testpaths"]
    # A folder may be a pattern, as pytest reads it: one tests folder per module.
    found = {path for folder in folders for home in root.glob(folder) for path in home.rglob("test_*.py")}
    return sorted(path.relative_to(root).as_posix() for path in found)


def unmeasured_files(root: Path) -> list[str]:
    """The suite's test files with no recorded time for any of their tests."""
    durations = json.loads((root / ".test_durations").read_text(encoding="utf-8"))
    measured = {name.split("::", 1)[0] for name in durations}
    return [name for name in suite_files(root) if name not in measured]


def stale_message(root: Path) -> str | None:
    """Say how far the recorded times have fallen behind, or None within the limit."""
    total = len(suite_files(root))
    missing = len(unmeasured_files(root))
    if missing <= LIMIT_SHARE * total:
        return None
    return (
        f"{missing} of {total} test files ({missing / total:.1%}) have no measured time in "
        f".test_durations, over the limit of {LIMIT_SHARE:.0%}, so CI's test groups come out "
        f"uneven; measure the suite again and commit the file: {REFRESH_COMMAND}"
    )


def _made_up_suite(root: Path, measured: int) -> Path:
    """A suite of 20 test files in two folders, ``measured`` of them with a time."""
    (root / "pyproject.toml").write_text(
        '[tool.pytest.ini_options]\ntestpaths = ["tests", "src/view/tests"]\n', encoding="utf-8"
    )
    names = [f"{folder}/test_m{n}.py" for folder in ("tests", "src/view/tests") for n in range(10)]
    for name in names:
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("def test_a():\n    pass\n", encoding="utf-8")
    durations = {f"{name}::test_a": 0.1 for name in names[:measured]}
    # A time for a file since removed must not count as cover.
    durations["tests/test_removed.py::test_a"] = 0.1
    (root / ".test_durations").write_text(json.dumps(durations), encoding="utf-8")
    return root


def test_the_recorded_times_cover_the_suite() -> None:
    assert len(suite_files(ROOT)) > 1
    message = stale_message(ROOT)
    assert message is None, message


def test_the_limit_is_shown_on_a_made_up_file_on_each_side(tmp_path: Path) -> None:
    """A quarter missing passes; one file more fails with the share and the command."""
    at_limit = tmp_path / "at_limit"
    over_limit = tmp_path / "over_limit"
    at_limit.mkdir()
    over_limit.mkdir()
    assert stale_message(_made_up_suite(at_limit, measured=15)) is None
    message = stale_message(_made_up_suite(over_limit, measured=14))
    assert message is not None
    assert "6 of 20 test files (30.0%)" in message
    assert REFRESH_COMMAND in message


def test_the_message_names_the_command_the_guide_gives() -> None:
    guide = (ROOT / "CONTRIBUTING.md").read_text(encoding="utf-8")
    assert REFRESH_COMMAND in guide.splitlines()


def _script(name: str) -> ModuleType:
    """A script loaded from its file, as scripts/ is not a package."""
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


_ci_durations = _script("ci_durations")
_check_pr_body = _script("check_pr_body")

_GROUP_CASES = [
    ("tests.test_m0", "test_a"),
    ("tests.test_m1", "test_b[x.y-1]"),
    ("tests.test_m2.TestKind", "test_c"),
    ("src.view.tests.test_m0", "test_a"),
]


def _junit(cases: list[tuple[str, str]], seconds: float) -> str:
    """A JUnit file as pytest writes it, with every case taking ``seconds``."""
    rows = "".join(f'<testcase classname="{c}" name="{n}" time="{seconds}"/>' for c, n in cases)
    return f'<?xml version="1.0"?><testsuites><testsuite name="pytest">{rows}</testsuite></testsuites>'


def test_four_groups_junit_times_cover_every_test_they_ran(tmp_path: Path) -> None:
    """Each of four groups' cases gets its time, written as pytest --store-durations does."""
    root = _made_up_suite(tmp_path, measured=2)
    groups = tmp_path / "junit"
    for number, case in enumerate(_GROUP_CASES, start=1):
        group = groups / f"junit-{number}"
        group.mkdir(parents=True)
        (group / "junit.xml").write_text(_junit([case], 0.5 * number), encoding="utf-8")
    before, after = _ci_durations.refresh(root, sorted(groups.rglob("*.xml")))
    written = json.loads((root / ".test_durations").read_text(encoding="utf-8"))
    expected = {
        "tests/test_m0.py::test_a": 0.5,
        "tests/test_m1.py::test_b[x.y-1]": 1.0,
        "tests/test_m2.py::TestKind::test_c": 1.5,
        "src/view/tests/test_m0.py::test_a": 2.0,
    }
    assert {name: written[name] for name in expected} == expected
    assert (root / ".test_durations").read_text(encoding="utf-8") == json.dumps(
        written, sort_keys=True, indent=4
    )
    assert (before, after) == (0.9, 0.8)


def _view_module(root: Path) -> None:
    """Declare ``src/view/tests`` as the terminal view's tests in a made-up suite."""
    module = root / "src" / "dev_org" / "entries" / "tui" / "module.toml"
    module.parent.mkdir(parents=True)
    module.write_text('[module]\ntests = ["src/view/tests"]\n', encoding="utf-8")


def test_the_views_tests_keep_their_recorded_times(tmp_path: Path) -> None:
    """CI's times never replace a view test's recorded time, whose ceiling would go red."""
    root = _made_up_suite(tmp_path, measured=11)
    _view_module(root)
    junit = tmp_path / "junit.xml"
    junit.write_text(_junit(_GROUP_CASES, 9.0), encoding="utf-8")
    _ci_durations.refresh(root, [junit])
    written = json.loads((root / ".test_durations").read_text(encoding="utf-8"))
    assert written["src/view/tests/test_m0.py::test_a"] == 0.1
    assert written["tests/test_m0.py::test_a"] == 9.0


def test_a_view_test_without_a_time_gets_the_one_ci_measured(tmp_path: Path) -> None:
    """Issue #3634: held back entirely, a new view test would never get a time."""
    root = _made_up_suite(tmp_path, measured=0)
    _view_module(root)
    junit = tmp_path / "junit.xml"
    junit.write_text(_junit(_GROUP_CASES, 9.0), encoding="utf-8")
    _ci_durations.refresh(root, [junit])
    written = json.loads((root / ".test_durations").read_text(encoding="utf-8"))
    assert written["src/view/tests/test_m0.py::test_a"] == 9.0


def untimed_view_tests(root: Path) -> list[str]:
    """The terminal view's tests with no recorded time in ``root``'s durations file."""
    durations = json.loads((root / ".test_durations").read_text(encoding="utf-8"))
    # A parametrized test is recorded once per case, as ``id[case]``.
    timed = {name.split("[", 1)[0] for name in durations}
    ids = view_test_ids(root, list(_ci_durations.view_test_prefixes(root)))
    return [name for name in ids if name not in timed]


def untimed_message(untimed: list[str]) -> str | None:
    """Say which view tests need a measured time and how to record it, or None."""
    if not untimed:
        return None
    return (
        f"{len(untimed)} of the terminal view's tests have no time in .test_durations, so its "
        "time ceiling counts each at a guess; measure them and add their entries "
        f"(issue #3634): {REFRESH_COMMAND} {' '.join(untimed)}"
    )


def test_every_view_test_has_a_recorded_time() -> None:
    """A delivery that adds view tests records their measured times in the same change."""
    message = untimed_message(untimed_view_tests(ROOT))
    assert message is None, message


def test_a_new_view_test_without_a_time_is_named(tmp_path: Path) -> None:
    root = _made_up_suite(tmp_path, measured=11)
    _view_module(root)
    untimed = untimed_view_tests(root)
    assert untimed == [f"src/view/tests/test_m{n}.py::test_a" for n in range(1, 10)]
    message = untimed_message(untimed)
    assert message is not None
    assert message.startswith("9 of the terminal view's tests have no time")
    assert untimed_message([]) is None


def test_a_case_whose_file_is_gone_is_left_out(tmp_path: Path) -> None:
    assert _ci_durations.node_id("tests.test_gone", "test_a", tmp_path) is None


def test_a_green_main_run_refreshes_the_times_through_one_pull_request() -> None:
    """The workflow joins the groups' files after main is green, from the 20% share."""
    workflow = (ROOT / ".github" / "workflows" / "checks.yml").read_text(encoding="utf-8")
    job = workflow.split("\n  durations:\n", 1)[1].split("\n\n  # ", 1)[0]
    assert "github.event_name == 'push'" in job
    assert "needs.checks.result == 'success'" in job
    assert "python scripts/ci_durations.py" in job
    assert "steps.join.outputs.needed == 'true'" in job
    assert "git push --force" in job
    assert _ci_durations.REFRESH_SHARE == 0.20
    assert "junit-${{ matrix.group }}" in workflow


def test_a_share_of_20_percent_starts_the_measuring_and_19_does_not() -> None:
    """Issue #4425: the refresh starts well before the 25% limit turns main red."""
    assert _ci_durations.refresh_needed(220 / 1100, 0.0)
    assert not _ci_durations.refresh_needed(19 / 100, 0.0)
    # Nothing measured lowered the share, so there is nothing to commit.
    assert not _ci_durations.refresh_needed(0.20, 0.20)
    assert _ci_durations.REFRESH_SHARE < LIMIT_SHARE


def test_main_commits_the_times_once_a_fifth_of_the_files_has_none(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Four of 20 files without a time make the main run open its refresh."""
    (tmp_path / "suite").mkdir()
    root = _made_up_suite(tmp_path / "suite", measured=16)
    groups, texts, output = tmp_path / "junit", tmp_path / "texts", tmp_path / "output"
    groups.mkdir()
    texts.mkdir()
    case = [("src.view.tests.test_m6", "test_a")]
    (groups / "junit.xml").write_text(_junit(case, 1.0), encoding="utf-8")
    monkeypatch.chdir(root)
    monkeypatch.setenv("GITHUB_OUTPUT", str(output))
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    assert _ci_durations.main(["ci_durations.py", str(groups), str(texts)]) == 0
    assert output.read_text(encoding="utf-8") == "needed=true\n"
    assert "20.0%" in (texts / "commit.txt").read_text(encoding="utf-8")


def test_the_refresh_job_runs_after_a_skipped_job_and_never_reddens_main() -> None:
    """A push skips the contract job, which would silently skip every job behind it."""
    workflow = (ROOT / ".github" / "workflows" / "checks.yml").read_text(encoding="utf-8")
    job = workflow.split("\n  durations:\n", 1)[1].split("\n\n  # ", 1)[0]
    assert "if: ${{ !cancelled() && github.event_name == 'push'" in job
    assert "\n    continue-on-error: true\n" in job
    assert ": write" not in job


def test_the_refresh_merges_on_its_own_and_names_both_shares() -> None:
    workflow = (ROOT / ".github" / "workflows" / "checks.yml").read_text(encoding="utf-8")
    job = workflow.split("\n  durations:\n", 1)[1].split("\n\n  # ", 1)[0]
    assert 'gh pr merge "$branch" --auto --rebase' in job
    # The workflow's own token starts no checks, so auto-merge would never fire.
    assert "github.token" not in job
    assert "GH_TOKEN: ${{ steps.app.outputs.token }}" in job
    assert "persist-credentials: false" in job
    assert 'python scripts/ci_durations.py junit "$RUNNER_TEMP"' in job
    assert 'git commit --file "$RUNNER_TEMP/commit.txt"' in job
    assert job.count('--body-file "$RUNNER_TEMP/body.md"') == 2


def test_the_refresh_texts_pass_the_checks_and_record_both_shares(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A fault in either text would stop the refresh from ever merging on its own."""
    root = _made_up_suite(tmp_path, measured=2)
    groups, texts, output = tmp_path / "junit", tmp_path / "texts", tmp_path / "output"
    groups.mkdir()
    texts.mkdir()
    (groups / "junit.xml").write_text(_junit(_GROUP_CASES, 1.0), encoding="utf-8")
    monkeypatch.chdir(root)
    monkeypatch.setenv("GITHUB_OUTPUT", str(output))
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(tmp_path / "summary"))
    assert _ci_durations.main(["ci_durations.py", str(groups), str(texts)]) == 0
    assert output.read_text(encoding="utf-8") == "needed=true\n"
    message = (texts / "commit.txt").read_text(encoding="utf-8")
    body = (texts / "body.md").read_text(encoding="utf-8")
    assert message_faults(message, changed_lines=2000, file_names=(".test_durations",)) == []
    assert _check_pr_body.faults(body, "", [".test_durations"]) == ([], [])
    for text in (message, body, (tmp_path / "summary").read_text(encoding="utf-8")):
        assert "90.0%" in text
        assert "80.0%" in text
