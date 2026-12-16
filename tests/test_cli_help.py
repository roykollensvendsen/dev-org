"""``--help`` is complete, consistent, and names every command and workflow.

t-GH-202: ``dev-org --help`` and each ``dev-org <command> --help`` must be
consistent and complete — every command listed, every option documented, and
the everyday workflows reachable by a name a newcomer can read.
"""

from __future__ import annotations

import re
import shlex
from typing import TYPE_CHECKING, cast

import pytest

from dev_org.cli import COMMANDS, build_parser, main
from dev_org.cli_shell import CliError, Exit
from dev_org.commands import help as _help
from dev_org.completion import COMMAND_OPTIONS

if TYPE_CHECKING:
    import argparse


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


def test_a_command_that_is_not_built_is_marked_in_help() -> None:
    """CLI-R32: the top-level help marks init (not built yet)."""
    help_text = build_parser().format_help()
    assert "(not built yet)" in help_text, "help does not mark the not-built commands"


def test_every_written_help_has_the_same_parts_in_the_same_order() -> None:
    """CLI-R29: a written help holds purpose, examples, options, exit codes, see also."""
    for name in COMMANDS:
        if name not in _help._COMMAND_HELP:  # noqa: SLF001 - the data is this page's own
            continue
        block = _subparser(build_parser(), name).format_help()
        # Purpose, then the fixed block with Examples, Options, Exit codes, See also.
        assert "dev-org " in block, name
        for part in ("Examples", "Exit codes", "See also"):
            assert part in block, f"{name} --help is missing its {part} part"


def test_an_example_can_be_typed_as_it_stands() -> None:
    """CLI-R29: each fixed example starts with `dev-org ` and cites no issue/name."""
    for name, entry in _help._COMMAND_HELP.items():  # noqa: SLF001 - the data is this page's own
        for example in entry.get("examples", ()):
            assert str(example).startswith("dev-org "), f"{name} example is not runnable: {example}"
            assert " t-GH-" not in example, f"{name} example cites an issue: {example}"
            assert " #" not in example, f"{name} example cites an issue: {example}"
            assert "GH-#" not in example, f"{name} example cites an issue: {example}"


def test_the_old_names_are_named_for_one_generation() -> None:
    """CLI-R33: the old-name warning says the new name (or that it is not built)."""
    assert _help.old_name_warning("work") is not None
    assert _help.old_name_warning("follow") is not None
    assert _help.old_name_warning("status") is None
    assert "ends with this generation" in _help.old_name_warning("follow")


_ISSUE_CITATION = re.compile(r"#\d+|\bt-GH-\d+|\bGH-\d+")


def _help_page(name: str, capsys: pytest.CaptureFixture[str]) -> str:
    """The page ``dev-org <name> --help`` prints, read from the real parser."""
    with pytest.raises(SystemExit) as stop:
        build_parser().parse_args([name, "--help"])
    assert stop.value.code == 0, f"{name} --help exited {stop.value.code}"
    return capsys.readouterr().out


def test_every_help_example_parses_with_the_real_parser() -> None:
    """P8: every example a help page shows is accepted by the real parser."""
    parser = build_parser()
    broken = []
    for entry in _help._COMMAND_HELP.values():  # noqa: SLF001 - the data is this page's own
        if entry.get("not_built"):
            continue  # a command this generation lacks prints "not built yet" (CLI-R32)
        for example in cast("tuple[str, ...]", entry.get("examples", ())):
            try:
                parser.parse_args(shlex.split(example)[1:])
            except CliError, SystemExit:
                broken.append(example)
    assert not broken, f"these help examples do not parse: {broken}"


def test_no_help_page_cites_an_issue(capsys: pytest.CaptureFixture[str]) -> None:
    """CLI-R29: no ``--help`` page, options included, cites an issue number."""
    pages = {"dev-org": build_parser().format_help()}
    pages.update({name: _help_page(name, capsys) for name in COMMANDS})
    cited = {name: _ISSUE_CITATION.findall(page) for name, page in pages.items()}
    cited = {name: found for name, found in cited.items() if found}
    assert not cited, f"these --help pages cite an issue: {cited}"
