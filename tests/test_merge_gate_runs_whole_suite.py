"""The check that lets a change into main runs every test (DEL-R65, GEN-R49).

Epic #653 tells why: on PR #647 the failures came from a file that picking
tests by change would have skipped. These tests read the workflow and refuse
the job that runs the suite for a pull request when it picks tests: by
``-k``, ``-m``, ``--deselect``, ``--lf``, a list of test paths, or a step
that runs only when some paths changed. They only read the workflow file.
"""

from __future__ import annotations

import re
import shlex
from pathlib import Path

ROOT = Path(__file__).parent.parent
WORKFLOW_PATH = ROOT / ".github/workflows/checks.yml"
SUITE_JOB = "checks"

# A flag that narrows pytest to some tests. The short ones also match when
# glued to their value, as in ``-kquick``.
PICKING_SHORT = ("-k", "-m")
PICKING_LONG = (
    "--deselect",
    "--lf",
    "--last-failed",
    "--ignore",
    "--ignore-glob",
)
# A step condition or action that makes a step depend on which files changed.
CHANGED_PATH_MARKS = ("needs.changes", "hashFiles", "changed", "paths-filter")
SEPARATORS = {"|", "||", "&", "&&", ";", "(", ")"}
# The test folder as a whole names every test, so it narrows nothing.
WHOLE_SUITE_PATHS = ("tests", "tests/", "./tests", "./tests/")
# pytest-split's options cut the suite into groups that together run it all
# (epic #654); their values are counts or a variable, never a test path.
SPLIT_OPTIONS = ("--splits", "--group")


def _job(workflow: str, key: str) -> str:
    """One job's YAML block, from its key to the next two-space-indented key."""
    pattern = rf"^  {key}:\n(.*?)(?=^  [a-z][a-z0-9-]*:\n|\Z)"
    match = re.search(pattern, workflow, re.MULTILINE | re.DOTALL)
    assert match, f"no `{key}` job in the workflow"
    return match.group(1)


def _steps(job: str) -> list[str]:
    """The job's steps, each as its own block of YAML without comments."""
    body = job.split("\n    steps:\n", 1)[-1]
    lines = [line for line in body.splitlines() if not line.strip().startswith("#")]
    blocks = re.split(r"^(?=      - )", "\n".join(lines), flags=re.MULTILINE)
    return [block for block in blocks if block.strip().startswith("- ")]


def _field(step: str, key: str) -> str:
    """The first value of ``key`` in the step, or an empty string."""
    match = re.search(rf"^\s*(?:- )?{key}:\s*(.*)$", step, re.MULTILINE)
    return match.group(1).strip() if match else ""


def _step_name(step: str) -> str:
    """The step's name, or its first line when it has none."""
    return _field(step, "name") or step.strip().splitlines()[0].lstrip("- ").strip()


def _run_text(step: str) -> str:
    """The shell the step runs, with a block scalar's lines joined up."""
    match = re.search(r"^(\s*)(?:- )?run:\s*(.*)$", step, re.MULTILINE)
    if not match:
        return ""
    if match.group(2) not in ("|", ">", "|-", ">-"):
        return match.group(2)
    rest = step[match.end() :].splitlines()
    deeper = [line for line in rest if len(line) - len(line.lstrip()) > len(match.group(1))]
    return "\n".join(deeper).replace("\\\n", " ")


def _flag_picks(token: str) -> bool:
    """Whether one pytest argument narrows the run to some tests."""
    if token.startswith("--"):
        return token.split("=", 1)[0] in PICKING_LONG
    return token.startswith(PICKING_SHORT)


def _path_picks(token: str) -> bool:
    """Whether one pytest argument names some tests by path or variable."""
    if token.startswith("-") or token in WHOLE_SUITE_PATHS:
        return False
    return token.startswith(("tests", "$")) or ".py" in token or "::" in token


def _pytest_commands(words: list[str]) -> list[list[str]]:
    """The arguments of each ``pytest`` command among the shell words."""
    commands: list[list[str]] = []
    current: list[str] | None = None
    for word in words:
        if word in SEPARATORS:
            current = None
        elif word == "pytest":
            current = []
            commands.append(current)
        elif current is not None:
            current.append(word)
    return commands


def _without_split_values(args: list[str]) -> list[str]:
    """The arguments with each ``--splits``/``--group`` value left out."""
    kept: list[str] = []
    skip_next = False
    for arg in args:
        if not skip_next:
            kept.append(arg)
        skip_next = not skip_next and arg in SPLIT_OPTIONS
    return kept


def _picks_in_pytest_args(words: list[str]) -> list[str]:
    """The arguments that pick tests, among those after a ``pytest`` word."""
    args = [arg for command in _pytest_commands(words) for arg in _without_split_values(command)]
    return [arg for arg in args if _flag_picks(arg) or _path_picks(arg)]


def _picks_in_run(run: str) -> list[str]:
    """The arguments that pick tests in each pytest command of a shell text."""
    found: list[str] = []
    for line in run.splitlines():
        lexer = shlex.shlex(line, posix=True, punctuation_chars=True)
        lexer.wordchars += "$:{}[],@%+"
        found += _picks_in_pytest_args(list(lexer))
    return found


def _picks_in_addopts(step: str) -> list[str]:
    """The picking flags pytest takes from the step's ``PYTEST_ADDOPTS``."""
    value = _field(step, "PYTEST_ADDOPTS")
    return [token for token in shlex.split(value) if _flag_picks(token)]


