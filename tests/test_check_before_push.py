"""The checks run on the writer's machine before anything reaches GitHub.

Two local guards mirror CI: the pre-push hook runs the commit checks of the
`commits` job on what a push sends, and the assistant hook refuses a pull
request body of the wrong form before `gh pr create` or `gh pr edit` runs.
"""

from __future__ import annotations

import json
import os
import pathlib
import subprocess
import sys

import pytest

ROOT = pathlib.Path(__file__).parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import pr_body_hook  # noqa: E402 - loaded from scripts/
from test_check_pr_body import GOOD  # noqa: E402

BAD = "## Why\n\nSomething.\n\nCloses #1\n"


def _event(command: str, cwd: pathlib.Path) -> dict[str, object]:
    return {"tool_name": "Bash", "tool_input": {"command": command}, "cwd": str(cwd)}


def test_other_commands_pass_untouched(tmp_path: pathlib.Path) -> None:
    assert pr_body_hook.verdict(_event("git status", tmp_path)) == (0, "")
    assert pr_body_hook.verdict(_event("gh pr view 12", tmp_path)) == (0, "")


def test_a_body_file_in_the_layout_passes(tmp_path: pathlib.Path) -> None:
    (tmp_path / "body.md").write_text(GOOD, encoding="utf-8")
    code, _ = pr_body_hook.verdict(_event("gh pr create --title t --body-file body.md", tmp_path))
    assert code == 0


def test_a_body_file_of_the_wrong_form_is_refused(tmp_path: pathlib.Path) -> None:
    (tmp_path / "body.md").write_text(BAD, encoding="utf-8")
    code, message = pr_body_hook.verdict(_event("gh pr create --title t --body-file body.md", tmp_path))
    assert code == pr_body_hook.REFUSE
    assert "Intent" in message


def test_an_inline_body_is_checked(tmp_path: pathlib.Path) -> None:
    code, _ = pr_body_hook.verdict(_event(f"gh pr edit 5 --body '{BAD}'", tmp_path))
    assert code == pr_body_hook.REFUSE


def test_a_body_built_by_the_shell_is_refused(tmp_path: pathlib.Path) -> None:
    code, message = pr_body_hook.verdict(_event('gh pr create --title t --body "$(cat b.md)"', tmp_path))
    assert code == pr_body_hook.REFUSE
    assert "--body-file" in message


def test_a_new_pull_request_without_a_body_is_refused(tmp_path: pathlib.Path) -> None:
    code, _ = pr_body_hook.verdict(_event("gh pr create --fill", tmp_path))
    assert code == pr_body_hook.REFUSE


def test_an_edit_of_the_title_only_passes(tmp_path: pathlib.Path) -> None:
    assert pr_body_hook.verdict(_event("gh pr edit 5 --title 'New title'", tmp_path))[0] == 0


def test_the_assistant_settings_run_the_hook() -> None:
    settings = json.loads((ROOT / ".claude" / "settings.json").read_text(encoding="utf-8"))
    commands = [h["command"] for entry in settings["hooks"]["PreToolUse"] for h in entry["hooks"]]
    assert any("scripts/pr_body_hook.py" in c for c in commands)


def _git(repo: pathlib.Path, *args: str) -> str:
    env = {
        **os.environ,
        "GIT_AUTHOR_NAME": "t",
        "GIT_AUTHOR_EMAIL": "t@example.com",
        "GIT_COMMITTER_NAME": "t",
        "GIT_COMMITTER_EMAIL": "t@example.com",
    }
    return subprocess.run(
        ["git", *args], cwd=repo, env=env, check=True, capture_output=True, text=True
    ).stdout


def _push(repo: pathlib.Path, base: str, head: str) -> subprocess.CompletedProcess[str]:
    line = f"refs/heads/x {head} refs/heads/x {base}\n"
    return subprocess.run(
        ["sh", str(repo / ".githooks" / "pre-push"), "origin", "url"],
        cwd=repo,
        input=line,
        capture_output=True,
        text=True,
        check=False,
    )


@pytest.fixture
def repo(tmp_path: pathlib.Path) -> pathlib.Path:
    _git(tmp_path, "init", "-q")
    for part in (
        ".githooks/pre-push",
        "scripts/imperative.py",
        "scripts/english.py",
        "scripts/check_commit_provenance.py",
        "scripts/check_pr_body.py",
        "scripts/readable.py",
        "committed.toml",
    ):
        target = tmp_path / part
        target.parent.mkdir(parents=True, exist_ok=True)
        if (ROOT / part).exists():
            target.write_text((ROOT / part).read_text(encoding="utf-8"), encoding="utf-8")
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-q", "-m", "chore: Start")
    return tmp_path


def _commit(repo: pathlib.Path, message: str) -> str:
    (repo / "f.txt").write_text(message, encoding="utf-8")
    _git(repo, "add", "f.txt")
    _git(repo, "commit", "-q", "-m", message)
    return _git(repo, "rev-parse", "HEAD").strip()


def test_pre_push_refuses_a_subject_not_in_the_imperative(repo: pathlib.Path) -> None:
    base = _git(repo, "rev-parse", "HEAD").strip()
    head = _commit(repo, "fix: Added the check")
    assert _push(repo, base, head).returncode == 1


def test_pre_push_only_warns_on_who_made_it(repo: pathlib.Path) -> None:
    base = _git(repo, "rev-parse", "HEAD").strip()
    head = _commit(repo, "fix: Add the check\n\nThe check was missing.")
    result = _push(repo, base, head)
    assert result.returncode == 0
    assert "Engine" in result.stderr
