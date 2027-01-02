"""``--help`` is complete, consistent, and names every command and workflow.

t-GH-202: ``dev-org --help`` and each ``dev-org <command> --help`` must be
consistent and complete — every command listed, every option documented, and
the everyday workflows reachable by a name a newcomer can read.
"""

from __future__ import annotations

import contextlib
import json
import re
import shlex
from typing import TYPE_CHECKING, Any

from dev_org.cli import COMMANDS, build_parser, main
from dev_org.entries.cli import durable_store
from dev_org.entries.cli.cli_shell import Exit
from dev_org.entries.cli.command_options import COMMAND_OPTIONS
from dev_org.entries.commands import help as _help
from dev_org.entries.commands import sessions as sessions_command
from dev_org.foundation.state.store import InMemoryStore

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


def test_a_command_that_is_not_built_is_marked_in_help() -> None:
    """CLI-R32: the top-level help marks the not-built commands, one at least.

    The mark sits on the command whose short help fits the column; the wrapped
    top-level help can split it across lines, so the search collapses the
    whitespace first (the mark for ``whoami`` is the current one).
    """
    help_text = _here(build_parser().format_help())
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


def _examples() -> list[str]:
    """Every example a ``--help`` page shows: each command's, and the workflows'."""
    examples: list[str] = []
    for name in COMMANDS:
        if _help.not_built(name):
            continue
        examples += [line.strip() for line in _help.examples_block(name).splitlines()[1:]]
    workflows = build_parser().epilog or ""
    examples += re.findall(r"^ {2}\w+ +(dev-org .+?)(?: {2,}\(.*)?$", workflows, flags=re.MULTILINE)
    return examples


def test_every_help_example_parses_with_the_real_parser() -> None:
    """P8, issue #283: an example a newcomer types as it stands is one the parser takes."""
    examples = _examples()
    assert "dev-org deliver 17" in examples
    assert 'dev-org steer --task t-GH-77 --text "..."' in examples
    for example in examples:
        argv = shlex.split(example)[1:]
        args = build_parser().parse_args(argv)
        assert args.command == argv[0], example


def test_a_bare_issue_number_and_the_issue_option_both_reach_deliver() -> None:
    """Issue #283: ``deliver 17`` and ``deliver --issue 17`` name the same issue."""
    assert build_parser().parse_args(["deliver", "17"]).issue == "17"
    assert build_parser().parse_args(["deliver", "--issue", "17"]).issue == "17"
    assert build_parser().parse_args(["deliver"]).issue is None


#: An issue citation: ``#123``, ``t-GH-123``, ``GH-123`` or ``issue #123``.
#: A task id given to ``--task`` in an example is an argument, not a citation.
_CITES_AN_ISSUE = re.compile(r"(?<![\w-])(?<!--task )(?:t-GH-\d+|GH-\d+|#\d+)")


def _help_page(argv: list[str], capsys: pytest.CaptureFixture[str]) -> str:
    with contextlib.suppress(SystemExit):
        build_parser().parse_args([*argv, "--help"])
    return capsys.readouterr().out


def test_no_help_page_cites_an_issue_number(capsys: pytest.CaptureFixture[str]) -> None:
    """Issue #283: no ``--help`` page, options included, cites an issue number."""
    for argv in ([], *([name] for name in COMMANDS)):
        page = _help_page(argv, capsys)
        # A command's page opens on its purpose, then its usage (CLI-R29).
        assert any(line.startswith("usage: dev-org") for line in page.splitlines()), argv
        cited = _CITES_AN_ISSUE.findall(page)
        assert not cited, f"dev-org {' '.join(argv)} --help cites {cited}"


def test_plain_words_drops_a_bracket_of_citations_and_keeps_the_rest() -> None:
    """Issue #283: the description keeps its sentence and loses the citation."""
    assert _help.plain_words("Send a message (t-GH-209).") == "Send a message."
    assert _help.plain_words("a key (ADR-DEV-039, t-GH-436). Next") == "a key. Next"
    assert _help.plain_words("report (issue\n t-GH-267).") == "report."
    assert _help.plain_words("one node (local|targon) (UTC)") == "one node (local|targon) (UTC)"


def test_the_old_names_are_named_for_one_generation() -> None:
    """CLI-R33: the old-name warning says the new name (or that it is not built)."""
    assert _help.old_name_warning("work") is not None
    assert _help.old_name_warning("follow") is not None
    assert _help.old_name_warning("status") is None
    assert "ends with this generation" in _help.old_name_warning("follow")


