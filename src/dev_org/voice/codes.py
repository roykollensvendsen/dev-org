"""One-time codes behind a spoken yes (VOICE-R18).

A steer tool works in two steps (VOICE-R16, VOICE-R17). Step one changes
nothing and hands back a code that is never spoken; step two calls the
same tool with only that code, after a clear yes. This module owns the
code itself: 24 characters from ``a-z`` and ``0-9``, valid for 120
seconds, working once, for one question.

The plug-in keeps at most one open code. The same call again returns
the same code with the time left; a step one that asks something else
cancels the open code. A used code is remembered as used and an
expired one as expired, so each can be named; a cancelled code, one
never given, and one lost when the plug-in restarted are all simply
unknown. Nothing here is kept on disk: a code does not survive the
process that gave it (VOICE-E27).
"""

from __future__ import annotations

import secrets
import string
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal

#: The characters a code is made from: lower-case letters and digits.
CODE_ALPHABET = string.ascii_lowercase + string.digits
#: How long a code is made of.
CODE_LENGTH = 24
#: How long a code stays open, in seconds (VOICE-R18).
CODE_TTL_SECONDS = 120
#: How long a code stays open.
CODE_TTL = timedelta(seconds=CODE_TTL_SECONDS)

#: What a redemption attempt found, in the words of the refusal table.
RedeemStatus = Literal["open", "used", "expired", "unknown"]


@dataclass(frozen=True)
class OpenCode:
    """One open question and the yes that may carry it out."""

    code: str
    tool: str
    action: str
    issue: int | None
    text: str | None
    issued_at: datetime
    expires_at: datetime

    @property
    def fingerprint(self) -> tuple[str, str, int | None, str | None]:
        """What makes two step-one calls the same call again."""
        return (self.tool, self.action, self.issue, self.text)

    def remaining(self, now: datetime) -> int:
        """The whole seconds left before this code runs out at ``now``."""
        return max(0, int((self.expires_at - now).total_seconds()))


@dataclass(frozen=True)
class RedeemResult:
    """What one step-two attempt made of a code."""

    status: RedeemStatus
    opened: OpenCode | None = None


class CodeStore:
    """At most one open code, and the memory of what became of the rest."""

    def __init__(self) -> None:
        """Start with no open code and no memory of any code."""
        self._open: OpenCode | None = None
        self._used: set[str] = set()
        self._expired: set[str] = set()
        self._cancelled: set[str] = set()

    @property
    def open_code(self) -> OpenCode | None:
        """The one open code, when there is one."""
        return self._open

    def _new_code(self) -> str:
        """A fresh code that is not open, used, expired or cancelled."""
        taken = self._used | self._expired | self._cancelled
        if self._open is not None:
            taken.add(self._open.code)
        while True:
            candidate = "".join(secrets.choice(CODE_ALPHABET) for _ in range(CODE_LENGTH))
            if candidate not in taken:
                return candidate

    def issue(
        self,
        *,
        tool: str,
        action: str,
        issue: int | None,
        text: str | None,
        now: datetime,
    ) -> tuple[OpenCode, int]:
        """The open code for this call, and its seconds left.

        The same call again returns the same code with the time left.
        A different call cancels the open code before its own is given.
        """
        fingerprint = (tool, action, issue, text)
        if self._open is not None:
            if self._open.fingerprint == fingerprint and now < self._open.expires_at:
                return self._open, self._open.remaining(now)
            if now >= self._open.expires_at:
                self._expired.add(self._open.code)
            else:
                self._cancelled.add(self._open.code)
            self._open = None
        self._open = OpenCode(
            code=self._new_code(),
            tool=tool,
            action=action,
            issue=issue,
            text=text,
            issued_at=now,
            expires_at=now + CODE_TTL,
        )
        return self._open, CODE_TTL_SECONDS

    def redeem(self, code: str | None, *, tool: str, now: datetime) -> RedeemResult:
        """Spend a code at ``now`` on ``tool``, or say what became of it.

        A code works once, for the tool that gave it. Given to another
        tool it is not that tool's question, so it stays open and
        answers as unknown here.
        """
        if not code:
            return RedeemResult("unknown")
        opened = self._open
        if opened is not None and code == opened.code and tool == opened.tool:
            self._open = None
            if now >= opened.expires_at:
                self._expired.add(code)
                return RedeemResult("expired")
            self._used.add(code)
            return RedeemResult("open", opened)
        if code in self._used:
            return RedeemResult("used")
        if code in self._expired:
            return RedeemResult("expired")
        return RedeemResult("unknown")


__all__ = [
    "CODE_ALPHABET",
    "CODE_LENGTH",
    "CODE_TTL",
    "CODE_TTL_SECONDS",
    "CodeStore",
    "OpenCode",
    "RedeemResult",
    "RedeemStatus",
]
