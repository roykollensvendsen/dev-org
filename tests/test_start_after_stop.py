"""A paused loop can always be started again (issue #3547).

``dev-org start`` checks the hub as the loop does before an attempt, so a
hub the loop delivers on is a hub ``start`` starts; when it does refuse,
the run state stays as it was and one line names the way to start anyway.
"""

from __future__ import annotations

import argparse
import json
from dataclasses import replace
from typing import TYPE_CHECKING

from dev_org import cli
from dev_org.foundation.state import forms
from dev_org.model.machines import hub_checks
from dev_org.service.hosts import hub_facts
from dev_org.service.loop import loop_control

if TYPE_CHECKING:
    import pathlib

    import pytest

#: A hub set up like the owner's: no check command in the hub settings,
#: so the loop finds it in the project, as its attempt does.
_LIKE_THIS_HUB = hub_checks.HubFacts(
    git_installed=True,
    app_id_set=True,
    pem_present=True,
    keys_file="/cfg/keys.env",
    pem_file="/cfg/dev-org-app.pem",
    model="",
    key_name=None,
    key_reason=None,
    checks_command="",
    settings_file="/cfg/config.toml",
)


def _state_here(monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path) -> pathlib.Path:
    """Keep the run state and the stop marker in ``tmp_path``."""
    monkeypatch.setattr(forms, "state_dir", lambda: tmp_path)
    monkeypatch.setattr(loop_control, "STOP_MARKER", tmp_path / "loop-stop")
    return tmp_path / "loop-state.json"


def _stored_state(path: pathlib.Path) -> str:
    return str(json.loads(path.read_text(encoding="utf-8"))["state"])


def test_start_asks_the_same_checks_as_the_loop_attempt() -> None:
    journal: list[dict[str, object]] = []
    assert hub_facts.refused_attempt("GH-1", journal.append, _LIKE_THIS_HUB, needs_model=False) is None
    assert hub_checks.first_missing_for_the_loop(_LIKE_THIS_HUB) is None
    no_identity = replace(_LIKE_THIS_HUB, app_id_set=False)
    refused = hub_facts.refused_attempt("GH-1", journal.append, no_identity, needs_model=False)
    missing = hub_checks.first_missing_for_the_loop(no_identity)
    assert refused is not None
    assert missing is not None
    assert refused.refusal.why == hub_checks.refusal_reason(missing)


def test_stop_then_start_on_a_hub_like_this_one_ends_running(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    state_file = _state_here(monkeypatch, tmp_path)
    monkeypatch.setattr(hub_facts, "read", lambda: _LIKE_THIS_HUB)
    assert loop_control.stop_loop(argparse.Namespace()) == 0
    assert _stored_state(state_file) == "stopped"
    assert loop_control.start_loop(argparse.Namespace()) == 0
    assert _stored_state(state_file) == "running"
    assert capsys.readouterr().out.splitlines()[-1] == "dev-org start: the loop is running"


def test_a_refused_start_leaves_the_loop_stopped_and_names_the_way_to_start_anyway(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    state_file = _state_here(monkeypatch, tmp_path)
    monkeypatch.setattr(hub_facts, "read", lambda: replace(_LIKE_THIS_HUB, git_installed=False))
    loop_control.stop_loop(argparse.Namespace())
    capsys.readouterr()
    assert loop_control.start_loop(argparse.Namespace()) == 1
    assert _stored_state(state_file) == "stopped"
    out = capsys.readouterr().out
    assert out.count("\n") == 1
    assert out.startswith("dev-org start: the hub lacks git: git is not installed")
    assert out.rstrip().endswith(f"; the loop stays stopped; to start it anyway: {loop_control.START_ANYWAY}")
    assert cli.main(loop_control.START_ANYWAY.split()[1:]) == 0
    assert _stored_state(state_file) == "running"