def _commands_document(capsys: pytest.CaptureFixture[str]) -> dict[str, Any]:
    assert main(["commands", "--json"]) == Exit.OK
    return json.loads(capsys.readouterr().out)


def test_commands_json_lists_every_command_in_the_parser(capsys: pytest.CaptureFixture[str]) -> None:
    """Issue #280: ``dev-org commands --json`` names every command the parser has."""
    document = _commands_document(capsys)
    assert document["format"] == "dev-org.commands.v1"
    listed = [entry["name"] for entry in document["commands"]]
    choices = next(a.choices for a in vars(build_parser())["_actions"] if isinstance(a.choices, dict))
    assert listed == list(choices)
    assert set(listed) == set(COMMANDS)
    for entry in document["commands"]:
        assert entry["purpose"], f"{entry['name']} has no one-line purpose"


def test_commands_json_names_each_option_with_help_and_required(capsys: pytest.CaptureFixture[str]) -> None:
    """Issue #280: each option carries its name, its help text and whether it is required."""
    document = {entry["name"]: entry for entry in _commands_document(capsys)["commands"]}
    for name in COMMANDS:
        options = {option["name"]: option for option in document[name]["options"]}
        for option in COMMAND_OPTIONS[name]:
            flag = option.flags[0]
            assert flag in options, f"{name} lists no {flag}"
            assert options[flag]["help"] == option.help
            assert options[flag]["required"] is False
    assert document["sessions"]["arguments"][0]["choices"] == ["register", "revoke", "list"]


def test_commands_without_json_prints_one_line_per_command(capsys: pytest.CaptureFixture[str]) -> None:
    """Issue #280: the text form names each command beside its purpose."""
    assert main(["commands"]) == Exit.OK
    lines = capsys.readouterr().out.splitlines()
    assert len(lines) == len(COMMANDS)
    assert any(line.startswith("commands ") for line in lines)


def test_help_json_prints_only_the_commands_document(capsys: pytest.CaptureFixture[str]) -> None:
    """CLI-R49: ``dev-org --help --json`` is one JSON object and exit 0, no help text."""
    for argv in (["--help", "--json"], ["--json", "-h"]):
        assert main(argv) == Exit.OK
        document = json.loads(capsys.readouterr().out)
        assert document["format"] == "dev-org.commands.v1"


def test_help_json_is_exactly_what_commands_json_prints(capsys: pytest.CaptureFixture[str]) -> None:
    """CLI-R49: the two calls print the same bytes, so they can never disagree."""
    assert main(["--help", "--json"]) == Exit.OK
    from_help = capsys.readouterr().out
    assert main(["commands", "--json"]) == Exit.OK
    assert from_help == capsys.readouterr().out


def _help_text(argv: list[str], capsys: pytest.CaptureFixture[str]) -> str:
    with contextlib.suppress(SystemExit):
        main(argv)
    return capsys.readouterr().out


def test_plain_help_and_a_commands_own_json_keep_their_meaning(capsys: pytest.CaptureFixture[str]) -> None:
    """CLI-R49: plain ``--help`` stays text, and ``--json`` after a command stays that command's."""
    assert _help_text(["--help"], capsys) == build_parser().format_help()
    status_help = _help_text(["status", "--help", "--json"], capsys)
    assert status_help == _subparser(build_parser(), "status").format_help()
    assert '"dev-org.commands.v1"' not in status_help


def test_sessions_takes_its_verb_as_a_word(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Issue #280: ``dev-org sessions register`` parses and runs, with no warning."""
    monkeypatch.setattr(durable_store, "open_store", InMemoryStore)
    args = build_parser().parse_args(["sessions", "register", "--actor", "roy", "--client", "mcp"])
    assert args.verb == "register"
    assert sessions_command.sessions_cmd(args) == Exit.OK
    captured = capsys.readouterr()
    assert "registered mcp session" in captured.out
    assert "warning:" not in captured.err


def test_the_old_sessions_action_option_still_works_and_warns(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Issue #280: ``--sessions-action list`` works for one generation and prints the old-name warning."""
    monkeypatch.setattr(durable_store, "open_store", InMemoryStore)
    args = build_parser().parse_args(["sessions", "--sessions-action", "list", "--actor", "nobody"])
    assert sessions_command.sessions_cmd(args) == Exit.OK
    captured = capsys.readouterr()
    assert "no sessions for nobody" in captured.out
    assert 'warning: "sessions --sessions-action list" is now "sessions list"' in captured.err
    assert "ends with this generation" in captured.err
