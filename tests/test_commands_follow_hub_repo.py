"""Every command reads the hub's own repository, not dev-org's (issue #1357).

A hub serves the one project its settings name in ``[project] repository``
(DEL-R60, ADR-DEV-030). On a test hub, ``dev-org next`` listed dev-org's own
open issues instead of the test project's, because the command had dev-org's
repository written in. ``next``, ``status`` and ``merge`` now take ``--repo``,
else the hub's setting.
"""

from __future__ import annotations

import argparse
from types import SimpleNamespace
from typing import TYPE_CHECKING

import pytest

from dev_org import cli
from dev_org.entries.commands import merge as merge_module
from dev_org.entries.commands import next as next_module
from dev_org.entries.commands import status as status_module
from dev_org.foundation.state.forms import CONFIG_DIR_ENV
from dev_org.service.board.stored_board_wiring import BoardRead
from dev_org.service.loop import loop_control
from dev_org.service.loop.loop_wiring import merge_gateway

if TYPE_CHECKING:
    import pathlib

#: The project the test hub's settings name.
HUB_PROJECT = "someone/testprosjekt"


@pytest.fixture
def boards_read(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """A hub whose settings name ``HUB_PROJECT``; returns each repository whose board is read."""
    config_dir = tmp_path / "config"
    config_dir.mkdir()
    (config_dir / "config.toml").write_text(f'[project]\nrepository = "{HUB_PROJECT}"\n', encoding="utf-8")
    monkeypatch.setenv(CONFIG_DIR_ENV, str(config_dir))
    seen: list[str] = []

    def board(repo: str) -> list[object]:
        seen.append(repo)
        return []

    def next_board(repo: str) -> BoardRead:
        seen.append(repo)
        return BoardRead([])

    monkeypatch.setattr(next_module, "_board", next_board)
    monkeypatch.setattr(next_module, "_store", lambda: SimpleNamespace(all_tasks=list))  # a log that answers
    monkeypatch.setattr(status_module, "_board", board)
    monkeypatch.setattr(status_module, "_store", lambda: None)
    monkeypatch.setattr(loop_control, "STOP_MARKER", SimpleNamespace(exists=lambda: False))
    return seen


def test_next_reads_the_board_of_the_repository_the_hub_settings_name(
    boards_read: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    assert cli.main(["next"]) == 0
    assert boards_read == [HUB_PROJECT]
    assert HUB_PROJECT in capsys.readouterr().out


def test_next_reads_the_repository_given_with_repo_over_the_setting(boards_read: list[str]) -> None:
    assert cli.main(["next", "--repo", "other/project"]) == 0
    assert boards_read == ["other/project"]


def test_status_reads_the_board_of_the_repository_the_hub_settings_name(boards_read: list[str]) -> None:
    assert status_module.read_overview([]).repo == HUB_PROJECT
    assert status_module.needs_you_count() == 0
    assert boards_read == [HUB_PROJECT, HUB_PROJECT]


def test_status_json_reads_the_repository_given_with_repo(boards_read: list[str]) -> None:
    assert cli.main(["status", "--json", "--repo", "other/project"]) == 0
    assert boards_read == ["other/project"]


def test_merge_works_on_the_repository_the_hub_settings_name(
    boards_read: list[str], tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    del boards_read
    adapters: list[str] = []

    def no_adapter(repo: str) -> None:
        adapters.append(repo)

    monkeypatch.setattr(merge_gateway, "merge_adapter", no_adapter)
    monkeypatch.setattr("dev_org.entries.cli.privilege.gate_privileged", lambda _command: None)
    state = str(tmp_path / "merge-state.json")
    assert merge_module.merge(argparse.Namespace(off=True, state=state)) == 0
    assert adapters == [HUB_PROJECT]
