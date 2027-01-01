"""A hub client whose token has passed its end time is refused with exit 4 (CLI-R41, issue #6570).

The hub's socket is served in a short temporary folder. Its ``say`` records
the words it is handed instead of running a delivery, so a test sees exactly
whether anything got past the token check.
"""

from __future__ import annotations

import shutil
import tempfile
import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest

from dev_org import cli
from dev_org.entries.api.rest.service import RestService
from dev_org.entries.api.rest.socket_server import LocalApiServer
from dev_org.foundation.policy.engine import PolicyEngine
from dev_org.foundation.state.store import InMemoryStore
from dev_org.foundation.support import issued_tokens

if TYPE_CHECKING:
    from collections.abc import Iterator

WORDS = "Keep the currency symbol in front of the amount."


class _Said:
    """The hub's own say: it keeps the words it was handed and answers done."""

    def __init__(self) -> None:
        """Nothing handed over yet."""
        self.words: list[tuple[str, str]] = []

    def __call__(self, number: str, text: str, *, dry_run: bool) -> dict[str, Any]:
        """Keep the words and answer with the lines the client prints."""
        del dry_run
        self.words.append((number, text))
        return {"done": True, "lines": [f"said to #{number}"]}


def _hub(folder: Path, said: _Said) -> RestService:
    """The hub's service, checking tokens against the folder's ledger."""
    return RestService(
        store=InMemoryStore(),
        policy=PolicyEngine(version="1.0", rules=[]),
        ledger=folder / "issued-tokens.jsonl",
        say_words=said,
    )


def _token(folder: Path, ttl: timedelta) -> str:
    """A session token whose end time lies ``ttl`` from now."""
    return issued_tokens.issue("session", "client-1", ttl=ttl, path=folder / "issued-tokens.jsonl")


@pytest.fixture
def folder() -> Iterator[Path]:
    """A short folder for the socket and the ledger: socket paths are length-limited."""
    path = Path(tempfile.mkdtemp(prefix="dexp", dir="/tmp"))
    try:
        yield path
    finally:
        shutil.rmtree(path, ignore_errors=True)


@pytest.fixture
def served(folder: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[_Said]:
    """The hub's socket is served, and this process is a client of it with no store address."""
    said = _Said()
    server = LocalApiServer(folder / "api.sock", _hub(folder, said))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    monkeypatch.setenv("DEVORG_STATE_DIR", str(folder))
    for name in ("DEVORG_PG_DSN", "DEVORG_CTRL_TOKEN", "DEVORG_NODE_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    try:
        yield said
    finally:
        server.shutdown()
        server.server_close()


@pytest.mark.parametrize("ended", [False, True], ids=["taken-back", "expired"])
def test_the_hub_refuses_an_expired_token_as_a_taken_back_one(folder: Path, *, ended: bool) -> None:
    """Criterion 1: past its end time a token is refused like a revoked one, and nothing is said."""
    said = _Said()
    token = _token(folder, timedelta(seconds=-1) if ended else timedelta(days=1))
    if not ended:
        issued_tokens.revoke("client-1", path=folder / "issued-tokens.jsonl")

    with pytest.raises(PermissionError, match="expired" if ended else "taken back"):
        _hub(folder, said).say(token, "13", WORDS)

    assert said.words == []


def test_the_ledger_names_the_end_time_a_token_passed(folder: Path) -> None:
    """Criterion 1: the reason says the token has expired, and a token before its end gives none."""
    token = _token(folder, timedelta(hours=1))
    later = datetime.now(UTC) + timedelta(hours=2)

    assert issued_tokens.refusal(token, "session", path=folder / "issued-tokens.jsonl") == ""
    reason = issued_tokens.refusal(token, "session", path=folder / "issued-tokens.jsonl", now=later)
    assert reason.startswith("the token has expired; it ended ")


def test_say_with_an_expired_token_says_so_and_exits_4(
    served: _Said, folder: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Criterion 2: at most three lines, a why: line naming the expiry, exit 4, nothing said."""
    monkeypatch.setenv("DEVORG_SESSION_TOKEN", _token(folder, timedelta(seconds=-1)))

    assert cli.main(["say", "13", WORDS]) == 4

    err = capsys.readouterr().err.strip().splitlines()
    assert len(err) <= 3
    why = [line for line in err if line.strip().startswith("why:")]
    assert len(why) == 1
    assert "the token has expired" in why[0]
    assert served.words == []


def test_say_with_a_token_before_its_end_time_still_sends(
    served: _Said, folder: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Criterion 3: a token with an end time not yet reached sends the words as before."""
    monkeypatch.setenv("DEVORG_SESSION_TOKEN", _token(folder, timedelta(days=30)))

    assert cli.main(["say", "13", WORDS]) == 0

    assert capsys.readouterr().out.splitlines() == ["said to #13"]
    assert served.words == [("13", WORDS)]
