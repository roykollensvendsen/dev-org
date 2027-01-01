"""The whole wording of the description's pictures section, word for word (issue #3109)."""

from __future__ import annotations

import ast
from pathlib import Path

from dev_org.adapters.gateway import pr_shots
from dev_org.adapters.gateway.pr_shots import text as pr_shots_text

HEAD = "0123456789abcdef" + "0" * 24
WORDING = {"raw_url", "pictures_body", "missing_body", "missing_piece", "framed", "with_section"}


def _defined(module_file: str) -> set[str]:
    """The names of the functions a Python file defines, at any depth."""
    tree = ast.parse(Path(module_file).read_text(encoding="utf-8"))
    return {node.name for node in ast.walk(tree) if isinstance(node, ast.FunctionDef)}


def test_the_wording_is_defined_only_in_its_own_file() -> None:
    assert _defined(pr_shots_text.__file__) >= WORDING
    assert _defined(pr_shots.__file__) & WORDING == set()
    assert pr_shots.pictures_body is pr_shots_text.pictures_body
    assert pr_shots.missing_body is pr_shots_text.missing_body


def test_the_pictures_section_is_pinned_word_for_word() -> None:
    comparison = pr_shots_text.Comparison(changed=("home",), unchanged=("flow",))
    body = pr_shots_text.pictures_body("owner/project", "pr-7/0123456789ab", HEAD, comparison)
    pictures = "https://raw.githubusercontent.com/owner/project/pr-shots/pr-7/0123456789ab"
    assert body == (
        "### Pictures of the view at 0123456789ab\n"
        "\n"
        "Each changed screen is one picture: the whole window before on the left under a red BEFORE (main),"
        " and after on the right under a green AFTER (this pull request). A red box marks each change.\n"
        "\n"
        "#### home\n"
        "\n"
        f"![home compare]({pictures}/compare/home.svg?sanitize=true)\n"
        "\n"
        "Unchanged: flow.\n"
    )


def test_the_missing_pictures_text_is_pinned_word_for_word() -> None:
    reason = "RuntimeError: it failed: Traceback:\nModuleNotFoundError: No module named 'psycopg'\nexit 1"
    assert pr_shots_text.missing_body(HEAD, reason) == (
        "### Pictures of the view at 0123456789ab are missing\n"
        "\n"
        "**Missing:** ModuleNotFoundError: No module named 'psycopg'\n"
        "\n"
        "This pull request changes the view, but its pictures could not be taken:\n"
        "\n"
        "```\n"
        "RuntimeError: it failed: Traceback:\n"
        "ModuleNotFoundError: No module named 'psycopg'\n"
        "exit 1\n"
        "```\n"
    )
