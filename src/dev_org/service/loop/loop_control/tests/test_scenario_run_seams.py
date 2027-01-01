"""The scripted loop takes the loop's parts from its caller (issue #5089)."""

from __future__ import annotations

import ast
import pathlib
import types
from typing import TYPE_CHECKING, cast

from dev_org.entries.commands import scenario as scenario_cmd
from dev_org.entries.commands.scenario import scenario_run
from dev_org.entries.commands.work import loop_once
from dev_org.service.loop.loop_control import start as loop_start

if TYPE_CHECKING:
    import argparse
    from collections.abc import Callable

    import pytest

    from dev_org.service.loop.loop_control.start import AttemptParts

    Parts = tuple[AttemptParts, Callable[[], str | None], Callable[..., int]]


def test_a_look_drives_the_loop_with_the_parts_it_was_handed(monkeypatch: pytest.MonkeyPatch) -> None:
    """One look hands the fake parts to the loop's one look, and nothing real runs."""
    parts = (object(), lambda: None, lambda *_args: 0)
    seen: list[tuple[object, ...]] = []

    def start_once(args: argparse.Namespace, *handed: object) -> int:
        seen.append((args.once, args.dry_run, *handed))
        return 0

    monkeypatch.setattr(loop_start, "start_once", start_once)
    scenario_run.ScriptedLoop(lambda: cast("Parts", parts), pause=0.0).look()
    assert seen == [(True, False, *parts)]


def test_the_scenario_run_command_imports_no_other_command() -> None:
    """The run command no longer reaches the loop's parts through a sibling command."""
    tree = ast.parse(pathlib.Path(scenario_run.__file__).read_text(encoding="utf-8"))
    imported = [node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)]
    assert [module for module in imported if module and module.startswith("dev_org.entries.commands")] == []


def test_the_scenario_command_hands_the_real_parts_to_the_run(monkeypatch: pytest.MonkeyPatch) -> None:
    """``dev-org scenario run`` passes the loop's own parts to the run it starts."""
    handed: list[object] = []

    def run_command(*args: object) -> int:
        handed.append(args[-1])
        return 0

    monkeypatch.setattr(scenario_run, "run_command", run_command)
    args = types.SimpleNamespace(action="run", scenario_repo="me/test", file="s.toml")
    assert scenario_cmd.scenario(args) == 0  # type: ignore[arg-type]
    assert handed == [loop_once.once_seams]
