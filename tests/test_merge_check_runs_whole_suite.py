"""The check that admits a change to main runs the whole suite (issue #4852).

DEL-R65 and GEN-R49: speed comes from running the tests in parallel, never
from choosing them. The required check, `checks (3.14)`, is an aggregate job;
the suite itself runs in the `checks` job it waits on, split into groups.
These tests read the workflow and refuse two ways a later speed change could
quietly choose tests: a pytest option that narrows the run in that job, and a
trigger filter that skips the workflow for a change under `src/` or `tests/`.

The repository has no YAML reader, so the workflow is read as text: a job is
the block under its two-space key below `jobs:`, the trigger the block under
`on:`.
"""

from __future__ import annotations

import pathlib
import re
import shlex

ROOT = pathlib.Path(__file__).parent.parent
WORKFLOW = ROOT / ".github" / "workflows" / "checks.yml"
REQUIRED_CHECK = "checks (3.14)"
SUITE_JOB = "checks"

NARROWING_OPTIONS = (
    "-k",
    "-m",
    "--lf",
    "--last-failed",
    "--ff",
    "--failed-first",
    "--deselect",
    "--sw",
    "--stepwise",
)
WHOLE_SUITE_PATHS = {"tests", "tests/"}
SHELL_BREAKS = {"|", "||", "&&", ";", "<", ">", ">>"}


def _blocks(text: str, indent: int) -> dict[str, str]:
    """Each key at the given indent, with the text of the lines below it."""
    key_line = re.compile(rf"^ {{{indent}}}([A-Za-z0-9_-]+):(.*)$")
    blocks: dict[str, list[str]] = {}
    current: list[str] | None = None
    for line in text.splitlines():
        match = key_line.match(line)
        if match:
            current = blocks.setdefault(match.group(1), [match.group(2)])
        elif current is not None:
            current.append(line)
    return {key: "\n".join(lines) for key, lines in blocks.items()}


def _jobs(workflow: str) -> dict[str, str]:
    return _blocks(_blocks(workflow, 0).get("jobs", ""), 2)


def _code_lines(block: str) -> list[str]:
    """The block's lines without comments, with backslash continuations joined."""
    joined = re.sub(r"\\\n\s*", " ", block)
    return [line for line in joined.splitlines() if not line.strip().startswith("#")]


def _words(command: str) -> list[str]:
    try:
        return shlex.split(command)
    except ValueError:
        return command.split()


def _pytest_arguments(line: str) -> list[str]:
    """The words a line passes to pytest, up to the end of that command."""
    words = _words(line)
    if "pytest" not in words:
        return []
    arguments = words[words.index("pytest") + 1 :]
    for position, word in enumerate(arguments):
        if word in SHELL_BREAKS:
            return arguments[:position]
    return arguments


def _addopts(line: str) -> list[str]:
    match = re.match(r"\s*PYTEST_ADDOPTS:\s*(.*)$", line)
    return _words(match.group(1)) if match else []


def _is_narrowing(word: str) -> bool:
    if any(word == option or word.startswith(option + "=") for option in NARROWING_OPTIONS):
        return True
    if word.startswith(("-k", "-m")) and not word.startswith("--"):
        return True
    looks_like_path = "/" in word or ".py" in word or word.startswith("$")
    return looks_like_path and not word.startswith("-") and word not in WHOLE_SUITE_PATHS


def narrowing_options(job: str) -> list[str]:
    """Every pytest word in a job's text that chooses which tests run."""
    found: list[str] = []
    for line in _code_lines(job):
        words = _pytest_arguments(line) + _addopts(line)
        found += [word for word in words if _is_narrowing(word)]
    return found


