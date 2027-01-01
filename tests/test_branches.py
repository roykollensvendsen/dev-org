"""The branch-name and generated-file rules live in one small module (issue #1053).

The GitHub adapter reads them from there, so it no longer depends on the large
delivery and merge files; the old names stay the very same objects.
"""

from __future__ import annotations

import ast
import pathlib

from dev_org.core.delivery.steps import delivery
from dev_org.core.merge.steps import merge
from dev_org.model.names import branches

#: The GitHub adapter is a folder: its pull request and conflict files read the
#: branch rules, so the check looks at every file in it (issue #1558).
_GITHUB = pathlib.Path(__file__).resolve().parents[1] / "src" / "dev_org" / "adapters" / "gateway" / "github"


def test_old_names_are_the_moved_objects() -> None:
    assert delivery.is_delivery_branch is branches.is_delivery_branch
    assert merge.GENERATED_FILES is branches.GENERATED_FILES


def test_delivery_branch_rule_is_unchanged() -> None:
    assert branches.is_delivery_branch("devorg/1053-branch-names-core-common")
    assert branches.is_delivery_branch("devorg/7-" + "a" * branches.SLUG_LIMIT)
    for rejected in ("devorg/7-" + "a" * 31, "devorg/013-x", "fix/13-decimals", "devorg/7-Bad", ""):
        assert not branches.is_delivery_branch(rejected), rejected


def test_generated_files_name_their_script() -> None:
    assert branches.GENERATED_FILES["spec/README.md"] == "python scripts/spec_pages.py --write"


def test_github_adapter_no_longer_imports_the_large_core_files() -> None:
    imported = {
        node.module
        for path in sorted(_GITHUB.glob("*.py"))
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
        if isinstance(node, ast.ImportFrom)
    }
    assert "dev_org.model.names.branches" in imported
    assert "dev_org.core.delivery.steps.delivery" not in imported
    assert "dev_org.core.merge.steps.merge" not in imported
