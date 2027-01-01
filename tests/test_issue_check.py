"""The issue-check command: a write-path gate for the slice grammar (GH-566).

The loop refuses a body that breaks the slice grammar, but nothing validated a
body when it was created or edited. ``issue-check`` is that gate: it reports
the grammar faults with the loop's own words, exits non-zero when the body is
not grammar-valid, and never writes to the board. These tests pin one body
that passes and one that breaks each required section, the CLI surface the
help reads, and that the selection's own behaviour is untouched.
"""

from __future__ import annotations

import argparse

import pytest

from dev_org import cli
from dev_org.entries.cli import cli_shell
from dev_org.entries.cli.command_options import COMMAND_OPTIONS
from dev_org.entries.commands import issue_check
from dev_org.model.board.board import BoardIssue
from dev_org.model.slices.slice_parser import parse_body
from dev_org.service.hosts import board_wiring

VALID = """Part of epic #10
Short name: two-decimal prices

## Why

Prices show in three ways.

## Acceptance criteria

- [ ] Every price has two decimals.
- [ ] A whole amount shows two zeros.

## Expected files

- shop/money.py

## Depends on

- nothing
"""


def _board_body() -> str:
    """The one valid delivery body the board tests read (no epic reference)."""
    return VALID.replace("Part of epic #10\nShort name: two-decimal prices\n\n", "")


def _valid_board_issue() -> BoardIssue:
    """One delivery whose body follows the grammar, on the board the loop reads."""
    return BoardIssue(
        external_id="13",
        title="Prices show two decimals everywhere",
        labels=frozenset({"type:delivery", "prio:2", "ready"}),
        body=_board_body(),
    )


def _args(**overrides: object) -> argparse.Namespace:
    """A namespace the issue-check handler reads, with the default fields."""
    base: dict[str, object] = {
        "repo": "roykollensvendsen/dev-org",
        "path": None,
        "scan_all": False,
        "json": False,
        "issue": None,
    }
    base.update(overrides)
    return argparse.Namespace(**base)


class TestParseBody:
    """The body-only grammar check a ``--file`` body passes through."""

    def test_a_body_that_follows_the_grammar_earns_no_fault(self) -> None:
        assert parse_body(VALID).faults == ()

    def test_a_missing_why_is_reported(self) -> None:
        body = VALID.replace("## Why\n\nPrices show in three ways.\n\n", "")
        assert [fault.code for fault in parse_body(body).faults] == ["no_why"]

    def test_a_missing_criteria_section_is_reported(self) -> None:
        body = "## Why\n\nNeeded.\n\n## Expected files\n\n- shop/money.py\n\n## Depends on\n\n- nothing\n"
        faults = [fault.code for fault in parse_body(body).faults]
        assert "no_criteria" in faults

    def test_a_missing_files_section_is_reported(self) -> None:
        body = (
            "## Why\n\nNeeded.\n\n"
            "## Acceptance criteria\n\n- [ ] One.\n- [ ] Two.\n\n"
            "## Depends on\n\n- nothing\n"
        )
        faults = [fault.code for fault in parse_body(body).faults]
        assert "no_files" in faults

    def test_a_broken_file_line_is_reported(self) -> None:
        body = VALID.replace("- shop/money.py", "a stray sentence, not a path")
        codes = [fault.code for fault in parse_body(body).faults]
        assert "bad_file" in codes

    def test_a_missing_depends_on_list_is_reported(self) -> None:
        body = VALID.split("## Depends on", maxsplit=1)[0].rstrip() + "\n"
        codes = [fault.code for fault in parse_body(body).faults]
        assert "no_depends" in codes

    def test_a_section_standing_twice_is_reported(self) -> None:
        body = VALID + "## Why\n\nDuplicated.\n\n"
        codes = [fault.code for fault in parse_body(body).faults]
        assert "twice" in codes

    def test_a_body_is_never_guessed_on_type_or_priority(self) -> None:
        codes = [fault.code for fault in parse_body(VALID).faults]
        assert "no_type" not in codes
        assert "no_priority" not in codes


class TestCheckFile:
    """``issue-check --file <path>`` judges one body from disk, read-only."""

    def test_a_valid_body_is_accepted(self, tmp_path, capsys) -> None:
        body_file = tmp_path / "body.md"
        body_file.write_text(VALID, encoding="utf-8")
        code = issue_check.issue_check(_args(path=str(body_file)))
        out = capsys.readouterr().out
        assert code == 0
        assert "follows the grammar" in out

    def test_a_broken_body_is_refused_with_the_grammar_words(self, tmp_path, capsys) -> None:
        body_file = tmp_path / "broken.md"
        broken = VALID.replace("## Depends on\n\n- nothing\n", "")
        body_file.write_text(broken, encoding="utf-8")
        code = issue_check.issue_check(_args(path=str(body_file)))
        out = capsys.readouterr().out
        assert code == 1
        assert "breaks the grammar" in out
        assert "no Depends on list" in out

    def test_json_report_is_machine_readable(self, tmp_path, capsys) -> None:
        body_file = tmp_path / "body.md"
        body_file.write_text(VALID, encoding="utf-8")
        code = issue_check.issue_check(_args(path=str(body_file), json=True))
        assert code == 0
        assert '"valid": true' in capsys.readouterr().out


