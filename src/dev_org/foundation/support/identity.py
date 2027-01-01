"""Identity verification shared by the REST and MCP entries (specification 3.2).

Every request that crosses a client or service boundary must carry a verified
actor identity. Verification turns verified claims into a
``PrincipalContext``, and grants nothing on its own: a model or subscription
account alone gives that request no access (section 4: "API and MCP must
carry forward a verified PrincipalContext"; "a model or subscription account
does not in itself give dev-org access"). Identification is separate from
authorization; the ``PolicyEngine`` still decides every action.

This module is the shared identity boundary for both inbound protocol entries
(A77). It grew out of the MCP verifier and moved here when the REST entry gave
it a second consumer (ADR-DEV-013, ADR-DEV-014): it is a pure function over
plain claims, so REST and MCP accept exactly the same identity and carry the
same verified context to the same shared use cases.
"""

from __future__ import annotations

import hashlib
import json
import os
import secrets
import stat
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from dev_org.foundation.state import forms
from dev_org.foundation.support import issued_tokens
from dev_org.foundation.support.issued_tokens import OpenTokenFileError

#: The identity kinds dev-org verifies (section 3.2). A model or subscription
#: account is not one of them; it grants nothing by itself.
ActorType = Literal["human", "agent", "integration"]


class IdentityDeniedError(Exception):
    """The presented identity grants nothing (denial by default).

    Missing, expired, or revoked identity, and a bare model/subscription
    account, all raise this. The message is a human-readable reason so the
    refusal is understandable without revealing whether unrelated identities
    exist.
    """


@dataclass(frozen=True)
class PrincipalContext:
    """The verified actor context one request carries (section 3.2).

    The same dataclass is produced for a request no matter whether it arrived
    over REST or MCP, so both entries feed the shared use cases the identical
    verified context (A77).
    """

    actor_id: str
    actor_type: ActorType
    organization_id: str
    project_id: str
    role: str
    session_id: str | None = None

    def in_scope(self, *, organization_id: str, project_id: str) -> bool:
        """Whether the context can act in an organization/project scope."""
        return self.organization_id == organization_id and self.project_id == project_id


def verify_identity(claims: dict[str, Any] | None) -> PrincipalContext:
    """Verify plain claims into a ``PrincipalContext``, or deny.

    Denied (raises ``IdentityDeniedError``) when:

    - the claims are missing entirely;
    - the account is only a model or subscription account (the actor type is
      not a verified human, agent, or integration, or no verified identity is
      presented);
    - the organization, project, or role is not supplied with the identity.

    The verifier establishes *who* is calling, never *what* they may do;
    authorization is the ``PolicyEngine``'s job on every call.
    """
    if not claims:
        msg = "no identity presented; denied by default"
        raise IdentityDeniedError(msg)

    actor_type = claims.get("actor_type")
    if actor_type not in ("human", "agent", "integration"):
        msg = "a model or subscription account alone grants no access"
        raise IdentityDeniedError(msg)

    if claims.get("verified") is not True:
        msg = "identity is not verified; denied by default"
        raise IdentityDeniedError(msg)

    for field in ("actor_id", "organization_id", "project_id", "role"):
        if not claims.get(field):
            msg = f"identity claims must include {field}"
            raise IdentityDeniedError(msg)

    return PrincipalContext(
        actor_id=str(claims["actor_id"]),
        actor_type=actor_type,
        organization_id=str(claims["organization_id"]),
        project_id=str(claims["project_id"]),
        role=str(claims["role"]),
        session_id=str(claims["session_id"]) if claims.get("session_id") else None,
    )


# ---------------------------------------------------------------------------
# The voice client's token (VOICE-R26, VOICE-R27)
# ---------------------------------------------------------------------------

#: The environment variable that names the voice token file instead.
VOICE_TOKEN_ENV = "DEVORG_VOICE_TOKEN_FILE"  # noqa: S105 - an environment name, not a secret
#: The client whose token this module gives and takes back.
VOICE_CLIENT = "voice"


def _config_dir() -> Path:
    """The folder dev-org keeps what the operator gave it in (DEL-R28)."""
    return forms.config_dir()


def _state_dir() -> Path:
    """The folder dev-org keeps what it made in (DEL-R28)."""
    return forms.state_dir()


def voice_token_path(path: str | Path | None = None) -> Path:
    """The file that holds the voice client's token.

    ``dev-org login voice`` writes it; the plug-in reads it. It carries
    nothing else, and only the operator's user can read it.
    """
    if path is not None:
        return Path(path)
    env_path = os.environ.get(VOICE_TOKEN_ENV)
    return Path(env_path) if env_path else _config_dir() / "voice-token"


def _logins_path(path: str | Path | None = None) -> Path:
    """One line per login given or taken back, hashes only (DEL-R28)."""
    return Path(path) if path is not None else _state_dir() / "logins.jsonl"


def _token_hash(token: str) -> str:
    """The hash a logins record keeps instead of the token itself."""
    return hashlib.sha256(token.encode()).hexdigest()


