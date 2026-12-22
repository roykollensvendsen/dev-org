"""The whole wording of the picture comment, word for word (issue #3109)."""

from __future__ import annotations

from dev_org.gateway import pr_shots as pr_shots_text

HEAD = "0123456789abcdef" + "0" * 24


def test_the_picture_comment_is_pinned_word_for_word() -> None:
    comparison = pr_shots_text.Comparison(changed=("home",), unchanged=("flow",))
    body = pr_shots_text.comment_body("owner/project", "pr-7/0123456789ab", HEAD, comparison)
    pictures = "https://raw.githubusercontent.com/owner/project/pr-shots/pr-7/0123456789ab"
    assert body == (
        "### Pictures of the view at 0123456789ab\n"
        "\n"
        "| Screen | Before | After |\n"
        "| --- | --- | --- |\n"
        f"| home | ![home before]({pictures}/before/home.svg?sanitize=true)"
        f" | ![home after]({pictures}/after/home.svg?sanitize=true) |\n"
        "\n"
        "Unchanged: flow.\n"
    )


def test_the_missing_pictures_comment_is_pinned_word_for_word() -> None:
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
