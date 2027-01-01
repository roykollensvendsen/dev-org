"""The loop reads the board with the app's token on a hub with no gh login (issue #1335).

Before, the board read ran plain ``gh``, so a hub that only holds the GitHub
App's key stopped at once with "please run: gh auth login".
"""

from __future__ import annotations

import ast
import json
import stat
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from dev_org.service.hosts import gh_app_run
from dev_org.service.loop import service as cli

if TYPE_CHECKING:
    from collections.abc import Callable

    from dev_org.model.board.board import BoardIssue

SRC = Path(__file__).resolve().parents[1] / "src" / "dev_org"

#: Calls in these files that deliberately run as the operator's own login.
OWN_LOGIN = {
    # doctor checks that *your* account may write to the repository.
    "entries/commands/doctor/checks.py",
}

BOARD = [{"number": 5, "title": "a slice", "labels": [], "body": "## Why\n\nNeeded.\n"}]


def _read_board(repo: str) -> list[BoardIssue]:
    """The loop's own board read, the function behind ``dev-org work`` and ``dev-org next``."""
    read: Callable[[str], list[BoardIssue]] = vars(cli)["_fetch_open_issues"]
    return read(repo)


def _stand_in_gh(folder: Path) -> Path:
    """A ``gh`` that fails as an unlogged gh does unless ``GH_TOKEN`` is set."""
    script = folder / "gh"
    script.write_text(
        "#!/bin/sh\n"
        'if [ -z "$GH_TOKEN" ]; then\n'
        "  echo 'To get started with GitHub CLI, please run: gh auth login' >&2\n"
        "  exit 4\n"
        "fi\n"
        'case "$1 $*" in\n'
        # printf, not echo: dash's echo (CI's /bin/sh) turns the JSON's backslash-n into a newline.
        f"  'issue '*'--state open'*) printf '%s\\n' '{json.dumps(BOARD)}' ;;\n"
        "  *) echo '[]' ;;\n"
        "esac\n"
    )
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    return script


def test_board_read_uses_the_app_token_when_gh_is_not_logged_in(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _stand_in_gh(tmp_path)
    monkeypatch.setenv("PATH", f"{tmp_path}:/usr/bin:/bin")
    monkeypatch.delenv("GH_TOKEN", raising=False)
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    minted: list[str] = []

    def mint(repo: str) -> str:
        minted.append(repo)
        return "app-installation-token"

    monkeypatch.setattr(gh_app_run, "app_token", mint)

    issues = _read_board("owner/project")

    assert [issue.external_id for issue in issues] == ["5"]
    assert "owner/project" in minted


def test_board_read_without_any_token_shows_gh_own_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The stand-in really refuses without a token, so the test above proves something."""
    _stand_in_gh(tmp_path)
    monkeypatch.setenv("PATH", f"{tmp_path}:/usr/bin:/bin")
    monkeypatch.delenv("GH_TOKEN", raising=False)
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    monkeypatch.setattr(gh_app_run, "app_token", lambda _repo: "")

    with pytest.raises(cli.DeliveryError, match="gh auth login"):
        _read_board("owner/project")


def _gh_calls_without_token(source: str, name: str) -> list[str]:
    """Calls whose command list starts with ``gh`` and that bypass ``gh_app_run.run_gh``."""
    found = []
    for node in ast.walk(ast.parse(source)):
        if not (isinstance(node, ast.Call) and node.args and isinstance(node.args[0], ast.List)):
            continue
        first = node.args[0].elts[:1]
        bare = ast.unparse(node.func) != "gh_app_run.run_gh"
        if first and isinstance(first[0], ast.Name) and first[0].id == "gh" and bare:
            found.append(f"{name}:{node.lineno} {ast.unparse(node.func)}")
    return found


def test_loop_and_commands_run_gh_only_through_the_token_helper() -> None:
    files = [SRC / "service" / "loop" / "service.py", *sorted((SRC / "entries" / "commands").glob("*.py"))]
    bare = [
        call
        for path in files
        if str(path.relative_to(SRC)) not in OWN_LOGIN
        for call in _gh_calls_without_token(path.read_text(), str(path.relative_to(SRC)))
    ]
    assert bare == [], f"gh runs without the app token here: {bare}"


def test_the_guard_sees_a_bare_gh_call() -> None:
    sample = "import subprocess\nsubprocess.run([gh, 'issue', 'list'])\n"
    assert _gh_calls_without_token(sample, "sample.py") == ["sample.py:2 subprocess.run"]
