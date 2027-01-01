"""Reading a test scenario and resetting it happens in small steps, and says the same (issue #2732)."""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from dev_org.adapters.agents.quality_python import PythonAdapter
from dev_org.core.generation.scenarios import scenario as core
from dev_org.entries.commands import scenario as command

if TYPE_CHECKING:
    from collections.abc import Callable

_LIMIT = 10
_FIRST: dict[str, object] = {"key": "first", "title": "First", "body": "Do it.", "outcome": "merged"}
_GOOD: dict[str, object] = {"key": "second", "title": "Second", "body": "Do it.", "outcome": "merged"}

_NOT_A_TABLE = "each [[case]] must be a table"
_NO_KEY = "case ?: key is missing"
_NO_TITLE = "case second: title is missing"
_NO_BODY = "case second: body is missing"
_NO_OUTCOME = "case second: outcome is missing"
_TWICE = "case first: the key is used twice"
_ODD_OUTCOME = "case second: outcome 'lost' is not one of merged, merged-after-retry, refused, split, stopped"
_NO_REASON = "case second: a refused case must name its reason"
_LATER = "case second: the body names third, which is not an earlier case"
_LABELS = "case second: labels must be a list of names"


@pytest.mark.parametrize(
    ("raw", "words"),
    [
        # One fault at a time.
        ("second", _NOT_A_TABLE),
        ({**_GOOD, "key": ""}, _NO_KEY),
        ({**_GOOD, "key": 7}, "case 7: key is missing"),
        ({**_GOOD, "title": ""}, _NO_TITLE),
        ({**_GOOD, "title": 7}, _NO_TITLE),
        ({**_GOOD, "body": ""}, _NO_BODY),
        ({**_GOOD, "outcome": ""}, _NO_OUTCOME),
        ({**_GOOD, "key": "first"}, _TWICE),
        ({**_GOOD, "outcome": "lost"}, _ODD_OUTCOME),
        ({**_GOOD, "outcome": "refused"}, _NO_REASON),
        ({**_GOOD, "body": "After {issue:third}."}, _LATER),
        ({**_GOOD, "body": "After {issue:first} and {issue:third}."}, _LATER),
        (
            {**_GOOD, "body": "After {issue:second}."},
            "case second: the body names second, which is not an earlier case",
        ),
        ({**_GOOD, "labels": "ready"}, _LABELS),
        ({**_GOOD, "labels": ["ready", 7]}, _LABELS),
        # Two faults: the earlier check wins, for each neighbouring pair.
        ({}, _NO_KEY),
        ({**_GOOD, "title": "", "body": ""}, _NO_TITLE),
        ({**_GOOD, "body": "", "outcome": ""}, _NO_BODY),
        ({**_GOOD, "key": "first", "outcome": ""}, "case first: outcome is missing"),
        ({**_GOOD, "key": "first", "outcome": "lost"}, _TWICE),
        ({**_GOOD, "outcome": "lost", "body": "After {issue:third}."}, _ODD_OUTCOME),
        ({**_GOOD, "outcome": "refused", "body": "After {issue:third}."}, _NO_REASON),
        ({**_GOOD, "body": "After {issue:third} and {issue:fourth}."}, _LATER),
        ({**_GOOD, "body": "After {issue:third}.", "labels": "ready"}, _LATER),
    ],
)
def test_each_scenario_refusal_keeps_its_words(raw: object, words: str) -> None:
    with pytest.raises(core.ScenarioError) as refused:
        core.parse_scenario({"case": [_FIRST, raw]})
    assert str(refused.value) == words


def test_a_sound_case_keeps_every_field() -> None:
    raw = {
        **_GOOD,
        "body": "After {issue:first}.",
        "outcome": "refused",
        "reason": "too long",
        "labels": ["ready"],
    }
    read = core.parse_scenario({"case": [_FIRST, raw]})
    assert read.cases == (
        core.ScenarioCase("first", "First", "Do it.", (), "merged"),
        core.ScenarioCase("second", "Second", "After {issue:first}.", ("ready",), "refused", "too long"),
    )


_FILE = """
name = "small"

[[case]]
key = "plain"
title = "Plain"
body = "Do it."
labels = ["ready"]
outcome = "merged"

[[case]]
key = "vague"
title = "Vague"
body = "After {issue:plain}."
outcome = "refused"
reason = "no list of files"
"""
_NAME_BOTH = "name the test project and the scenario:"
_OPTIONS = "--repo <owner/name> --file <file>"


