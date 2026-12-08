"""``--help`` is complete, consistent, and names every command and workflow.

t-GH-202: ``dev-org --help`` and each ``dev-org <command> --help`` must be
consistent and complete — every command listed, every option documented, and
the everyday workflows reachable by a name a newcomer can read.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

from dev_org.cli import COMMANDS, build_parser, main
from dev_org.cli_shell import Exit
from dev_org.completion import COMMAND_OPTIONS

if TYPE_CHECKING:
    import argparse

    import pytest


def _here(text: str) -> str:
    """Collapse wrapped help text back into searchable single spaces."""
    return re.sub(r"\s+", " ", text)


def _subparser(parser: argparse.ArgumentParser, name: str) -> argparse.ArgumentParser:
    for action in parser._actions:  # noqa: SLF001 - argparse exposes no public subparser lookup
        if hasattr(action, "choices") and isinstance(action.choices, dict) and name in action.choices:
            return action.choices[name]
    raise AssertionError(name)


def test_top_level_help_names_every_command() -> None:
    """``dev-org --help`` lists the whole command surface."""
    help_text = build_parser().format_help()
    for name in COMMANDS:
        assert name in help_text, f"--help omits the `{name}` command"


def test_top_level_help_names_the_common_workflows() -> None:
    """A newcomer finds pick/watch/steer/review/merge in the help itself."""
    help_text = build_parser().format_help()
    for label in ("pick", "watch", "steer", "review", "merge", "completion"):
        assert label in help_text, f"--help does not mention the `{label}` workflow"


def test_every_subcommand_help_documents_its_own_options() -> None:
    """``dev-org <command> --help`` shows that command's options, each with help."""
    parser = build_parser()
    for name in COMMANDS:
        sub = _subparser(parser, name)
        help_text = sub.format_help()
        for option in COMMAND_OPTIONS[name]:
            flag = next(iter(option.flags))
            assert flag in help_text, f"{name} --help omits {flag}"
            assert _here(option.help) in _here(help_text), f"{name} --help omits the help for {flag}"


def test_a_foreign_option_is_absent_from_another_commands_help() -> None:
    """A deliver-only option does not leak into a sibling command's help."""
    parser = build_parser()
    tmux_help = _subparser(parser, "tmux").format_help()
    assert "--issue" not in tmux_help


def test_top_level_help_takes_a_version_flag() -> None:
    """``dev-org --version`` is a real flag, not an unknown option (CLI-R29)."""
    assert "--version" in build_parser().format_help()


def test_version_flag_prints_the_version_and_exits_zero(capsys: pytest.CaptureFixture[str]) -> None:
    """CLI-R29: ``dev-org --version`` prints ``dev-org <version>`` and exits 0."""
    assert main(["--version"]) == Exit.OK
    captured = capsys.readouterr()
    assert captured.out.startswith("dev-org ")
    assert captured.out.endswith("\n")
    assert captured.err == ""


def test_the_report_commands_name_their_json_schema() -> None:
    """CLI-R35: each report's help names its own one ``--json`` schema."""
    parser = build_parser()
    for name, schema in (
        ("flow", "dev-org.flow.v1"),
        ("compare", "dev-org.compare.v1"),
        ("workload", "dev-org.workload.v1"),
    ):
        help_text = _subparser(parser, name).format_help()
        assert "--json" in help_text, f"{name} --help omits --json"
        assert schema in help_text, f"{name} --help does not name its {schema} schema"
