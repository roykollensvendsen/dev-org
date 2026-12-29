"""Every ``--help`` fits 80 columns and keeps the parts of CLI-R29 in order.

Issue #5453: the test walks the command table of CLI-R30, so a new command or
a new option is measured the day it lands, without anyone adding it here.
"""

from __future__ import annotations

import contextlib
import functools
from typing import TYPE_CHECKING

from dev_org.cli import COMMANDS, build_parser
from dev_org.cli_shell import HELP_WIDTH
from dev_org.command_options import COMMAND_OPTIONS

if TYPE_CHECKING:
    import argparse

    import pytest

#: The written parts of a help page, in the order CLI-R29 gives them.
_PARTS = ("usage:", "Examples", "Options", "Exit codes", "See also")


@functools.cache
def _parser() -> argparse.ArgumentParser:
    """One parser for every page: the width is read when a page is printed."""
    return build_parser()


def _page(name: str, capsys: pytest.CaptureFixture[str]) -> str:
    """What ``dev-org <name> --help`` prints."""
    with contextlib.suppress(SystemExit):
        _parser().parse_args([name, "--help"])
    return capsys.readouterr().out


def _too_wide(name: str, page: str) -> list[str]:
    """One finding per line of ``page`` wider than 80 columns."""
    return [
        f"dev-org {name} --help, {len(line)} columns: {line}"
        for line in page.splitlines()
        if len(line) > HELP_WIDTH
    ]


def _part_lines(page: str) -> list[str]:
    """The parts of ``page`` that open a line, in the order they stand."""
    found = [next((part for part in _PARTS if line.startswith(part)), "") for line in page.splitlines()]
    return [part for part in found if part]


def _order_fault(page: str) -> str | None:
    """Why ``page`` breaks CLI-R29, or ``None`` when its parts are in order."""
    parts = _part_lines(page)
    if "Exit codes" not in parts:
        return "it has no exit-code part"
    ranks = [_PARTS.index(part) for part in parts]
    if ranks != sorted(ranks) or parts[0] != "usage:":
        return f"its parts stand as {parts}"
    return None


def test_no_help_line_is_wider_than_80_columns(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """CLI-R14: each command of the table prints its help, options included, within 80."""
    monkeypatch.setenv("COLUMNS", str(HELP_WIDTH))
    findings: list[str] = []
    for name in COMMANDS:
        page = _page(name, capsys)
        findings += [
            f"dev-org {name} --help omits {o.flags[0]}"
            for o in COMMAND_OPTIONS[name]
            if o.flags[0] not in page
        ]
        findings += _too_wide(name, page)
    assert not findings, "\n".join(findings)


def test_a_wide_terminal_still_gets_help_within_80_columns(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """CLI-R14: the width is never more than 80, even on a 200-column terminal."""
    monkeypatch.setenv("COLUMNS", "200")
    findings: list[str] = []
    for name in COMMANDS:
        findings += _too_wide(name, _page(name, capsys))
    assert not findings, "\n".join(findings)


def test_every_help_has_its_exit_codes_and_its_parts_in_order(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """CLI-R29: usage, examples, options, exit codes, see also; exit codes always."""
    monkeypatch.setenv("COLUMNS", str(HELP_WIDTH))
    faults = {name: _order_fault(_page(name, capsys)) for name in COMMANDS}
    broken = [f"dev-org {name} --help: {fault}" for name, fault in faults.items() if fault]
    assert not broken, "\n".join(broken)


def test_the_order_check_refuses_a_missing_or_misplaced_part() -> None:
    """CLI-R29: the check itself names a page without exit codes, or out of order."""
    good = "usage: dev-org x\n\nExamples\n  dev-org x\nOptions\nExit codes\n  0 done\nSee also: dev-org y"
    assert _order_fault(good) is None
    assert _order_fault("usage: dev-org x\nExamples\nSee also: dev-org y") == "it has no exit-code part"
    assert _order_fault("usage: dev-org x\nSee also: dev-org y\nExit codes: 0 done") is not None
    assert _order_fault("Examples\nusage: dev-org x\nExit codes: 0 done") is not None
