"""A delivery pushes with the app's token and never waits on a prompt (issue #1359).

The stand-in remote is a git wrapper first on ``PATH``: it refuses a push that
carries no GitHub header, as GitHub refuses an unauthenticated push, and
records whether git would have been allowed to prompt for a username.
"""

from __future__ import annotations

import base64
import os
import shutil
import stat
import subprocess
from operator import methodcaller
from typing import TYPE_CHECKING

import pytest

from dev_org.core.board.loop.board_loop import TRANSIENT_FAILURE_REASONS
from dev_org.core.delivery.steps.delivery import DeliveryError, DeliveryRunner, git_auth
from dev_org.service.hosts import gh_app_run

if TYPE_CHECKING:
    import pathlib

MINTED = "ghs_stand_in_token_1359"

WRAPPER = """#!/usr/bin/env bash
printf '%s\\n' "$*" >> "{log}"
if [ "$1" = "push" ]; then
  printf 'prompt=%s\\n' "$GIT_TERMINAL_PROMPT" >> "{log}"
  found=""
  for i in $(seq 0 $(( ${{GIT_CONFIG_COUNT:-0}} - 1 ))); do
    key="GIT_CONFIG_KEY_$i"; value="GIT_CONFIG_VALUE_$i"
    if [ "${{!key}}" = "http.https://github.com/.extraheader" ]; then found="${{!value}}"; fi
  done
  if [ -z "$found" ]; then
    echo "fatal: could not read Username for 'https://github.com': terminal prompts disabled" >&2
    exit 128
  fi
  printf 'header=%s\\n' "$found" >> "{log}"
fi
exec "{real}" "$@"
"""


class _Gateway:
    def __init__(self, token: str) -> None:
        self.token = token

    def git_token(self) -> str:
        return self.token


@pytest.fixture
def stand_in(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> pathlib.Path:
    """A work clone of a bare origin, with the refusing git wrapper first on PATH."""
    real = shutil.which("git")
    assert real is not None
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    log = tmp_path / "git.log"
    wrapper = bin_dir / "git"
    wrapper.write_text(WRAPPER.format(log=log, real=real))
    wrapper.chmod(wrapper.stat().st_mode | stat.S_IEXEC)
    origin, work = tmp_path / "origin.git", tmp_path / "work"
    env = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t"}
    env["GIT_COMMITTER_EMAIL"] = "t@t"
    for args in (
        ["init", "--bare", "-q", str(origin)],
        ["init", "-q", "-b", "main", str(work)],
        ["-C", str(work), "remote", "add", "origin", str(origin)],
        ["-C", str(work), "commit", "-q", "--allow-empty", "-m", "start"],
    ):
        subprocess.run([real, *args], check=True, env=env)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    return work


def _runner(work: pathlib.Path, token: str) -> DeliveryRunner:
    return DeliveryRunner(
        workspace=work,
        gateway=_Gateway(token),  # type: ignore[arg-type]
        engine=object(),  # type: ignore[arg-type]
        scratch_root=work.parent / "scratch",
    )


def test_push_carries_the_app_token_never_in_config_or_command(stand_in: pathlib.Path) -> None:
    """The push reaches the remote with the token as a header, and nowhere it could be logged or kept."""
    methodcaller("_git_at", stand_in, "push", "origin", "main")(_runner(stand_in, MINTED))
    log = (stand_in.parent / "git.log").read_text()
    expected = base64.b64encode(f"x-access-token:{MINTED}".encode()).decode()
    assert f"header=Authorization: Basic {expected}" in log
    assert "prompt=0" in log
    pushed = [line for line in log.splitlines() if line.startswith("push")]
    assert pushed == ["push origin main"]
    assert MINTED not in (stand_in / ".git" / "config").read_text()
    assert expected not in (stand_in / ".git" / "config").read_text()


def test_push_without_a_token_fails_at_once_with_a_clear_reason(stand_in: pathlib.Path) -> None:
    """With no token the push fails without a prompt, names why, and carries the retry reason."""
    with pytest.raises(DeliveryError) as raised:
        methodcaller("_git_at", stand_in, "push", "origin", "main")(_runner(stand_in, ""))
    assert "terminal prompts disabled" in str(raised.value)
    assert "could not mint the GitHub App's installation token" in str(raised.value)
    assert raised.value.reason == git_auth.PUSH_FAILED
    assert "prompt=0" in (stand_in.parent / "git.log").read_text()


def test_failed_push_is_a_reason_the_loop_retries() -> None:
    """A failed push frees the issue for a retry rather than waiting for a pull request."""
    assert git_auth.PUSH_FAILED in TRANSIENT_FAILURE_REASONS


def test_only_remote_commands_carry_the_token_and_every_call_has_prompts_off() -> None:
    """A local command never gets the header; an existing GIT_CONFIG entry is kept."""
    local = git_auth.git_env(["status"], _Gateway(MINTED), environ={})
    assert local == {"GIT_TERMINAL_PROMPT": "0"}
    remote = git_auth.git_env(["fetch", "origin"], _Gateway(MINTED), environ={"GIT_CONFIG_COUNT": "1"})
    assert remote["GIT_CONFIG_KEY_1"] == git_auth.HEADER_KEY
    assert remote["GIT_CONFIG_COUNT"] == "2"
    assert git_auth.git_env(["push"], object(), environ={}) == {"GIT_TERMINAL_PROMPT": "0"}


def test_git_token_prefers_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    """A token already in the environment wins, as for gh; otherwise the app's token is asked."""
    monkeypatch.setenv("GH_TOKEN", "from-env")
    assert gh_app_run.git_token("o/r") == "from-env"
    monkeypatch.delenv("GH_TOKEN")
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    monkeypatch.setattr(gh_app_run, "app_token", lambda repo: f"app-{repo}")
    assert gh_app_run.git_token("o/r") == "app-o/r"
