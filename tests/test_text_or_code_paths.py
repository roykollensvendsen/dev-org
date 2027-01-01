"""Every changed path counts as text or as code, the same way in CI and in the timing script (issue #6583).

GEN-R51 gives every change exactly one of two runs: the text checks or every
test. CI's `changes` job decides through `scripts/ci_changes.py`, whose rule
is `classify` in `dev_org.core.delivery.checks.module_tests`; `scripts/text_only_check_time.py`
keeps its own list so it runs without the package. These tests keep the two
the same, so a code change cannot skip its tests and the measured time
describes the rule CI uses.
"""

from __future__ import annotations

import pathlib
import subprocess
import sys
from typing import TYPE_CHECKING

from dev_org.core.delivery.checks.module_tests import classify

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "scripts"))

import text_only_check_time

if TYPE_CHECKING:
    import pytest

_ROOT = pathlib.Path(__file__).resolve().parent.parent

#: Paths at the edges of each rule: a top-level file, a nested one, and names
#: that look like code but are not, or the reverse.
_PROBES = (
    "README.md",
    "conftest.py",
    "pyproject.toml",
    "uv.lock",
    "scripts/ci_changes.py",
    "scripts/hook.sh",
    "src/dev_org/core/delivery/checks/module_tests.py",
    "src/dev_org/AGENTS.md",
    "tests/test_english_only.py",
    "tests/fixtures/page.md",
    ".github/workflows/checks.yml",
    ".github/pull_request_template.md",
    "docs/src/page.md",
    "skills/dev-org-backlog/SKILL.md",
    "decisions/ADR-DEV-011.md",
)


def _ci_says_code(path: str) -> bool:
    """Whether CI's rule counts ``path`` as code on a push, where no module narrows it."""
    return classify([path], "push", [])["code"] == "true"


def _script_says_text(path: str) -> bool:
    """Whether the timing script counts ``path`` as text."""
    return text_only_check_time.is_text_only([path])


def _disagreements(paths: list[str] | tuple[str, ...]) -> list[str]:
    """Each path that one rule counts as text and the other as code, with which says what."""
    found = []
    for path in paths:
        code, text = _ci_says_code(path), _script_says_text(path)
        if code and text:
            found.append(f"{path}: CI counts it as code, the script as text (both classes)")
        elif not code and not text:
            found.append(f"{path}: CI counts it as text, the script as code (neither class)")
    return found


def _tracked() -> list[str]:
    """Every file git tracks in this checkout."""
    listed = subprocess.run(
        ["git", "ls-files"], cwd=_ROOT, capture_output=True, text=True, check=True, timeout=10
    )
    return listed.stdout.splitlines()


def test_the_workflow_sorts_changes_with_the_rule_compared_here() -> None:
    """CI's `changes` job pipes the changed files into the script that uses `classify`."""
    workflow = (_ROOT / ".github" / "workflows" / "checks.yml").read_text(encoding="utf-8")
    shared = (_ROOT / "scripts" / "ci_changes.py").read_text(encoding="utf-8")
    assert "python scripts/ci_changes.py" in workflow
    assert "classify = _rule.classify" in shared


def test_ci_and_the_script_count_each_edge_path_the_same() -> None:
    """A path one rule counts as text and the other as code is named."""
    assert _disagreements(_PROBES) == []


def test_a_disagreement_names_the_path_and_the_rule_that_differs(monkeypatch: pytest.MonkeyPatch) -> None:
    """The message says which path and which way the two rules differ."""
    monkeypatch.setattr(text_only_check_time, "CODE_PATTERNS", ("src/*", "docs/*"))
    found = _disagreements(["src/dev_org/x.py", "tests/test_a.py", "docs/page.md", "README.md"])
    assert found == [
        "tests/test_a.py: CI counts it as code, the script as text (both classes)",
        "docs/page.md: CI counts it as text, the script as code (neither class)",
    ]


def test_every_tracked_file_is_text_or_code_never_both_nor_neither() -> None:
    """Each file `git ls-files` prints falls in exactly one of the two classes."""
    tracked = _tracked()
    assert tracked
    assert _disagreements(tracked) == []
