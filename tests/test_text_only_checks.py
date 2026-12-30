"""A text-only change runs only the text checks; any other change runs every test (GEN-R51, issue #5901).

The workflow's `changes` job pipes the changed files through two scripts:
``scripts/ci_changes.py`` decides whether the test groups run, and
``scripts/change_kind.py`` whether the change is text alone and which pages
it changed. These tests run both the way the job does, and read the workflow
for the jobs that act on their answers.
"""

from __future__ import annotations

import importlib.util
import re
import subprocess
import sys
from pathlib import Path

from tests.test_documented_commands import chosen

ROOT = Path(__file__).resolve().parent.parent
WORKFLOW = ROOT / ".github" / "workflows" / "checks.yml"

# A Markdown page, a skill and a decision record: text, as GEN-R51 names it.
TEXT_ONLY = ["docs/development/work-protocol.md", "skills/dev-org-backlog/SKILL.md", "decisions/README.md"]
TEXT = "needs.changes.outputs.text != 'true'"


def _outputs(script: str, paths: list[str]) -> dict[str, str]:
    """What one of the `changes` job's scripts prints for a pull request with ``paths``."""
    result = subprocess.run(
        [sys.executable, f"scripts/{script}", "pull_request"],
        input="\n".join(paths) + "\n",
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    )
    return dict(line.split("=", 1) for line in result.stdout.splitlines())


def _job(name: str) -> str:
    """The lines of one top-level job in the workflow, up to the next job."""
    pattern = rf"^  {re.escape(name)}:\n(.*?)(?=^  [a-z][a-z-]*:\n|\Z)"
    match = re.search(pattern, WORKFLOW.read_text(), re.MULTILINE | re.DOTALL)
    assert match, f"no job named {name}"
    return match.group(1)


def _condition(name: str) -> str:
    """The job's own `if:` line."""
    match = re.search(r"^    if: (.*)$", _job(name), re.MULTILINE)
    assert match, f"job {name} has no condition"
    return match.group(1)


def test_a_text_only_change_runs_only_the_text_checks() -> None:
    kind = _outputs("change_kind.py", TEXT_ONLY)
    assert kind == {"text": "true", "pages": " ".join(sorted(TEXT_ONLY))}
    plan = _outputs("ci_changes.py", TEXT_ONLY)
    assert (plan["code"], plan["tests"]) == ("false", "")

    # No test group, no module's tests, no architecture or contract job runs.
    for job in ("groups", "checks"):
        assert _condition(job) == "needs.changes.outputs.code == 'true' || github.event_name == 'push'"
    assert _condition("module-tests") == "needs.changes.outputs.tests != ''"
    assert _condition("architecture") == TEXT
    assert _condition("contracts") == f"github.event_name == 'pull_request' && {TEXT}"

    # The one required check keeps its name, and runs the text tests on the changed pages.
    gate = _job("checks-final")
    assert WORKFLOW.read_text().count("name: checks (3.14)") == 1
    assert "name: checks (3.14)" in gate
    assert f"(needs.architecture.result != 'success' && {TEXT})" in gate
    assert "DEVORG_DOCUMENTED_PAGES: ${{ needs.changes.outputs.pages }}" in gate
    assert "uv run pytest -q -p no:cacheprovider -n 4 \\\n            tests/test_english_only.py" in gate


def _ran(name: str, start: str, end: str, conclusion: str = "success") -> dict[str, str]:
    """One check run as GitHub recorded it, started and ended at these seconds past 05:51 UTC."""
    return {
        "name": name,
        "started_at": f"2026-12-30T05:51:{start}Z",
        "completed_at": f"2026-12-30T05:51:{end}Z",
        "conclusion": conclusion,
    }


#: The check runs of draft PR #5975, a one-word change to a Markdown page on
#: top of this change, closed unmerged once timed. Before it, PR #5920 took
#: 124 s in the required check and 169 s in all (issue #5885).
MEASURED_TEXT_ONLY_RUN = [
    _ran("changes", "05", "13"),
    _ran("commits", "13", "25"),
    _ran("layer-warning", "06", "37"),
    _ran("architecture", "14", "14", "skipped"),
    _ran("checks (3.14)", "32", "56"),
]


def test_a_text_only_change_s_checks_finished_within_a_minute_on_ci() -> None:
    # The timing script of issue #5885, which is not in a package, loaded by its path.
    script = ROOT / "scripts" / "text_only_check_time.py"
    spec = importlib.util.spec_from_file_location("text_only_check_time", script)
    assert spec is not None
    assert spec.loader is not None
    text_only_check_time = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = text_only_check_time  # a dataclass looks its module up by name
    spec.loader.exec_module(text_only_check_time)
    measured = text_only_check_time.measure(5975, MEASURED_TEXT_ONLY_RUN, ("commits", "checks (3.14)"))
    assert measured is not None
    assert measured.seconds == 43.0
    assert measured.seconds < text_only_check_time.LIMIT_SECONDS
    assert measured.slowest_job == "layer-warning"


def test_a_text_only_change_beyond_markdown_runs_every_page_s_commands() -> None:
    kind = _outputs("change_kind.py", ["docs/a.md", "scripts/night-watch.sh"])
    assert kind == {"text": "true", "pages": ""}


def test_the_documented_commands_run_only_on_the_named_pages() -> None:
    cases = [("a.md", "dev-org x", ""), ("b.md", "dev-org y", "")]
    assert chosen(cases, "b.md c.md") == [("b.md", "dev-org y", "")]
    assert chosen(cases, "") == cases


def test_a_workflow_change_runs_every_test() -> None:
    changed = [".github/workflows/checks.yml", "docs/development/work-protocol.md"]
    assert _outputs("change_kind.py", changed) == {"text": "false", "pages": ""}
    assert _outputs("ci_changes.py", changed)["code"] == "true"
    # `code` is what starts the groups; `text` false keeps every other job on.
    assert "needs.changes.outputs.code == 'true'" in _condition("groups")
    assert "needs.changes.outputs.code == 'true'" in _condition("checks")


def test_a_push_to_main_is_never_text_only() -> None:
    result = subprocess.run(
        [sys.executable, "scripts/change_kind.py", "push"],
        input="docs/a.md\n",
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    )
    assert result.stdout == "text=false\npages=\n"