def _filter_entries(trigger: str, key: str) -> list[str]:
    """The entries of every `paths` or `paths-ignore` list in the trigger."""
    entries: list[str] = []
    lines = trigger.splitlines()
    for position, line in enumerate(lines):
        match = re.match(rf"^(\s*){re.escape(key)}:\s*(.*)$", line)
        if not match:
            continue
        inline = match.group(2).strip().strip("[]")
        entries += [item.strip(" '\"") for item in inline.split(",") if item.strip()]
        entries += _list_items(lines[position + 1 :], len(match.group(1)))
    return entries


def _list_items(lines: list[str], indent: int) -> list[str]:
    items: list[str] = []
    for line in lines:
        if line.strip() and len(line) - len(line.lstrip()) <= indent and not line.lstrip().startswith("-"):
            break
        if line.strip().startswith("-"):
            items.append(line.strip()[1:].strip(" '\""))
    return items


def _reaches_code(entry: str) -> bool:
    return entry.lstrip("!").startswith(("src", "tests", "*"))


def trigger_filters(workflow: str) -> list[str]:
    """Each trigger filter that lets a change under src/ or tests/ skip the check."""
    trigger = _blocks(workflow, 0).get("on", "")
    found = [f"paths: {entry}" for entry in _filter_entries(trigger, "paths")]
    ignored = _filter_entries(trigger, "paths-ignore")
    return found + [f"paths-ignore: {entry}" for entry in ignored if _reaches_code(entry)]


def refusals(workflow: str) -> list[str]:
    """Why a workflow's merge check would not run the whole suite; empty when it does."""
    jobs = _jobs(workflow)
    suite = jobs.get(SUITE_JOB, "")
    required = next((job for job in jobs.values() if f"name: {REQUIRED_CHECK}" in job), "")
    problems = [f"pytest option {word}" for word in narrowing_options(suite)]
    problems += [f"trigger {entry}" for entry in trigger_filters(workflow)]
    if not re.search(rf"needs:.*\b{SUITE_JOB}\b", required):
        problems.append(f"the required check does not wait on the {SUITE_JOB} job")
    if "dev-org check" not in suite and "pytest" not in suite:
        problems.append(f"the {SUITE_JOB} job runs no tests")
    return problems


def test_the_merge_check_runs_every_test() -> None:
    assert refusals(WORKFLOW.read_text(encoding="utf-8")) == []


def test_the_merge_check_trigger_skips_no_code_change() -> None:
    assert trigger_filters(WORKFLOW.read_text(encoding="utf-8")) == []


WHOLE = """\
name: checks
on:
  pull_request:
  push:
    branches: [main]
jobs:
  checks:
    runs-on: ubuntu-latest
    steps:
      - name: The suite, in groups
        env:
          PYTEST_ADDOPTS: -p no:cacheprovider -n auto --cov --cov-report=
        run: |
          uv run pytest -q -p no:randomly \\
            tests/
  checks-final:
    name: checks (3.14)
    needs: [changes, checks]
    steps:
      - run: echo done
"""

NARROWED = (
    WHOLE.replace("  pull_request:\n", "  pull_request:\n    paths-ignore:\n      - 'tests/**'\n")
    .replace("-n auto", "-n auto --lf")
    .replace("            tests/\n", "            tests/test_core.py -k fast\n")
)


def test_a_narrowed_workflow_is_refused_and_a_whole_one_passes() -> None:
    assert refusals(WHOLE) == []
    assert refusals(NARROWED) == [
        "pytest option --lf",
        "pytest option tests/test_core.py",
        "pytest option -k",
        "trigger paths-ignore: tests/**",
    ]


def test_each_narrowing_option_is_named() -> None:
    for option in ("-m slow", "--ff", "--deselect tests/x.py::t", "-kfast", "$MODULE_TESTS"):
        job = f"    steps:\n      - run: uv run pytest -q {option}\n"
        assert narrowing_options(job), option


def test_a_paths_filter_on_the_trigger_is_refused() -> None:
    workflow = WHOLE.replace("  push:\n", "  push:\n    paths: ['src/**', 'tests/**']\n")
    assert trigger_filters(workflow) == ["paths: src/**", "paths: tests/**"]
