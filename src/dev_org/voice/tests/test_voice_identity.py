"""The voice client's token: given by `dev-org login voice`, taken back by --revoke.

The token lives in a file only the operator's user can read. It is
never printed, spoken, logged or handed to a tool. With no valid
token a tool answers ``not_allowed`` and reads nothing (VOICE-R26,
VOICE-R27, VOICE-E21).
"""

from __future__ import annotations

import hashlib
import json
import pathlib
import stat
from datetime import UTC, datetime, timedelta, timezone
from typing import TYPE_CHECKING

from dev_org import cli
from dev_org.identity import login_voice, revoke_voice, voice_token, voice_token_valid
from dev_org.voice.look import LookService
from dev_org.voice.plugin import VoicePlugin

if TYPE_CHECKING:
    from collections.abc import Callable

    import pytest

FIXTURE = pathlib.Path(__file__).resolve().parents[4] / "example" / "shop"


def token_env(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> tuple[pathlib.Path, pathlib.Path]:
    """A token file and a logins record inside one test folder."""
    token_file = tmp_path / "config" / "voice-token"
    logins = tmp_path / "state" / "dev-org" / "logins.jsonl"
    monkeypatch.setenv("DEVORG_VOICE_TOKEN_FILE", str(token_file))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    return token_file, logins


def test_login_voice_writes_a_token_only_the_operator_can_read(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The file is owner-only, and the record keeps a hash, never the token."""
    token_file, logins = token_env(tmp_path, monkeypatch)
    login_voice()
    assert token_file.exists()
    assert stat.S_IMODE(token_file.stat().st_mode) == 0o600
    token = voice_token()
    assert token
    assert voice_token_valid() is True
    records = [json.loads(line) for line in logins.read_text().splitlines()]
    assert records[-1]["client"] == "voice"
    assert records[-1]["token_hash"] == hashlib.sha256(token.encode()).hexdigest()
    assert token not in logins.read_text()
    assert records[-1]["revoked_at"] is None


def test_login_voice_keeps_the_end_time_in_utc_and_only_the_hash(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An end time given in another zone is recorded in UTC, beside the hash alone."""
    token_file, logins = token_env(tmp_path, monkeypatch)
    login_voice(ends_at=datetime(2027, 1, 15, 13, 0, tzinfo=timezone(timedelta(hours=1))))
    token = token_file.read_text().strip()
    record = json.loads(logins.read_text())
    assert record["ends_at"] == "2027-01-15T12:00:00Z"
    assert record["token_hash"] == hashlib.sha256(token.encode()).hexdigest()
    assert token not in logins.read_text()


def test_revoke_voice_takes_the_token_back(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """After --revoke the file is gone and the newest record says revoked."""
    token_file, logins = token_env(tmp_path, monkeypatch)
    login_voice()
    assert revoke_voice() is True
    assert not token_file.exists()
    assert voice_token_valid() is False
    assert revoke_voice() is False
    records = [json.loads(line) for line in logins.read_text().splitlines()]
    assert records[-1]["revoked_at"] is not None


def test_a_token_file_readable_by_others_is_not_valid(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A token the operator's user does not alone hold is no token."""
    token_file, _logins = token_env(tmp_path, monkeypatch)
    login_voice()
    token_file.chmod(0o644)
    assert voice_token_valid() is False


def test_a_replaced_token_does_not_match_the_login_record(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Swapping the file's contents breaks the hash the record holds."""
    token_file, _logins = token_env(tmp_path, monkeypatch)
    login_voice()
    token_file.write_text("a token nobody was given\n")
    token_file.chmod(0o600)
    assert voice_token_valid() is False


def test_a_token_is_accepted_before_its_end_time_and_refused_from_it(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The end time itself is already too late, and the plug-in then answers as after --revoke."""
    token_env(tmp_path, monkeypatch)
    end = datetime(2027, 1, 15, 12, 0, tzinfo=UTC)
    login_voice(ends_at=end)
    clock = [end - timedelta(seconds=1)]
    plugin = _plugin(tmp_path, token_valid=lambda: voice_token_valid(now=clock[0]))
    assert plugin.needs_me()["outcome"] == "ok"

    refusals = []
    for moment in (end, end + timedelta(days=1)):
        clock[0] = moment
        refusals.append(plugin.needs_me())
    revoke_voice()
    taken_back = plugin.needs_me()
    assert taken_back["reason"] == "no_token"
    assert refusals == [taken_back, taken_back]


def test_the_check_uses_the_real_clock_when_none_is_given(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The running plug-in passes no time, so the check must read the clock itself."""
    token_env(tmp_path, monkeypatch)
    login_voice(ends_at=datetime.now(UTC) + timedelta(hours=1))
    assert voice_token_valid() is True
    login_voice(ends_at=datetime.now(UTC) - timedelta(seconds=1))
    assert voice_token_valid() is False


def test_an_old_record_is_accepted_and_an_unreadable_end_time_refuses(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A record from before end times still works; a broken end time never opens the door."""
    _token_file, logins = token_env(tmp_path, monkeypatch)
    login_voice()
    record = json.loads(logins.read_text())
    del record["ends_at"]
    logins.write_text(json.dumps(record) + "\n")
    assert voice_token_valid() is True

    for broken in ("", "next week", 4102444800, False, "2999-01-01T00:00:00"):
        logins.write_text(json.dumps({**record, "ends_at": broken}) + "\n")
        assert voice_token_valid() is False, broken


def test_the_login_command_signs_in_without_printing_the_token(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """`dev-org login voice` says it signed in, and nothing secret."""
    token_file, _logins = token_env(tmp_path, monkeypatch)
    assert cli.main(["login", "voice"]) == 0
    out = capsys.readouterr().out
    assert out.strip() == "dev-org login: the voice client is signed in."
    token = voice_token(token_file)
    assert token
    assert token not in out
    assert voice_token_valid() is True


def test_the_login_command_revoke_takes_the_token_back(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """`dev-org login voice --revoke` refuses the next call by taking the file."""
    token_file, _logins = token_env(tmp_path, monkeypatch)
    assert cli.main(["login", "voice"]) == 0
    capsys.readouterr()
    assert cli.main(["login", "voice", "--revoke"]) == 0
    out = capsys.readouterr().out
    assert "taken back" in out
    assert not token_file.exists()
    assert voice_token_valid() is False


def test_login_defaults_to_the_voice_client(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """`dev-org login` alone means the one client that is built."""
    token_file, _logins = token_env(tmp_path, monkeypatch)
    assert cli.main(["login"]) == 0
    assert token_file.exists()


def _plugin(tmp_path: pathlib.Path, *, token_valid: bool | Callable[[], bool]) -> VoicePlugin:
    """One plug-in over the reference fixture, with test state."""
    service = LookService(fixture_dir=FIXTURE, state_dir=tmp_path / "state", simulated=True)
    return VoicePlugin(service, token_valid=token_valid)


def test_with_no_token_a_look_tool_answers_not_allowed_and_reads_nothing(
    tmp_path: pathlib.Path,
) -> None:
    """VOICE-E21: no token, no look, and the say names the terminal fix."""
    plugin = _plugin(tmp_path, token_valid=False)
    answer = plugin.needs_me()
    assert answer["outcome"] == "not_allowed"
    assert answer["reason"] == "no_token"
    assert answer["data"] is None
    assert answer["sources"] == {"log": None, "board": None, "engine": None}
    assert answer["say"] == (
        "Simulated: dev-org does not accept this phone now. Nothing was read. "
        "At a terminal on the hub: dev-org login voice."
    )


def test_with_no_token_a_steer_tool_answers_not_allowed_and_reads_nothing(tmp_path: pathlib.Path) -> None:
    """Step one without a token gives no code and changes nothing."""
    plugin = _plugin(tmp_path, token_valid=False)
    answer = plugin.answer(issue=15, text="Use the card provider's own invoice product.")
    assert answer["outcome"] == "not_allowed"
    assert answer["reason"] == "no_token"
    assert answer["data"] is None
    assert "code" not in answer


def test_a_signed_in_voice_client_may_look_and_steer(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The token file `login voice` wrote is the one the plug-in checks."""
    token_file, _logins = token_env(tmp_path, monkeypatch)
    login_voice()
    plugin = _plugin(tmp_path, token_valid=lambda: voice_token_valid(token_file))
    assert plugin.needs_me()["outcome"] == "ok"
    step_one = plugin.answer(issue=15, text="Use the card provider's own invoice product.")
    assert step_one["outcome"] == "needs_yes"