class _Board:
    """A test project in memory, holding the given open work and branches."""

    def __init__(self, prs: list[str], issues: list[str], branches: list[str]) -> None:
        self._prs, self._issues, self._branches = prs, issues, branches
        self._next = 10

    def open_pull_requests(self) -> list[str]:
        return list(self._prs)

    def close_pull_request(self, number: str) -> None:
        self._prs.remove(number)

    def open_issues(self) -> list[str]:
        return list(self._issues)

    def close_issue(self, number: str) -> None:
        self._issues.remove(number)

    def branches(self) -> list[str]:
        return list(self._branches)

    def delete_branch(self, name: str) -> None:
        self._branches.remove(name)

    def ensure_label(self, name: str) -> None:
        """Every label exists here."""

    def file_issue(self, *, title: str, body: str, labels: tuple[str, ...]) -> str:
        assert title
        assert body
        assert isinstance(labels, tuple)
        self._next += 1
        return str(self._next)


def _used() -> _Board:
    return _Board(["4", "5"], ["1", "2"], ["main", "devorg/1-a", "devorg/2-b", "solutions/plain"])


def _fresh() -> _Board:
    return _Board([], [], ["main", "solutions/plain"])


def _bare() -> _Board:
    return _Board(["4"], ["1"], ["main"])


_FILED = [
    "  filed issue #11 plain: expect merged",
    "  filed issue #12 vague: expect refused (no list of files)",
]


@pytest.fixture
def _scenario_files(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Work in a folder with one sound scenario file and one without a case."""
    (tmp_path / "good").write_text(_FILE, encoding="utf-8")
    (tmp_path / "empty").write_text("", encoding="utf-8")
    monkeypatch.chdir(tmp_path)


@pytest.mark.usefixtures("_scenario_files")
@pytest.mark.parametrize(
    ("asked", "board", "ended"),
    [
        (("wipe", "o/r", "good"), _used, (2, ["unknown action 'wipe'; the actions are reset and run"])),
        (("wipe", None, None), _used, (2, ["unknown action 'wipe'; the actions are reset and run"])),
        (("reset", None, "good"), _used, (2, [f"{_NAME_BOTH} reset {_OPTIONS}"])),
        (("reset", "o/r", None), _used, (2, [f"{_NAME_BOTH} reset {_OPTIONS}"])),
        ((None, None, None), _used, (2, [f"{_NAME_BOTH} reset {_OPTIONS}"])),
        (("run", "o/r", None), _used, (2, [f"{_NAME_BOTH} run {_OPTIONS}"])),
        (
            ("reset", "o/r", "gone"),
            _used,
            (1, ["cannot read scenario gone: [Errno 2] No such file or directory: 'gone'"]),
        ),
        (("reset", "o/r", "empty"), _used, (1, ["a scenario needs at least one [[case]]"])),
        (
            ("reset", "o/r", "good"),
            _bare,
            (1, ["reset of o/r stopped: nothing was changed; missing prepared branches: solutions/plain"]),
        ),
        (
            (None, "o/r", "good"),
            _used,
            (
                0,
                [
                    "reset o/r to scenario small",
                    "  closed pull requests: 4, 5",
                    "  closed issues: 1, 2",
                    "  deleted branches: devorg/1-a, devorg/2-b",
                    *_FILED,
                ],
            ),
        ),
        (
            ("reset", "o/r", "good"),
            _fresh,
            (
                0,
                [
                    "reset o/r to scenario small",
                    "  closed pull requests: none",
                    "  closed issues: none",
                    "  deleted branches: none",
                    *_FILED,
                ],
            ),
        ),
    ],
)
def test_the_scenario_command_prints_the_same(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    asked: tuple[str | None, str | None, str | None],
    board: Callable[[], _Board],
    ended: tuple[int, list[str]],
) -> None:
    action, repo, file = asked
    code, lines = ended
    monkeypatch.setattr(command, "BOARD_FACTORY", lambda _repo: board())
    args = argparse.Namespace(action=action, scenario_repo=repo, file=file)
    assert command.scenario(args) == code
    assert capsys.readouterr().out == "dev-org scenario: " + "\n".join(lines) + "\n"


def test_no_scenario_function_is_over_ten() -> None:
    steps: dict[str, int] = {}
    for module in (core, command):
        path = Path(str(module.__file__))
        assert "noqa" not in path.read_text(encoding="utf-8"), path
        functions = PythonAdapter().read(path.parents[2], path).functions or ()
        steps |= {f"{path.parent.name}::{function.name}": function.complexity or 0 for function in functions}
    assert {"scenarios::_parse_case", "scenario::scenario"} <= steps.keys()
    assert {name: count for name, count in steps.items() if count > _LIMIT} == {}
