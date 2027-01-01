"""Claim one write for one pass, so two passes never make the same issue (issue #6386).

GitHub lists a new issue only some seconds after it is filed. On 31 December
two merge passes each looked, found no fix issue for PR #6364's red head, and
each filed one (#6378 and #6379). A claim is a file made only if it is not
there yet, so of passes that run together, or back to back before the board
shows the first issue, one wins. A claim older than its hold no longer
counts, so a pass whose write failed does not block the head for ever.
"""

from __future__ import annotations

import hashlib
import os
import uuid
from datetime import datetime, timedelta
from typing import TYPE_CHECKING

from dev_org.foundation.state import forms

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

#: How long a claim holds off another pass: far longer than GitHub takes to list a new issue.
CLAIM_HOLD = timedelta(minutes=30)


def claim_in(folder: Path, hold: timedelta = CLAIM_HOLD) -> Callable[[str, datetime], bool]:
    """A claim kept as one file per key in ``folder``; True for the pass that made the file."""

    def claim(key: str, now: datetime) -> bool:
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"{hashlib.sha256(key.encode()).hexdigest()[:20]}.claim"
        if _make(path, now):
            return True
        if _held(path, now, hold) or not _set_aside(path):
            return False
        return _make(path, now)

    return claim


def _make(path: Path, now: datetime) -> bool:
    """Make the claim file, only if it is not there yet; True when this pass made it."""
    try:
        made = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
    except FileExistsError:
        return False
    with os.fdopen(made, "w", encoding="utf-8") as out:
        out.write(now.isoformat())
    return True


def _set_aside(path: Path) -> bool:
    """Move a lapsed claim out of the way; False when another pass moved it first."""
    lapsed = path.with_name(f"{path.name}.{uuid.uuid4().hex}.lapsed")
    try:
        path.rename(lapsed)
    except FileNotFoundError:
        return False
    lapsed.unlink(missing_ok=True)
    return True


def state_claims(name: str) -> Callable[[str, datetime], bool]:
    """A claim kept in dev-org's own state folder, under one name; the folder is read at each claim."""

    def claim(key: str, now: datetime) -> bool:
        return claim_in(forms.state_dir() / "claims" / name)(key, now)

    return claim


def _held(path: Path, now: datetime, hold: timedelta) -> bool:
    """Whether the claim in ``path`` still holds; one gone does not, one still being written does."""
    try:
        made = datetime.fromisoformat(path.read_text(encoding="utf-8").strip())
    except FileNotFoundError:
        return False
    except OSError, ValueError:
        return True
    return now - made < hold
