"""What the sweep over every open issue prints, and how it ends (issue #2963)."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from dev_org import cli
from dev_org.adapters.agents.quality_python import complexity
from dev_org.core.delivery.steps.delivery import DeliveryError
from dev_org.entries.commands import issue_check
from dev_org.model.board.board import BoardIssue
from dev_org.service.hosts import board_wiring

_GOOD_BODY = """## Why

Prices show in three ways.

## Acceptance criteria

- [ ] Every price has two decimals.
- [ ] A whole amount shows two zeros.

## Expected files

- shop/money.py

## Depends on

- nothing
"""
_NO_DEPENDS = _GOOD_BODY.replace("## Depends on\n\n- nothing\n", "")
_NO_WHY_OR_DEPENDS = _NO_DEPENDS.replace("## Why\n\nPrices show in three ways.\n\n", "")

_UNREADABLE = """error: the board cannot be read
  why:  gh is not signed in
  next: install gh and authenticate, or read the board with --repo local:<dir>
"""


def _issue(number: str, body: str = _GOOD_BODY) -> BoardIssue:
    """One open issue with every label the grammar asks for."""
    labels = frozenset({"type:delivery", "prio:2", "ready"})
    return BoardIssue(external_id=number, title=f"Prices {number}", labels=labels, body=body)


_BOARDS: dict[str, list[BoardIssue]] = {
    "no issues": [],
    "one good": [_issue("13")],
    "several good": [_issue("13"), _issue("14")],
    "one broken": [_issue("17", _NO_DEPENDS)],
    "good and broken": [_issue("17", _NO_DEPENDS), _issue("13"), _issue("15", _NO_WHY_OR_DEPENDS)],
}


def _sweep(
    board: list[BoardIssue], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], *flags: str
) -> tuple[int, str, str]:
    """The exit code, output and error text of the real command over one board."""
    monkeypatch.setattr(board_wiring, "fetch_open_issues", lambda *_a, **_k: board)
    code = cli.main(["issue-check", "--all", *flags])
    printed = capsys.readouterr()
    return code, printed.out, printed.err


@pytest.mark.parametrize(
    ("name", "code", "lines"),
    [
        ("no issues", 0, ["dev-org issue-check: all 0 open issues follow the grammar"]),
        ("one good", 0, ["dev-org issue-check: all 1 open issue follow the grammar"]),
        ("several good", 0, ["dev-org issue-check: all 2 open issues follow the grammar"]),
        (
            "one broken",
            1,
            ["#17\tno Depends on list", "dev-org issue-check: 1 of 1 open issues break the grammar"],
        ),
        (
            "good and broken",
            1,
            [
                "#17\tno Depends on list",
                "#15\tdoes not say why; no Depends on list",
                "dev-org issue-check: 2 of 3 open issues break the grammar",
            ],
        ),
    ],
)
def test_the_sweep_prints_the_same_text(
    name: str,
    code: int,
    lines: list[str],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Broken issues come one to a line in board order, then one closing line."""
    text = "".join(f"{line}\n" for line in lines)

    assert _sweep(_BOARDS[name], monkeypatch, capsys) == (code, text, "")


_JSON: dict[str, tuple[int, str]] = {
    "no issues": (0, '{"scanned": 0, "broken": []}\n'),
    "one good": (0, '{"scanned": 1, "broken": []}\n'),
    "several good": (0, '{"scanned": 2, "broken": []}\n'),
    "one broken": (
        1,
        '{"scanned": 1, "broken": [{"external_id": "17", "faults": ["no Depends on list"]}]}\n',
    ),
    "good and broken": (
        1,
        (
            '{"scanned": 3, "broken": [{"external_id": "17", "faults": ["no Depends on list"]}, '
            '{"external_id": "15", "faults": ["does not say why", "no Depends on list"]}]}\n'
        ),
    ),
}


def test_the_sweep_gives_the_same_json_and_error(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The JSON is one line per sweep; an unreadable board ends both forms with one error."""
    for name, (code, text) in _JSON.items():
        assert _sweep(_BOARDS[name], monkeypatch, capsys, "--json") == (code, text, ""), name

    def unreadable(*_args: object, **_kwargs: object) -> list[BoardIssue]:
        message = "gh is not signed in"
        raise DeliveryError(message)

    monkeypatch.setattr(board_wiring, "fetch_open_issues", unreadable)
    for flags in ([], ["--json"]):
        assert cli.main(["issue-check", "--all", *flags]) == 3
        printed = capsys.readouterr()
        assert (printed.out, printed.err) == ("", _UNREADABLE)


def test_no_function_of_the_issue_check_is_over_complexity_ten() -> None:
    """Each function is measured the way the quality report measures it."""
    source = Path(issue_check.__file__).read_text(encoding="utf-8")
    functions = [node for node in ast.walk(ast.parse(source)) if isinstance(node, ast.FunctionDef)]
    measured = {node.name: complexity(node) for node in functions}

    assert "_check_all" in measured
    assert {name: value for name, value in measured.items() if value > 10} == {}
    assert "noqa" not in source
