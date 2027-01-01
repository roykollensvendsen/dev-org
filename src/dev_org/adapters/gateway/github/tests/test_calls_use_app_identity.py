"""Every gh call the GitHub adapter makes carries the app's token, never the operator's.

BOX-R2 and DEL-R26: dev-org acts on GitHub as its own app, ``dev-org-app[bot]``.
The operator's ``GH_TOKEN`` sits in the environment in each test, to show it is
never the one used. A recording runner stands in for ``gh``, and ``subprocess``
is made to fail, so no real ``gh`` starts and nothing reaches the network (BOX-R7).
"""

from __future__ import annotations

import shutil
import subprocess
from typing import TYPE_CHECKING

import pytest

from dev_org.adapters.gateway.github import GitHubAdapter
from dev_org.adapters.gateway.github.client import NoAppTokenError

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from pathlib import Path

_APP = "ghs_app_installation"
_OPERATOR = "ghp_operator_login"


def _no_process(*_args: object, **_kwargs: object) -> None:
    pytest.fail("a test started a real process")


def _adapter(tmp_path: Path, envs: list[dict[str, str]]) -> GitHubAdapter:
    """An adapter whose gh runner records each call's environment and answers success."""

    def runner(_args: Sequence[str], env: Mapping[str, str]) -> tuple[int, str, str]:
        envs.append(dict(env))
        return 0, "", ""

    return GitHubAdapter(app_id=7, private_key_path=tmp_path / "app.pem", repo="o/r", gh_runner=runner)


@pytest.fixture
def operator_shell(monkeypatch: pytest.MonkeyPatch) -> None:
    """The operator's own tokens in the environment, a gh path, and no real process."""
    monkeypatch.setenv("GH_TOKEN", _OPERATOR)
    monkeypatch.setenv("GITHUB_TOKEN", _OPERATOR)
    monkeypatch.setattr(shutil, "which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(subprocess, "run", _no_process)
    monkeypatch.setattr(subprocess, "Popen", _no_process)


def _deliver(adapter: GitHubAdapter) -> None:
    """One scripted delivery's gh steps: arm, disarm, merge and clean up its branch."""
    adapter.arm_auto_merge(pr="12", actor="dev-org", context={})
    adapter.disarm_auto_merge(pr="12")
    adapter.merge_pr(pr="12")
    adapter.delete_remote_branch("feature")


@pytest.mark.usefixtures("operator_shell")
def test_every_adapter_call_carries_the_app_token(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    envs: list[dict[str, str]] = []
    adapter = _adapter(tmp_path, envs)
    monkeypatch.setattr(adapter, "installation_token", lambda: _APP)
    monkeypatch.setattr(adapter, "_base_sha", lambda base: f"sha-{base}")
    monkeypatch.setattr(adapter, "_keep_branch_head", lambda _branch, prefix: f"{prefix}/feature")

    _deliver(adapter)

    assert len(envs) == 4
    assert all(env["GH_TOKEN"] == _APP for env in envs)
    assert not any(_OPERATOR in env.values() for env in envs)


@pytest.mark.usefixtures("operator_shell")
def test_no_app_token_refuses_instead_of_using_the_operator(tmp_path: Path) -> None:
    envs: list[dict[str, str]] = []
    adapter = _adapter(tmp_path, envs)  # its key file does not exist

    with pytest.raises(NoAppTokenError, match="no GitHub App token"):
        adapter.merge_pr(pr="12")

    assert envs == []
