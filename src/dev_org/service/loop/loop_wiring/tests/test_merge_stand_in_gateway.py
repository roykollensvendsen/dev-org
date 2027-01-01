"""The merge command runs on a stand-in gateway the wiring hands it (issue #3566).

The command takes its gateway from the loop wiring, never builds one, so a
test can hand in a stand-in there and the whole pass runs with no GitHub call.
"""

from __future__ import annotations

import argparse
from typing import TYPE_CHECKING, Any

from test_cli_merge_paths import FakeAdapter, _pr

from dev_org.core.merge.gate import merge_pass
from dev_org.entries.commands import merge as merge_command
from dev_org.service.loop import service
from dev_org.service.loop.loop_wiring import merge_gateway

if TYPE_CHECKING:
    import pathlib

    import pytest


class StandInGateway:
    """A gateway that records every call and answers from the fake adapter."""

    def __init__(self, adapter: FakeAdapter) -> None:
        self._adapter = adapter
        self.calls: list[str] = []

    def __getattr__(self, name: str) -> Any:
        self.calls.append(name)
        return getattr(self._adapter, name)


def _no_github(**_kw: object) -> None:
    msg = "the merge command must not build the GitHub adapter"
    raise AssertionError(msg)


def test_the_merge_command_arms_through_a_stand_in_gateway_from_the_wiring(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr("dev_org.entries.cli.privilege.gate_privileged", lambda _command: None)
    monkeypatch.setattr(service, "CONFIG_DIR", tmp_path)
    monkeypatch.setattr(merge_pass, "LIKENESS_STATE_PATH", tmp_path / "likeness-state.json")
    monkeypatch.setattr(merge_gateway, "GitHubAdapter", _no_github)
    adapter = FakeAdapter([_pr("5")])
    handed: list[StandInGateway] = []

    def stand_in(given: FakeAdapter, **_kw: object) -> StandInGateway:
        handed.append(StandInGateway(given))
        return handed[-1]

    monkeypatch.setattr(merge_gateway, "merge_adapter", lambda _repo: adapter)
    monkeypatch.setattr(merge_gateway, "merge_gateway", stand_in)
    args = argparse.Namespace(repo="owner/repo", state=tmp_path / "merge-state.json")
    assert merge_command.merge(argparse.Namespace(**vars(args), shadow=0)) == 0
    assert merge_command.merge(args) == 0
    assert "armed auto-merge for PR #5" in capsys.readouterr().out
    assert adapter.armed == ["5"]
    assert handed
    assert any(handed_gateway.calls for handed_gateway in handed)
