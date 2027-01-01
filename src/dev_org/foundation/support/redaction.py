"""Redaction: hide secrets in what an engine session said before it is shown.

Two gates share one marker, ``[REDACTED]``. :func:`redact` masks a nested
value: whatever sits under a secret key, and secret shapes inside its text.
:func:`redact_strict` masks one text for the transcript command (CLI-R23),
and also hides connection strings and environment values.

The module knows nothing of sessions or stores; the readers call it.
"""

from __future__ import annotations

import re
from urllib.parse import unquote

#: What a redacted value is replaced by; a reader never sees the raw secret.
_REDACTED = "[REDACTED]"

#: Dict keys whose value is a secret and is never shown in a transcript.
_SENSITIVE_KEYS = frozenset(
    {
        "api_key",
        "apikey",
        "access_token",
        "client_secret",
        "credential",
        "credentials",
        "token",
        "refresh_token",
        "session_key",
        "password",
        "passwd",
        "secret",
        "cookie",
        "authorization",
        "private_key",
        "auth",
    }
)

#: Secret shapes embedded in free text, masked before a transcript is shown.
_SECRET_IN_TEXT = (
    re.compile(r"(?i)\b(authorization|bearer)\s+[A-Za-z0-9._\-]+"),
    re.compile(r"(?i)\b(api[_-]?key|token|secret|password|passwd)\s*=\s*['\"]?[A-Za-z0-9._\-/+]+"),
    re.compile(r"(?i)\bsk-[A-Za-z0-9_\-]{16,}\b"),
    re.compile(r"openai-[A-Za-z0-9_\-]+"),
)

#: Shapes masked whole by both readers: a token or a connection string
#: that is the secret itself.
_MASK_WHOLE = (
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{16,}\b"),
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{16,}\b"),
    re.compile(r"(?i)\b(?:postgres(?:ql)?|mysql|mariadb|mongodb(?:\+srv)?|rediss?|amqps?)://\S+"),
    re.compile(r"\b[a-z][a-z0-9+.-]*://[^\s/:@]+:[^\s/:@]+@[^\s]+"),
)

#: Shapes whose name survives and whose value is masked by the strict
#: reader: a key-ish name with its value, and an environment assignment
#: whose value is never shown (CLI-R23).
_MASK_VALUE: tuple[tuple[re.Pattern[str], str], ...] = (
    (
        re.compile(
            r"(?i)\b(password|passwd|secret|token|api[_-]?key|access[_-]?key|secret[_-]?key"
            r"|private[_-]?key|client[_-]?secret|credential)(\s*[:=]\s*)['\"]?[A-Za-z0-9._\-/+]+"
        ),
        r"\1\2" + _REDACTED,
    ),
    (re.compile(r"(?<![A-Za-z0-9_])([A-Z][A-Z0-9_]{1,})=[^\s]*"), r"\1=" + _REDACTED),
)


#: Where a connection string keeps its password: the value of its password
#: key (bare or quoted), and the part between the colon and the at sign of a
#: URI's user. Group 2 is the password.
_DSN_PASSWORD = (
    re.compile(r"(?i)(\bpassword\s*=\s*)('(?:[^'\\]|\\.)*'|[^\s'\"]+)"),
    re.compile(r"(://[^\s/:@]*:)([^\s/@]+)(?=@)"),
)


def hide_password(text: str, dsn: str = "") -> str:
    """``text`` with a connection string's password masked (LOG-R30).

    The password ``dsn`` holds is masked wherever ``text`` repeats it, and so
    is any password key or URI password in ``text`` itself. The host,
    port, database and user stay, so the reader still sees what was refused.
    """
    masked = text
    for secret in _passwords(dsn):
        masked = masked.replace(secret, _REDACTED)
    for pattern in _DSN_PASSWORD:
        masked = pattern.sub(r"\1" + _REDACTED, masked)
    return masked


def _passwords(dsn: str) -> list[str]:
    """Every spelling of the password ``dsn`` holds, longest first."""
    found = {match.group(2) for pattern in _DSN_PASSWORD for match in pattern.finditer(dsn)}
    spellings = found | {secret.strip("'") for secret in found} | {unquote(secret) for secret in found}
    return sorted((secret for secret in spellings if secret), key=len, reverse=True)


def redact(value: object) -> object:
    """Return a copy with any secret value or embedded secret removed.

    A dict key whose name is sensitive is replaced wholesale by
    ``[REDACTED]``; a string is scanned for secret shapes and each is masked;
    lists are redacted elementwise; other values pass through untouched. The
    result is what a transcript reader may show — never the raw secret.
    """
    if isinstance(value, dict):
        return {k: (_REDACTED if _is_sensitive(k) else redact(v)) for k, v in value.items()}
    if isinstance(value, list):
        return [redact(item) for item in value]
    if isinstance(value, str):
        return _redact_text(value)
    return value


def _is_sensitive(key: object) -> bool:
    """Whether a dict key names a value that must never be shown."""
    return isinstance(key, str) and key.lower() in _SENSITIVE_KEYS


def _redact_text(text: str) -> str:
    """Mask every secret shape embedded in a piece of text.

    A token or connection string is a secret wherever it sits, so the log
    store masks it too before a record is written (LOG-R31).
    """
    masked = text
    for pattern in (*_SECRET_IN_TEXT, *_MASK_WHOLE):
        masked = pattern.sub(_REDACTED, masked)
    return masked


def redact_strict(text: str) -> str:
    """Mask every secret, connection string and environment value in text.

    The transcript's gate (CLI-R23): whatever a source handed the view,
    nothing that looks like a password, token, key or connection string,
    and nothing that is the value of an environment variable, reaches the
    page; ``[REDACTED]`` stands in its place. The name of an environment
    assignment survives; its value does not.
    """
    masked = _redact_text(text)
    for pattern, replacement in _MASK_VALUE:
        masked = pattern.sub(replacement, masked)
    return masked


__all__ = ["hide_password", "redact", "redact_strict"]
