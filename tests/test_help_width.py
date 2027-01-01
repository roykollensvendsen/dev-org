"""Every ``--help`` fits 80 columns.

Issue #5453: the test walks the command table of CLI-R30, so a new command or
a new option is measured the day it lands, without anyone adding it here. The
order of the parts of CLI-R29 is checked in ``tests/test_help_order.py``.
"""

from __future__ import annotations

import contextlib
import functools
from typing import TYPE_CHECKING

from dev_org.cli import COMMANDS, build_parser
from dev_org.entries.cli.cli_shell import HELP_WIDTH
from dev_org.entries.cli.command_options import COMMAND_OPTIONS

if TYPE_CHECKING:
    import argparse

    import pytest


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
