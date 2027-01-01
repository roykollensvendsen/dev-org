"""The local checks never reach the hub's credentials (issue #273)."""

from __future__ import annotations

import json
import operator
from typing import TYPE_CHECKING

from dev_org.core.delivery.steps.delivery.check_env import checks_environment, is_credential
from dev_org.core.delivery.steps.delivery.tests.test_delivery import _make_runner

if TYPE_CHECKING:
    import pathlib

    import pytest

_PROBE = (
    "import json, os, pathlib, sys; "
    "key = pathlib.Path.home() / '.config' / 'dev-org' / 'app-key.pem'; "
    "names = ['GH_TOKEN', 'GITHUB_TOKEN', 'ANTHROPIC_API_KEY', 'DATABASE_URL', 'DEV_ORG_APP_KEY_PATH']; "
    "found = {n: os.environ.get(n) for n in names}; "
    "pathlib.Path(sys.argv[1]).write_text(json.dumps({'key': key.exists(), 'env': found, 'home': str(key)}))"
)


def _hub_with_credentials(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A hub home with a key file in its settings folder, and secrets in its environment."""
    hub_home = tmp_path / "hub-home"
    (hub_home / ".config" / "dev-org").mkdir(parents=True)
    (hub_home / ".config" / "dev-org" / "app-key.pem").write_text("SECRET KEY")
    monkeypatch.setenv("HOME", str(hub_home))
    for name in ("GH_TOKEN", "GITHUB_TOKEN", "ANTHROPIC_API_KEY", "DATABASE_URL", "DEV_ORG_APP_KEY_PATH"):
        monkeypatch.setenv(name, "secret")


def test_engine_written_code_in_the_checks_finds_no_key_file_and_no_credential(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A check that tries to read the hub's key file and its secrets finds neither."""
    _hub_with_credentials(tmp_path, monkeypatch)
    out = tmp_path / "probe.json"
    probe = f'python -c "{_PROBE}" {out}'
    workspace = tmp_path / "repo"
    workspace.mkdir()
    runner, _git = _make_runner(workspace, verify_commands=(probe,))
    active = tmp_path / "branch-tree"
    active.mkdir()
    vars(runner)["_active_worktree"] = active

    result = operator.methodcaller("_verify", branch="devorg/273-x")(runner)

    assert result["results"]
    seen = json.loads(out.read_text())
    assert seen["key"] is False
    assert seen["env"] == dict.fromkeys(seen["env"])
    assert str(tmp_path / "hub-home") not in seen["home"]


def test_the_checks_environment_drops_every_credential_and_keeps_the_rest(tmp_path: pathlib.Path) -> None:
    """Tokens, model keys and the database address go; ordinary settings stay."""
    base = {"PATH": "/bin", "OPENAI_API_KEY": "k", "GH_TOKEN": "t", "DATABASE_URL": "pg://", "HOME": "/h"}

    env = checks_environment(base, sandbox=tmp_path)

    assert env["PATH"] == "/bin"
    assert not [name for name in env if is_credential(name)]
    assert env["HOME"] == str(tmp_path / "home")
