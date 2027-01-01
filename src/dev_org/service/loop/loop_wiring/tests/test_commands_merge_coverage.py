"""The merge command's waiting outcomes, against a fake GitHub (issue #2460).

``test_cli_merge_paths.py`` pins arming, refusing and not reaching GitHub.
These tests pin what it leaves: the pull requests the command names as
waiting, and the one a protected file keeps for the owner. Only the GitHub
adapter is a fake; no test reaches the network.
"""

from __future__ import annotations

import argparse
from typing import TYPE_CHECKING

import pytest
from test_cli_merge_paths import FakeAdapter, _pr

from dev_org.core.merge.gate import merge_pass
from dev_org.entries.commands import merge as merge_command
from dev_org.service.loop import service
from dev_org.service.loop.loop_wiring import merge_gateway

if TYPE_CHECKING:
    from pathlib import Path


class FilesAdapter(FakeAdapter):
    """A fake GitHub whose pull requests change the files a test names."""

    def __init__(self, prs: list[dict[str, object]], files: list[str]) -> None:
        super().__init__(prs)
        self.files = files

    def pr_files(self, *, pr: str) -> list[str]:
        del pr
        return self.files


@pytest.fixture
def isolated(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Keep the command's state, trace and likeness memory in the test folder."""
    monkeypatch.setattr("dev_org.entries.cli.privilege.gate_privileged", lambda _command: None)
    monkeypatch.setattr(service, "CONFIG_DIR", tmp_path)
    monkeypatch.setattr(merge_pass, "LIKENESS_STATE_PATH", tmp_path / "likeness-state.json")
    return tmp_path


def _pass_with(
    isolated: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], adapter: FakeAdapter
) -> str:
    """End shadow mode, run one live pass on the fake GitHub, and return what it printed."""
    monkeypatch.setattr(merge_gateway, "merge_adapter", lambda _repo: adapter)
    state = isolated / "merge-state.json"
    assert merge_command.merge(argparse.Namespace(repo="owner/repo", state=state, shadow=0)) == 0
    capsys.readouterr()
    assert merge_command.merge(argparse.Namespace(repo="owner/repo", state=state)) == 0
    return capsys.readouterr().out


def test_waiting_a_terminal_view_pr_waits_for_the_likeness_check(
    isolated: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    adapter = FilesAdapter([_pr("9")], ["src/dev_org/entries/tui/screen.py"])
    out = _pass_with(isolated, monkeypatch, capsys, adapter)
    assert "PR #9 waits for the likeness check (src/dev_org/entries/tui/screen.py)" in out
    assert adapter.armed == []


def test_waiting_a_pr_with_running_checks_is_armed_for_github_to_hold(
    isolated: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # Branch protection requires the checks, so arming lets GitHub wait for them.
    adapter = FakeAdapter([_pr("10", checks="pending")])
    out = _pass_with(isolated, monkeypatch, capsys, adapter)
    assert out.startswith("dev-org merge: armed auto-merge for PR #10")
    assert adapter.armed == ["10"]


def test_refused_a_pr_touching_a_protected_file_is_left_for_the_owner(
    isolated: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    adapter = FilesAdapter([_pr("11")], ["dev-org-specification.md"])
    out = _pass_with(isolated, monkeypatch, capsys, adapter)
    assert out.startswith("dev-org merge: no mergeable PR; passed over #11")
    assert adapter.armed == []


@pytest.mark.parametrize(
    ("after", "armed"),
    [("def go(a: str): ...\n", ["12"]), ("def go(a: int): a()\n", [])],
    ids=["type", "code"],
)
def test_a_high_risk_file_waits_for_a_review_only_when_more_than_types_changed(
    isolated: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    after: str,
    armed: list[str],
) -> None:
    """Issue #2975: the command reads what changed in the file before it asks for a review."""
    path = "src/dev_org/core/activation.py"
    adapter = FilesAdapter([_pr("12")], [path])
    texts = {path: ("def go(a: int): ...\n", after)}
    monkeypatch.setattr(adapter, "pr_file_texts", lambda **_asked: texts, raising=False)
    monkeypatch.setattr(adapter, "pr_reviews", lambda **_asked: [])
    _pass_with(isolated, monkeypatch, capsys, adapter)
    assert adapter.armed == armed