def _changed_path_mark(step: str) -> str:
    """The part of the step's condition or action that reads changed paths."""
    guard = f"{_field(step, 'if')} {_field(step, 'uses')}"
    return next((mark for mark in CHANGED_PATH_MARKS if mark in guard), "")


def _step_refusals(step: str) -> list[str]:
    """Why one step of the suite job runs only some tests, if it does."""
    name = _step_name(step)
    flags = _picks_in_addopts(step) + _picks_in_run(_run_text(step))
    refusals = [f"step {name!r} of job {SUITE_JOB!r} picks tests with {flag!r}" for flag in flags]
    mark = _changed_path_mark(step)
    if mark:
        refusals.append(f"step {name!r} of job {SUITE_JOB!r} runs only on some changed paths ({mark!r})")
    return refusals


def _trigger_refusals(workflow: str) -> list[str]:
    """Why the pull-request trigger runs the workflow on some paths only."""
    head = workflow.split("\njobs:", 1)[0] + "\n"
    trigger = re.search(r"^  pull_request:\n((?:    .*\n)*)", head, re.MULTILINE)
    if trigger and re.search(r"^\s*paths(-ignore)?:", trigger.group(1), re.MULTILINE):
        return ["the pull_request trigger runs only on some changed paths ('paths')"]
    return []


def suite_picking(workflow: str) -> list[str]:
    """Every way the workflow's pull-request suite job runs only some tests."""
    steps = _steps(_job(workflow, SUITE_JOB))
    assert steps, f"job {SUITE_JOB!r} has no steps"
    return _trigger_refusals(workflow) + [refusal for step in steps for refusal in _step_refusals(step)]


def _sample(run: str) -> str:
    """A small workflow whose suite job runs the given shell line."""
    return (
        "name: checks\non:\n  pull_request:\njobs:\n"
        f"  {SUITE_JOB}:\n    runs-on: ubuntu-latest\n    steps:\n"
        "      - uses: actions/checkout@v4\n"
        f"      - name: Run the suite\n        run: {run}\n"
    )


def test_the_suite_job_on_main_runs_every_test() -> None:
    """The workflow on main picks no tests in the job that runs the suite."""
    assert suite_picking(WORKFLOW_PATH.read_text()) == []


def test_a_sample_running_only_quick_tests_is_refused() -> None:
    """A suite step that runs ``pytest -k quick`` is refused, by step and flag."""
    refusals = suite_picking(_sample("uv run python -m pytest -k quick"))
    assert refusals == ["step 'Run the suite' of job 'checks' picks tests with '-k'"]


def test_a_sample_adding_k_delivery_is_refused_by_job_and_option() -> None:
    """Adding ``-k delivery`` to the gate's command is refused, naming both."""
    refusals = suite_picking(_sample("uv run pytest -q -k delivery tests/"))
    assert refusals == ["step 'Run the suite' of job 'checks' picks tests with '-k'"]


def test_the_whole_tests_folder_narrows_nothing() -> None:
    """Naming the whole test folder is accepted; one file in it is not."""
    assert suite_picking(_sample("uv run pytest -q tests/")) == []
    assert suite_picking(_sample("uv run pytest -q tests")) == []
    assert suite_picking(_sample("uv run pytest -q tests/core")) == [
        "step 'Run the suite' of job 'checks' picks tests with 'tests/core'"
    ]


def test_split_groups_are_accepted_but_narrowing_still_refused() -> None:
    """``--splits``/``--group`` pass, with any value; ``-k`` beside them does not."""
    split = "uv run pytest -q --splits $SPLITS --group ${{ matrix.group }} tests/"
    assert suite_picking(_sample(split)) == []
    assert suite_picking(_sample("uv run pytest --splits=4 --group=2")) == []
    assert suite_picking(_sample(f"{split} -k delivery")) == [
        "step 'Run the suite' of job 'checks' picks tests with '-k'"
    ]


def test_each_way_of_picking_tests_is_refused() -> None:
    """Markers, deselection, last failures and path lists are each refused."""
    for run, flag in [
        ("pytest -m 'not slow'", "-m"),
        ("pytest --deselect tests/test_a.py::test_b", "--deselect"),
        ("uv run pytest -q --lf", "--lf"),
        ("pytest -q tests/test_a.py tests/test_b.py", "tests/test_a.py"),
        ("xargs uv run pytest -q $CHANGED_TESTS", "$CHANGED_TESTS"),
    ]:
        assert f"picks tests with {flag!r}" in " ".join(suite_picking(_sample(run))), run


def test_picking_flags_in_pytest_addopts_are_refused() -> None:
    """A picking flag handed to pytest through its environment is refused."""
    workflow = _sample("uv run dev-org check").replace(
        "        run:", "        env:\n          PYTEST_ADDOPTS: -n auto -k quick\n        run:"
    )
    assert suite_picking(workflow) == ["step 'Run the suite' of job 'checks' picks tests with '-k'"]


def test_a_step_run_only_on_changed_paths_is_refused() -> None:
    """A suite step whose condition reads the changed files is refused."""
    workflow = _sample("uv run pytest").replace(
        "        run:", "        if: needs.changes.outputs.code == 'true'\n        run:"
    )
    assert suite_picking(workflow) == [
        "step 'Run the suite' of job 'checks' runs only on some changed paths ('needs.changes')"
    ]


def test_a_pull_request_trigger_with_paths_is_refused() -> None:
    """A pull-request trigger limited to some paths is refused."""
    limited = "  pull_request:\n    paths: ['src/**']\n"
    workflow = _sample("uv run pytest").replace("  pull_request:\n", limited)
    assert suite_picking(workflow) == ["the pull_request trigger runs only on some changed paths ('paths')"]