def _utc_text(moment: datetime | None) -> str | None:
    """A moment as the logins record writes it: UTC, ending in ``Z``."""
    return moment.astimezone(UTC).isoformat().replace("+00:00", "Z") if moment else None


def _append_login_record(
    path: Path,
    token_hash: str,
    *,
    given_at: datetime | None = None,
    revoked_at: datetime | None = None,
    ends_at: datetime | None = None,
) -> None:
    """One logins line: the client, its token hash, and the token's times."""
    path.parent.mkdir(parents=True, exist_ok=True)
    record = {
        "client": VOICE_CLIENT,
        "token_hash": token_hash,
        "given_at": _utc_text(given_at),
        "revoked_at": _utc_text(revoked_at),
        "ends_at": _utc_text(ends_at),
    }
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(record) + "\n")


def _login_records(path: Path) -> list[dict[str, Any]]:
    """The logins records for the voice client, oldest first."""
    if not path.exists():
        return []
    records: list[dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        loaded = json.loads(line)
        if isinstance(loaded, dict) and loaded.get("client") == VOICE_CLIENT:
            records.append(loaded)
    return records


def login_voice(
    path: str | Path | None = None,
    *,
    logins_path: str | Path | None = None,
    now: datetime | None = None,
    ends_at: datetime | None = None,
) -> Path:
    """Give the voice client a token (`dev-org login voice`, VOICE-R26).

    The token is written to a file only the operator's user can read
    and is never printed, spoken, logged or handed to a tool; the
    logins record keeps its hash alone. With ``ends_at`` the record
    also says when the token runs out (CLI-R41).
    """
    target = voice_token_path(path)
    token = secrets.token_urlsafe(32)
    issued_tokens.write_private(target, token + "\n")
    _append_login_record(
        _logins_path(logins_path),
        _token_hash(token),
        given_at=now or datetime.now(UTC),
        ends_at=ends_at,
    )
    return target


def revoke_voice(
    path: str | Path | None = None,
    *,
    logins_path: str | Path | None = None,
    now: datetime | None = None,
) -> bool:
    """Take the voice client's token back (`dev-org login voice --revoke`).

    The token file goes, and the logins record says when. Returns
    whether there was a token to take back.
    """
    target = voice_token_path(path)
    records_path = _logins_path(logins_path)
    token_hash = ""
    if target.exists():
        token_hash = _token_hash(target.read_text(encoding="utf-8").strip())
    else:
        for record in reversed(_login_records(records_path)):
            if not record.get("revoked_at"):
                token_hash = str(record.get("token_hash") or "")
                break
    existed = target.exists()
    target.unlink(missing_ok=True)
    _append_login_record(records_path, token_hash, revoked_at=now or datetime.now(UTC))
    return existed


def voice_token(path: str | Path | None = None) -> str | None:
    """The voice client's token, when its file holds one.

    A file others can read is refused with ``OpenTokenFileError``,
    which names the file and the ``chmod 600`` that fixes it.
    """
    target = voice_token_path(path)
    if not target.exists():
        return None
    token = issued_tokens.read_private(target).strip()
    return token or None


def _has_ended(record: dict[str, Any], now: datetime) -> bool:
    """Whether a login's end time has come (CLI-R41).

    A record with no end time never ends. An end time that cannot be
    read, or that names no time zone, counts as ended.
    """
    ends_at = record.get("ends_at")
    if ends_at is None:
        return False
    try:
        end = datetime.fromisoformat(ends_at)
    except TypeError, ValueError:
        return True
    return end.tzinfo is None or now >= end


def _record_accepts(record: dict[str, Any], token: str, now: datetime) -> bool:
    """Whether the newest logins record still stands behind this token."""
    if record.get("revoked_at") or _has_ended(record, now):
        return False
    return record.get("token_hash") == _token_hash(token)


def voice_token_valid(
    path: str | Path | None = None,
    *,
    logins_path: str | Path | None = None,
    now: datetime | None = None,
) -> bool:
    """Whether the voice client holds a token dev-org still accepts.

    The file must exist, hold a token, and be readable by the
    operator's user only. When logins records exist, the newest one
    must not be a revocation, its end time must not have come, and its
    hash must match the file.
    """
    target = voice_token_path(path)
    if not target.exists():
        return False
    if stat.S_IMODE(target.stat().st_mode) & 0o077:
        return False
    token = voice_token(target)
    if token is None:
        return False
    records = _login_records(_logins_path(logins_path))
    if records:
        return _record_accepts(records[-1], token, now or datetime.now(UTC))
    return True


__all__ = [
    "VOICE_CLIENT",
    "VOICE_TOKEN_ENV",
    "ActorType",
    "IdentityDeniedError",
    "OpenTokenFileError",
    "PrincipalContext",
    "login_voice",
    "revoke_voice",
    "verify_identity",
    "voice_token",
    "voice_token_path",
    "voice_token_valid",
]
