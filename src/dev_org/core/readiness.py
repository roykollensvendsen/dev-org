"""The delivery's readiness gates and ``delivery.refused`` (DEL-R33, DEL-R34, DEL-R39).

Before every attempt the loop makes two sets of checks (DEL-R33): the hub's
checks (those of ``dev-org doctor``, without calling the model) and the issue's
checks (a slice marked ready, its text trusted, nothing it depends on open, no
overlap, not in flight, and a free place). A failed check gives
``delivery.refused`` with no engine session. ``dev-org start`` with a failed
hub check starts no loop and exits 1.

DEL-R39 guards whose text reaches the engine: an issue's body and its comments
reach the engine only when ``ready`` was set by the operator (or by dev-org for
an approved split) and nobody but them has edited the body since; otherwise the
delivery is refused with the reason ``untrusted_text`` before any engine runs,
and comments by anyone else never reach the engine.

A dry run makes every check a real start makes and gives the same verdict,
reason and exit code — only the words differ (``would be refused``) and
nothing is written (DEL-R34). This module owns the *decision*; the log writer
and the command render it (``core.log`` and the delivery entry).
"""

from __future__ import annotations

from dataclasses import dataclass

#: The refusal reasons this page's table names (DEL-E1 / the "reasons" table).
#: The guard of this slice covers the trust ones and ``not_ready``; the other
#: reasons belong to the slices that own them.
REASON_UNTRUSTED_TEXT = "untrusted_text"
REASON_NOT_READY = "not_ready"
REASON_NOT_SET_UP = "not_set_up"

#: The identities whose ``ready`` and body edits are trusted for the engine
#: (DEL-R39, BOARD-R13). ``dev-org`` may approve a split the operator approved;
#: anything else is a stranger's words.
TRUSTED_BY = frozenset({"operator", "dev-org"})


@dataclass(frozen=True)
class IssueTrust:
    """The trust facts about one issue that decide DEL-R39.

    ``ready_by`` is the identity that added the ``ready`` label; ``editors`` is
    every identity that edited the body, newest last. The engine's text is
    trusted only when ``ready_by`` is in :data:`TRUSTED_BY` and every editor
    since is too.
    """

    ready_by: str | None = None
    editors: tuple[str, ...] = ()


@dataclass(frozen=True)
class Refusal:
    """One refusal: its reason, and the plain why for a view to print."""

    reason: str
    why: str


def text_trust(trust: IssueTrust | None) -> Refusal | None:
    """The DEL-R39 refusal when the issue's text must not reach the engine.

    ``trust`` carries who set ``ready`` and who edited the body. A caller that
    passes no trust facts cannot confirm the author, so the text is refused as
    ``untrusted_text`` — the safe answer when the source is unknown (a stranger's
    words must never steer the engine, DEL-R39). None means the text is trusted.
    """
    if trust is None:
        return Refusal(
            REASON_UNTRUSTED_TEXT,
            "ready was not set by the operator or dev-org, or someone else "
            "edited the body since; the issue's text must not reach the engine",
        )
    if trust.ready_by is None or trust.ready_by not in TRUSTED_BY:
        return Refusal(
            REASON_UNTRUSTED_TEXT,
            f"ready was set by {trust.ready_by or 'someone'}, not by the operator or dev-org",
        )
    for editor in trust.editors:
        if editor not in TRUSTED_BY:
            return Refusal(
                REASON_UNTRUSTED_TEXT,
                f"someone besides the operator or dev-org edited the body ({editor})",
            )
    return None


def ready_gate(*, ready: bool, trust: IssueTrust | None) -> Refusal | None:
    """The issue's first two gates together: marked ready, and text trusted.

    An issue that is not a slice marked ready is refused as ``not_ready``; text
    that cannot be trusted is refused as ``untrusted_text`` (DEL-R33, DEL-R39).
    None means both hold.
    """
    if not ready:
        return Refusal(REASON_NOT_READY, "the issue is not a slice marked ready")
    return text_trust(trust)


def dry_run_words(reason: str) -> str:
    """The refusal line's dry-run wording: ``would be refused`` truth (DEL-R34).

    A dry run gives the same reason and exit code as the real start; only the
    frame differs. The caller prefixes the issue number.
    """
    return f"would be refused: {reason}"
