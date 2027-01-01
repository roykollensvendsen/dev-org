"""`dev-org login voice --days <n>`: a voice sign-in that stops working by itself (CLI-R41)."""

from __future__ import annotations

import json
import pathlib
import time
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

import pytest

from dev_org import cli
from dev_org.entries.voice.look import LookService
from dev_org.entries.voice.plugin import VoicePlugin
from dev_org.foundation.support.identity import voice_token, voice_token_valid

if TYPE_CHECKING:
    from collections.abc import Iterator

FIXTURE = pathlib.Path(__file__).resolve().parents[5] / "example" / "shop"


@pytest.fixture
def logins(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> pathlib.Path:
    """The logins record of one test, beside a token file of its own."""
    monkeypatch.setenv("DEVORG_VOICE_TOKEN_FILE", str(tmp_path / "config" / "voice-token"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    return tmp_path / "state" / "dev-org" / "logins.jsonl"


@pytest.fixture
def oslo(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """The operator's clock stands in Oslo, whatever machine runs the test."""
    with monkeypatch.context() as patch:
        patch.setenv("TZ", "Europe/Oslo")
        time.tzset()
        yield
    time.tzset()


def _newest(logins: pathlib.Path) -> dict[str, Any]:
    """The newest line of the logins record."""
    record: dict[str, Any] = json.loads(logins.read_text(encoding="utf-8").splitlines()[-1])
    return record


@pytest.mark.usefixtures("oslo")
def test_days_sets_the_end_and_prints_it_in_local_time_without_the_token(
    logins: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The end is 30 days ahead, shown in the operator's zone; without the option there is none."""
    before = datetime.now(UTC)
    assert cli.main(["login", "voice", "--days", "30"]) == 0
    after = datetime.now(UTC)

    end = datetime.fromisoformat(_newest(logins)["ends_at"])
    assert before + timedelta(days=30) <= end <= after + timedelta(days=30)
    printed = capsys.readouterr()
    shown = end.astimezone().strftime("%d %b %Y %H:%M %Z")
    assert shown.endswith(("CET", "CEST"))
    assert printed.out == f"dev-org login: the voice client is signed in until {shown}.\n"
    token = voice_token()
    assert token
    assert token not in printed.out + printed.err

    assert cli.main(["login", "voice"]) == 0
    assert _newest(logins)["ends_at"] is None
    assert capsys.readouterr().out == "dev-org login: the voice client is signed in.\n"


@pytest.mark.parametrize(
    "arguments",
    [
        *(["--days", days] for days in ("0", "-5", "1.5", "soon", "", "²", "99999999", "9" * 5000)),
        ["--days", "30", "--revoke"],
    ],
    ids=lambda arguments: " ".join(arguments)[:20],
)
def test_wrong_days_are_refused_and_the_token_in_use_stays(
    logins: pathlib.Path, capsys: pytest.CaptureFixture[str], arguments: list[str]
) -> None:
    """Exit code 2, one error on stderr, and neither the token nor its record moves."""
    assert cli.main(["login", "voice"]) == 0
    token, records = voice_token(), logins.read_text(encoding="utf-8")
    capsys.readouterr()

    assert cli.main(["login", "voice", *arguments]) == 2

    printed = capsys.readouterr()
    assert printed.out == ""
    assert printed.err.startswith("error: ")
    assert voice_token() == token
    assert logins.read_text(encoding="utf-8") == records
    assert voice_token_valid() is True


@pytest.mark.usefixtures("logins")
def test_a_voice_tool_answers_not_allowed_once_the_days_have_passed(tmp_path: pathlib.Path) -> None:
    """CLI-R41: signed in through the command, a tool works until the end and is refused after it."""
    assert cli.main(["login", "voice", "--days", "30"]) == 0
    signed_in = datetime.now(UTC)
    clock = [signed_in + timedelta(days=29)]
    plugin = VoicePlugin(
        LookService(fixture_dir=FIXTURE, state_dir=tmp_path / "plugin", simulated=True),
        token_valid=lambda: voice_token_valid(now=clock[0]),
    )
    assert plugin.needs_me()["outcome"] == "ok"

    clock[0] = signed_in + timedelta(days=30, seconds=1)
    refused = plugin.needs_me()
    assert refused["outcome"] == "not_allowed"
    assert refused["reason"] == "no_token"
    assert refused["data"] is None
