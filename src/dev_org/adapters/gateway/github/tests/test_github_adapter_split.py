"""The GitHub adapter keeps its pull request and conflict work in their own files (issue #1558).

The adapter in ``dev_org.adapters.gateway.github`` used to hold every GitHub action in
one file. These tests pin where the pull request and conflict methods now
live, that the adapter still offers them under the same names, that each
file of the folder stays under the 800-line cap, and that the two new files
import only the small shared core modules and the folder's own client.
"""

from __future__ import annotations

import ast
import pathlib

import pytest

from dev_org.adapters.gateway.github import GitHubAdapter
from dev_org.core.observe.quality.quality import profile as quality_profile

FOLDER = pathlib.Path(__file__).resolve().parents[1]

PULL_METHODS = (
    "open_pr",
    "find_pr",
    "list_open_prs",
    "open_pr_for_issue",
    "pr_reviews",
    "approving_reviews",
    "pr_merge_status",
    "pr_merged",
    "merge_pr",
)
CONFLICT_METHODS = ("pr_conflict", "regenerate_conflict_pr", "close_removed_code_pr")


@pytest.mark.parametrize("name", PULL_METHODS)
def test_the_pull_request_methods_live_in_their_own_file(name: str) -> None:
    assert getattr(GitHubAdapter, name).__module__ == "dev_org.adapters.gateway.github.pulls"


@pytest.mark.parametrize("name", CONFLICT_METHODS)
def test_the_conflict_methods_live_in_their_own_file(name: str) -> None:
    assert getattr(GitHubAdapter, name).__module__ == "dev_org.adapters.gateway.github.conflicts"


def test_every_file_of_the_github_adapter_stays_under_800_lines() -> None:
    for path in sorted(FOLDER.glob("*.py")):
        assert len(path.read_text(encoding="utf-8").splitlines()) < 800, path.name


def _dev_org_imports(path: pathlib.Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    return {
        node.module
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom) and node.module and node.module.startswith("dev_org.")
    }


def _shared(module: str) -> bool:
    """Whether ``module``, or the core folder holding it, ranks with the core's common part.

    A contract file such as ``core.adapter_contracts.gateway`` takes its folder's layer (issue #4727).
    """
    name = module.removeprefix("dev_org.")
    folder = ".".join(name.split(".")[:2])
    return "core-common" in {quality_profile.CLEAN.layer_of(name), quality_profile.CLEAN.layer_of(folder)}


@pytest.mark.parametrize("name", ["pulls.py", "conflicts.py"])
def test_the_new_files_use_only_shared_core_modules_and_the_folder(name: str) -> None:
    for module in _dev_org_imports(FOLDER / name):
        inside = module.startswith("dev_org.adapters.gateway.github.")
        shared = _shared(module)
        assert inside or shared or module.startswith("dev_org.foundation.state"), module
