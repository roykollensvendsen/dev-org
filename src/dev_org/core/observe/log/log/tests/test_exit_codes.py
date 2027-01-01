"""Every command's exit code means one thing, and its help says so (issue #778, P7, CLI-R6).

0 is done, 1 is refused or failed, 2 is typed wrongly, 3 cannot reach,
4 not allowed and 5 not built yet. A script can act on the code without
reading the text, and ``--help`` of every command names the codes.
"""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from dev_org import cli
from dev_org.core.observe.log.log import LOG_DIR_ENV
from dev_org.entries.cli import cli_shell

FIXTURES = (Path(__file__).resolve().parents[7] / "tests") / "fixtures" / "follow_until"


@pytest.fixture
def stored_log(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """A throwaway log place holding the stored course that fails."""
    place = tmp_path / "log"
    place.mkdir()
    shutil.copy(FIXTURES / "failed.jsonl", place / "events.jsonl")
    monkeypatch.setenv(LOG_DIR_ENV, str(place))
    return place


def test_the_codes_are_fixed_numbers() -> None:
    """The meanings are pinned: a script may rely on the numbers."""
    assert int(cli_shell.Exit.OK) == 0
    assert int(cli_shell.Exit.FAILED) == 1
    assert int(cli_shell.Exit.USAGE) == 2
    assert int(cli_shell.Exit.UNREACHABLE) == 3


@pytest.mark.usefixtures("stored_log", "capsys")
def test_exit_0_when_the_command_did_what_was_asked() -> None:
    """Reading the log is done: exit code 0."""
    assert cli.main(["log", "13", "--json"]) == 0


@pytest.mark.usefixtures("stored_log", "capsys")
def test_exit_1_when_the_command_refused() -> None:
    """Waiting for a merge of an issue that failed is refused: exit code 1."""
    assert cli.main(["follow", "--json", "--until", "merged", "13"]) == 1


@pytest.mark.usefixtures("stored_log", "capsys")
def test_exit_2_when_the_command_was_typed_wrongly() -> None:
    """A time the log cannot read is typed wrongly: exit code 2."""
    assert cli.main(["log", "--since", "not-a-time"]) == 2


@pytest.mark.parametrize("name", cli.COMMANDS)
def test_every_command_help_names_its_exit_codes(name: str, capsys: pytest.CaptureFixture[str]) -> None:
    """``dev-org <command> --help`` says what its exit codes mean."""
    with pytest.raises(SystemExit):
        cli.build_parser().parse_args([name, "--help"])
    text = capsys.readouterr().out
    assert "Exit codes" in text


def test_the_main_help_names_the_exit_codes() -> None:
    """``dev-org --help`` ends with the one line of codes."""
    assert cli.EXIT_CODES_HELP in cli.build_parser().format_help()
