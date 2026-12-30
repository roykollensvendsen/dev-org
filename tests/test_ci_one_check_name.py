"""A text-only change and any other change report under one check name (GEN-R51, issue #6140).

Branch protection and the merge pass wait on the name ``checks (3.14)``. A
text-only path that reported under another name would leave a pull request
waiting forever, or merge it with no gate. These tests read the checks
workflow and the rule it pipes the changed files through, and change neither.
"""

from __future__ import annotations

import importlib.util
import re
import subprocess
import sys
from fnmatch import fnmatch
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from types import ModuleType

ROOT = Path(__file__).parent.parent
WORKFLOW = (ROOT / ".github/workflows/checks.yml").read_text()

#: The check name branch protection on main requires, beside ``commits``.
REQUIRED = "checks (3.14)"
#: The gate's condition for the text-only path, and for every other change.
TEXT_ONLY = "if: needs.changes.outputs.code != 'true'"
FULL = "if: needs.changes.outputs.code == 'true'"
#: What the sorting job prints for a change that touches text alone.
TEXT_OUTPUTS = {"code": "false", "docs": "true", "folders": "", "tests": ""}


def _job(key: str) -> str:
    """One job's YAML block, from its key to the next two-space-indented key."""
    match = re.search(rf"^  {key}:\n(.*?)(?=^  [a-z][a-z0-9-]*:\n|\Z)", WORKFLOW, re.MULTILINE | re.DOTALL)
    assert match, f"no `{key}` job in .github/workflows/checks.yml"
    return match.group(1)


def _sorter() -> ModuleType:
    """The script the workflow's `changes` job pipes the changed files through."""
    spec = importlib.util.spec_from_file_location("ci_changes", ROOT / "scripts" / "ci_changes.py")
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _tracked() -> list[str]:
    """Every file in the checkout, as git names it."""
    listed = subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True, check=True)
    return listed.stdout.split()


def _text_only(outputs: dict[str, str]) -> bool:
    """Whether the sorting job's outputs send a change down the text-only path."""
    return outputs == TEXT_OUTPUTS


def _matches(path: str, patterns: tuple[str, ...]) -> bool:
    """Whether a path matches one of the workflow rule's code patterns."""
    return any(fnmatch(path, pattern) for pattern in patterns)


def _runs_tests(outputs: dict[str, str]) -> bool:
    """Whether the outputs run tests: the full groups, or a module's own tests."""
    return outputs["code"] == "true" or bool(outputs["tests"])


def test_both_paths_end_in_one_job_with_the_required_name() -> None:
    """The text-only and the full path end in the same job, named as branch protection requires.

    Only that job carries the name, it always runs, it reads the sorting job's
    answer, and it holds steps for each path under two complementary conditions.
    """
    gate = _job("checks-final")
    assert f"    name: {REQUIRED}\n" in gate
    assert WORKFLOW.count(f"name: {REQUIRED}\n") == 1
    assert "    if: always()\n" in gate
    assert re.search(r"^    needs: \[changes\b", gate, re.MULTILINE)
    assert TEXT_ONLY in gate
    assert FULL in gate
    assert "tests/test_english_only.py" in gate


def test_the_sorting_job_uses_the_rule_this_test_reads() -> None:
    """The workflow sorts the changed files with the script the next test calls."""
    changes = _job("changes")
    assert "| python scripts/ci_changes.py" in changes
    assert "code: ${{ steps.changed.outputs.code }}" in changes


def _assert_one_path(sorter: ModuleType, paths: list[tuple[str, str]], *, text: bool) -> None:
    """Each (event, path) changed alone takes one path, the text-only one exactly when ``text``."""
    modules = sorter.read_modules()
    for event, path in paths:
        outputs = sorter.classify([path], event, modules)
        assert _text_only(outputs) != _runs_tests(outputs), (event, path)
        assert _text_only(outputs) == text, (event, path)


def _one_code_file_per_module(sorter: ModuleType, code: list[str]) -> list[str]:
    """The first code file in each declared module's folder, and one outside them all."""
    folders = [f"{module.folder}/" for module in sorter.read_modules()]
    chosen = [next((path for path in code if path.startswith(folder)), "") for folder in folders]
    outside = next(path for path in code if not path.startswith("src/"))
    return [path for path in {*chosen, outside} if path]


def test_every_changed_path_falls_under_exactly_one_of_the_two() -> None:
    """Each tracked file, changed alone, is text only or runs tests, never both or neither.

    The workflow's own rule decides: a file is text only exactly when it
    matches none of its code patterns. Every file is tried on a push and every
    text file on a pull request. On a pull request a code file may run only
    its module's tests, so one file per module is tried there; the whole list
    would take minutes. A text file beside a code file still runs the tests.
    """
    sorter = _sorter()
    patterns = sys.modules["module_tests"].CODE_PATTERNS
    tracked = _tracked()
    code = [path for path in tracked if _matches(path, patterns)]
    text = sorted(set(tracked) - set(code))
    _assert_one_path(
        sorter, [(event, path) for path in text for event in ("push", "pull_request")], text=True
    )
    _assert_one_path(sorter, [("push", path) for path in code], text=False)
    _assert_one_path(
        sorter, [("pull_request", path) for path in _one_code_file_per_module(sorter, code)], text=False
    )
    mixed = sorter.classify(
        ["README.md", ".github/workflows/checks.yml"], "pull_request", sorter.read_modules()
    )
    assert mixed["code"] == "true"
