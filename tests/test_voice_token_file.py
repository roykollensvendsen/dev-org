"""The voice token file is readable only by the operator (VOICE-R26, issue #6468).

`dev-org login voice` writes the token into dev-org's configuration folder
with mode 0600, and the voice client refuses a token file that others can
read, naming the file and the ``chmod 600`` that fixes it.
"""

from __future__ import annotations

import stat
from typing import TYPE_CHECKING

import pytest

from dev_org import cli
from dev_org.entries.voice import plugin
from dev_org.foundation.state import forms
from dev_org.foundation.support.identity import voice_token
from dev_org.foundation.support.issued_tokens import OpenTokenFileError

if TYPE_CHECKING:
    import pathlib


def _temporary_home(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A home of its own, with nothing pointing the folders elsewhere."""
    for name in ("DEVORG_VOICE_TOKEN_FILE", "DEVORG_CONFIG_DIR", "XDG_CONFIG_HOME", "XDG_STATE_HOME"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))


def _signed_in(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> pathlib.Path:
    """Run `dev-org login voice` in a temporary home; return the token file."""
    _temporary_home(tmp_path, monkeypatch)
    assert cli.main(["login", "voice"]) == 0
    return forms.config_dir() / "voice-token"


def test_login_voice_writes_an_owner_only_file_in_the_config_folder(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The token file lies under the configuration folder, with mode 0600."""
    token_file = _signed_in(tmp_path, monkeypatch)
    assert token_file.is_relative_to(tmp_path / "home")
    assert stat.S_IMODE(token_file.stat().st_mode) == 0o600
    assert voice_token() is not None


def test_login_voice_tightens_a_token_file_left_open(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Signing in again over a file others can read leaves it at 0600."""
    token_file = _signed_in(tmp_path, monkeypatch)
    token_file.chmod(0o644)
    assert cli.main(["login", "voice"]) == 0
    assert stat.S_IMODE(token_file.stat().st_mode) == 0o600


def test_the_voice_client_refuses_a_token_file_others_can_read(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Reading an open file raises an error naming the file and `chmod 600`."""
    token_file = _signed_in(tmp_path, monkeypatch)
    token_file.chmod(0o644)
    with pytest.raises(OpenTokenFileError) as refused:
        voice_token()
    assert str(token_file) in str(refused.value)
    assert f"chmod 600 {token_file}" in str(refused.value)


def test_the_voice_plugin_will_not_start_on_an_open_token_file(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The plug-in stops before serving, and says which file and which command."""
    token_file = _signed_in(tmp_path, monkeypatch)
    token_file.chmod(0o640)
    with pytest.raises(SystemExit) as stopped:
        plugin.main(["--voice-token-file", str(token_file)])
    assert str(token_file) in str(stopped.value.code)
    assert "chmod 600" in str(stopped.value.code)
