"""Issued tokens: identity proven by a token dev-org gave out (CLI-R3, issue #271).

A session, a node, or an operator command proves who it is with a random
token that dev-org issued, never with a typed flag or a variable that is
merely present. Issuing prints the token once and keeps only its hash, with
an expiry time; revoking ends it. A token is accepted only while its hash
matches an issued record that is neither expired nor revoked.

The ledger is one JSON line per issue or revocation in the state folder
(DEL-R28), the same shape the voice client's logins record uses.
"""

from __future__ import annotations

import hashlib
import json
import os
import secrets
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Literal

from dev_org.state import forms

#: What a token proves: a delivery session or a worker node.
TokenKind = Literal["session", "node"]

#: How long an issued token lives unless the caller says otherwise.
DEFAULT_TTL = timedelta(hours=12)

#: The variable an operator command reads its issued token from.
OPERATOR_ENV = "DEVORG_OPERATOR_TOKEN"


def ledger_path(path: str | Path | None = None) -> Path:
    """The file of issued and revoked token hashes."""
    return Path(path) if path is not None else forms.state_dir() / "issued-tokens.jsonl"


def token_hash(token: str) -> str:
    """The hash the ledger keeps instead of the token itself."""
    return hashlib.sha256(token.encode()).hexdigest()


def _stamp(moment: datetime) -> str:
    return moment.astimezone(UTC).isoformat()


def _append(path: Path, record: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(record) + "\n")
    path.chmod(0o600)


def _records(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    return [row for row in rows if isinstance(row, dict)]


def issue(
    kind: TokenKind,
    subject: str,
    *,
    actor_id: str = "",
    ttl: timedelta = DEFAULT_TTL,
    path: str | Path | None = None,
) -> str:
    """Issue a random token for ``subject``; return it once, keep only its hash."""
    token = secrets.token_urlsafe(32)
    moment = datetime.now(UTC)
    _append(
        ledger_path(path),
        {
            "kind": kind,
            "subject": subject,
            "actor_id": actor_id,
            "token_hash": token_hash(token),
            "expires_at": _stamp(moment + ttl),
        },
    )
    return token


def revoke(subject: str, *, path: str | Path | None = None, now: datetime | None = None) -> None:
    """End every token issued for ``subject``."""
    _append(ledger_path(path), {"revoked_subject": subject, "revoked_at": _stamp(now or datetime.now(UTC))})


def lookup(
    token: str | None,
    kind: TokenKind,
    *,
    path: str | Path | None = None,
    now: datetime | None = None,
) -> dict[str, Any] | None:
    """The issued record ``token`` matches, or None when it is wrong, expired or revoked."""
    if not token:
        return None
    rows = _records(ledger_path(path))
    revoked = {str(row["revoked_subject"]) for row in rows if row.get("revoked_subject")}
    wanted = token_hash(token)
    moment = now or datetime.now(UTC)
    for row in rows:
        if row.get("kind") != kind or row.get("token_hash") != wanted:
            continue
        if str(row.get("subject")) in revoked:
            return None
        if datetime.fromisoformat(str(row["expires_at"])) <= moment:
            return None
        return row
    return None


def valid(token: str | None, kind: TokenKind, *, path: str | Path | None = None) -> bool:
    """Whether ``token`` is an issued, unexpired, unrevoked token of ``kind``."""
    return lookup(token, kind, path=path) is not None


def proves_actor(actor_id: str | None) -> bool:
    """Whether the operator's issued token belongs to the typed ``actor_id``.

    The typed flag names the actor; only an issued session token in
    ``DEVORG_OPERATOR_TOKEN`` whose actor matches proves it.
    """
    record = lookup(os.environ.get(OPERATOR_ENV), "session")
    return bool(actor_id) and record is not None and record.get("actor_id") == actor_id


__all__ = [
    "DEFAULT_TTL",
    "OPERATOR_ENV",
    "TokenKind",
    "issue",
    "ledger_path",
    "lookup",
    "proves_actor",
    "revoke",
    "token_hash",
    "valid",
]