class TestCheckIssue:
    """``issue-check <n>`` judges one open issue with the board's own facts."""

    def test_a_valid_issue_is_reported_as_following_the_grammar(self, monkeypatch, capsys) -> None:
        monkeypatch.setattr(board_wiring, "fetch_open_issues", lambda *_a, **_k: [_valid_board_issue()])
        # The size estimate reads recent issues and pull requests; the grammar
        # verdict is the point here, so the estimate is left out (issue #4809).
        monkeypatch.setattr(issue_check, "_report_size", lambda *_a, **_k: None)
        code = issue_check.issue_check(_args(issue="13"))
        out = capsys.readouterr().out
        assert code == 0
        assert "#13 follows the grammar" in out

    def test_a_broken_issue_reports_every_fault_with_slice_words(self, monkeypatch, capsys) -> None:
        issue_13 = BoardIssue(
            external_id="13",
            title="Prices show two decimals everywhere",
            labels=frozenset({"type:delivery", "prio:2", "ready"}),
            body=_board_body().replace("## Depends on\n\n- nothing\n", ""),
        )
        monkeypatch.setattr(board_wiring, "fetch_open_issues", lambda *_a, **_k: [issue_13])
        # The size estimate reads recent issues and pull requests; the grammar
        # verdict is the point here, so the estimate is left out (issue #4809).
        monkeypatch.setattr(issue_check, "_report_size", lambda *_a, **_k: None)
        code = issue_check.issue_check(_args(issue="13"))
        out = capsys.readouterr().out
        assert code == 1
        assert "#13 breaks the grammar" in out
        assert "no Depends on list" in out

    def test_an_unknown_issue_is_no_such_issue(self, monkeypatch) -> None:
        monkeypatch.setattr(board_wiring, "fetch_open_issues", lambda *_a, **_k: [_valid_board_issue()])
        with pytest.raises(cli_shell.CliError) as refusal:
            issue_check.issue_check(_args(issue="99"))
        assert refusal.value.code == cli_shell.Code.NO_SUCH_ISSUE
        assert "#99" in refusal.value.message


class TestCheckAll:
    """``issue-check --all`` sweeps every open issue, machine-readably."""

    def test_a_single_broken_issue_is_listed_machine_readably(self, monkeypatch, capsys) -> None:
        broken = BoardIssue(
            external_id="17",
            title="x",
            labels=frozenset({"type:delivery", "prio:1", "ready"}),
            body="## Why\n\nNeeded.\n\n## Acceptance criteria\n\n- [ ] One.\n- [ ] Two.\n",
        )
        monkeypatch.setattr(board_wiring, "fetch_open_issues", lambda *_a, **_k: [broken])
        code = issue_check.issue_check(_args(scan_all=True))
        out = capsys.readouterr().out
        assert code == 1
        assert "#17\t" in out
        assert "no Depends on list" in out

    def test_a_clean_board_exits_zero(self, monkeypatch, capsys) -> None:
        monkeypatch.setattr(board_wiring, "fetch_open_issues", lambda *_a, **_k: [_valid_board_issue()])
        code = issue_check.issue_check(_args(scan_all=True))
        out = capsys.readouterr().out
        assert code == 0
        assert "follow the grammar" in out

    def test_json_scan_lists_the_broken_by_number_and_faults(self, monkeypatch, capsys) -> None:
        broken = BoardIssue(
            external_id="17",
            title="x",
            labels=frozenset({"type:delivery", "prio:1", "ready"}),
            body="## Why\n\nNeeded.\n\n## Acceptance criteria\n\n- [ ] One.\n- [ ] Two.\n",
        )
        monkeypatch.setattr(board_wiring, "fetch_open_issues", lambda *_a, **_k: [broken])
        code = issue_check.issue_check(_args(scan_all=True, json=True))
        assert code == 1
        assert '"external_id": "17"' in capsys.readouterr().out


class TestUsageAndRegistration:
    """The command is registered and refuses an ambiguous selection."""

    def test_an_empty_selection_is_a_usage_error(self) -> None:
        with pytest.raises(cli_shell.CliError) as refusal:
            issue_check.issue_check(_args(issue=None, path=None, scan_all=False))
        assert refusal.value.exit == cli_shell.Exit.USAGE

    def test_conflicting_selections_are_a_usage_error(self) -> None:
        with pytest.raises(cli_shell.CliError) as refusal:
            issue_check.issue_check(_args(issue="13", path="body.md"))
        assert refusal.value.exit == cli_shell.Exit.USAGE

    def test_the_issue_number_is_typed_as_13_or_quoted_hash(self, monkeypatch) -> None:
        monkeypatch.setattr(board_wiring, "fetch_open_issues", lambda *_a, **_k: [_valid_board_issue()])
        # The size estimate reads recent issues and pull requests; the grammar
        # verdict is the point here, so the estimate is left out (issue #4809).
        monkeypatch.setattr(issue_check, "_report_size", lambda *_a, **_k: None)
        code = issue_check.issue_check(_args(issue="#13"))
        assert code == 0

    def test_the_command_is_named_in_help_and_takes_its_options(self) -> None:
        sub = _subparser(cli.build_parser(), "issue-check")
        for option in COMMAND_OPTIONS["issue-check"]:
            assert next(iter(option.flags)) in sub.format_help()


def _subparser(parser, name):
    """The subparser argparse built for one command."""
    for action in parser._actions:  # noqa: SLF001 - argparse exposes no public subparser lookup
        if hasattr(action, "choices") and isinstance(action.choices, dict) and name in action.choices:
            return action.choices[name]
    raise AssertionError(name)
