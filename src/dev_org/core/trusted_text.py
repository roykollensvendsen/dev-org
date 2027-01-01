"""Refuse a delivery whose ``ready`` label a stranger added (DEL-R39, issue #6594).

The repository is public and the engine acts as the operator's user, so an
issue's text may reach the engine only when the operator, or dev-org carrying
out a split the operator approved, added ``ready``. The board's pick already
holds such an issue; this rule is the delivery's own last check, asked again
right before the engine runs, so a delivery started by hand or on a stale
read is refused too.

The rule knows only a login, never how it was read: the caller passes a
function that names who last added ``ready``, or ``None`` when that could
not be read (ADR-DEV-012).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.core.board_holds import DEVORG_LOGINS
from dev_org.core.delivery_error import DeliveryRefusedError
from dev_org.core.labels import READY_LABEL

if TYPE_CHECKING:
    from collections.abc import Callable

#: The reason code of a delivery refused because its text is not trusted.
UNTRUSTED_TEXT = "untrusted_text"

#: The refusal's ``why:`` when GitHub did not say who added ``ready``.
UNREADABLE_WHY = "the author of the ready label could not be read"


def trusted_login(login: str, *, owner: str) -> bool:
    """Whether a login is the operator or dev-org itself; an unknown login ("") is not."""
    return bool(login) and (login == owner or login in DEVORG_LOGINS)


def untrusted_why(author: str | None, *, owner: str) -> str | None:
    """Why the ``ready`` label is not trusted, or ``None`` when the operator or dev-org added it."""
    if author is None:
        return UNREADABLE_WHY
    if trusted_login(author, owner=owner):
        return None
    return f"the ready label was last added by {author or 'a deleted account'}, not by {owner} or dev-org"


def refuse_untrusted_ready(
    issue: dict[str, object],
    external_id: str,
    *,
    ready_author: Callable[[str], str | None] | None,
    owner: str | None,
) -> None:
    """Raise a refusal coded ``untrusted_text`` when a stranger's ``ready`` would start the engine.

    A board without a reader (a local folder, a test) and an issue without
    ``ready`` (the operator's own ``dev-org deliver``) are left as before.
    """
    labels = issue.get("labels")
    if ready_author is None or not owner or not isinstance(labels, list) or READY_LABEL not in labels:
        return
    why = untrusted_why(ready_author(external_id), owner=owner)
    if why is None:
        return
    refusal = DeliveryRefusedError(
        error=f"{external_id} was not delivered: {UNTRUSTED_TEXT}",
        why=why,
        next=f"if the text is yours, remove ready and add it again as {owner}",
        external_id=external_id,
    )
    refusal.reason = UNTRUSTED_TEXT
    raise refusal
