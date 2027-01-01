"""Identity is proven by issued tokens, never typed (issue #271, CLI-R3)."""

from __future__ import annotations

import argparse
import json
from datetime import timedelta
from typing import TYPE_CHECKING

from dev_org.entries.cli import durable_store
from dev_org.entries.commands import sessions as sessions_command
from dev_org.foundation.state.store import InMemoryStore
from dev_org.foundation.support import issued_tokens

if TYPE_CHECKING:
    import pytest


def _sessions_args(action: str, **fields: str) -> argparse.Namespace:
    values = {"actor_id": "roy", "client_type": "mcp", "session_id": ""}
    values.update(fields)
    return argparse.Namespace(sessions_action=action, **values)


def test_register_prints_a_token_once_keeps_its_hash_and_revoke_ends_it(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Register issues a random token, stores only its hash and expiry; revoke ends it."""
    monkeypatch.setattr(durable_store, "open_store", InMemoryStore)
    assert sessions_command.sessions_cmd(_sessions_args("register")) == 0
    out = capsys.readouterr().out
    token = out.rsplit(": ", 1)[1].strip()
    session_id = out.split("session ", 1)[1].split()[0]

    ledger = issued_tokens.ledger_path().read_text(encoding="utf-8")
    assert token not in ledger
    record = json.loads(ledger.splitlines()[0])
    assert record["token_hash"] == issued_tokens.token_hash(token)
    assert record["expires_at"]
    assert issued_tokens.valid(token, "session")

    assert sessions_command.sessions_cmd(_sessions_args("revoke", session_id=session_id)) == 0
    assert not issued_tokens.valid(token, "session")


def test_an_expired_or_wrong_token_is_refused() -> None:
    """An expired token, or one that was never issued, is refused."""
    expired = issued_tokens.issue("session", "ses-old", ttl=timedelta(seconds=-1))
    assert not issued_tokens.valid(expired, "session")
    assert not issued_tokens.valid("typed-by-hand", "session")
    node = issued_tokens.issue("node", "node-1")
    assert not issued_tokens.valid(node, "session")
    assert issued_tokens.valid(node, "node")
