"""The work command starts its loop the same way after the split into steps (issue #2910).

Every test here runs the real command; only the board, the disk and the loop's own run are stand-ins.
"""

from __future__ import annotations

import argparse
import ast
import inspect
import json
from typing import TYPE_CHECKING

import pytest

from dev_org import service, settings
from dev_org.agents.quality_python import complexity
from dev_org.cli_errors import CliError, Exit
from dev_org.commands import merge_step_wiring, work
from dev_org.core import loop_handover
from dev_org.core.delivery import DeliveryError

if TYPE_CHECKING:
    from pathlib import Path

    from dev_org.core.board_loop import BoardLoop

SETTINGS = '[limits]\nlook_every = "7m"\nrunning_at_once = 5\n'


def _args(**changed: object) -> argparse.Namespace:
    given = {
        "repo": "owner/repo",
        "loop": True,
        "interval": None,
        "max_concurrent": None,
        "max_cycles": 1,
        "dry_run": False,
    }
    return argparse.Namespace(**{**given, **changed})


def _settings(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, text: str) -> None:
    """Give the command a settings file with this text, and leave the disk and the labels alone."""
    file = tmp_path / "config.toml"
    file.write_text(text, encoding="utf-8")
    monkeypatch.setattr(settings, "PROJECT_SETTINGS_FILE", file)
    monkeypatch.setattr(work, "disk_has_room", lambda: True)
    monkeypatch.setattr(service, "_ensure_loop_labels", lambda _repo: None)


def _never_look(_repo: str) -> list[service.BoardIssue]:
    pytest.fail("the command read the board")


@pytest.mark.parametrize(
    ("given", "expected"),
    [
        ({"interval": 0, "max_concurrent": 3}, (0, 3)),
        ({"interval": 12.5}, (12.5, 5)),
        ({"max_concurrent": "4"}, (420, 4)),
        ({}, (420, 5)),
    ],
)
def test_an_argument_wins_and_an_absent_one_takes_the_settings(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    given: dict[str, object],
    expected: tuple[float, int],
) -> None:
    """AC1: the started loop has the interval and the lanes of the arguments, else of the settings."""
    _settings(monkeypatch, tmp_path, SETTINGS)
    started: list[tuple[float, int]] = []

    def note_the_start(args: argparse.Namespace, loop: BoardLoop) -> int:
        started.append((args.interval, loop.max_concurrent))
        return 0

    monkeypatch.setattr(service, "_fetch_open_issues", _never_look)
    monkeypatch.setattr(merge_step_wiring, "step_and_timer", lambda *_: (None, None))
    monkeypatch.setattr(loop_handover, "claim", lambda: None)
    monkeypatch.setattr(work, "_run_loop", note_the_start)

    assert work.work(_args(**given)) == 0
    assert started == [expected]


def test_unreadable_settings_end_the_command_before_the_first_look(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """AC1: exit code 1 and the reason, with the board never read and no loop built."""
    _settings(monkeypatch, tmp_path, "[limits]\nlook_every = =1m\n")
    monkeypatch.setattr(service, "_fetch_open_issues", _never_look)
    monkeypatch.setattr(service, "BoardLoop", lambda **_: pytest.fail("the command built a loop"))

    assert work.work(_args(interval=0, max_concurrent=1)) == 1
    assert str(tmp_path / "config.toml") in capsys.readouterr().out


def test_an_unreadable_board_is_journaled_and_ends_as_unreachable(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """AC2: the failure is on the trace and the command's answer, both naming the next step."""
    _settings(monkeypatch, tmp_path, "")

    def no_answer(_repo: str) -> list[service.BoardIssue]:
        message = "GitHub did not answer"
        raise DeliveryError(message)

    monkeypatch.setattr(service, "_fetch_open_issues", no_answer)

    with pytest.raises(CliError) as ended:
        work.work(_args(loop=False))

    assert ended.value.exit == Exit.UNREACHABLE
    assert (ended.value.message, ended.value.why, ended.value.next) == (
        "the board cannot be read",
        "GitHub did not answer",
        "dev-org status",
    )
    rows = (settings.CONFIG_DIR / "follow.jsonl").read_text(encoding="utf-8").splitlines()
    failures = [row for row in map(json.loads, rows) if row["event_type"] == "loop.failed"]
    assert len(failures) == 1
    payload = failures[0]["payload"]
    assert payload["error"] == "the board cannot be read"
    assert payload["why"] == "GitHub did not answer"
    assert payload["next"] == "dev-org status"


def test_the_work_command_stays_in_small_steps() -> None:
    """AC3: every function is within both limits, counted as ``dev-org quality`` does."""
    source = inspect.getsource(work)
    sizes = {
        node.name: (complexity(node), (node.end_lineno or node.lineno) - node.body[0].lineno + 1)
        for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)
    }
    assert "work" in sizes
    assert {name: size for name, size in sizes.items() if size[0] > 10 or size[1] > 80} == {}
    # No size or complexity limit is switched off: every noqa is a print's.
    assert source.count("noqa") == source.count("# noqa: T201")
