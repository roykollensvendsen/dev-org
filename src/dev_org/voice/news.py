"""The plug-in's news item: when a need begins, one item, once (VOICE-R23).

New of a need reaches the phone without being asked (OD-VOICE-7). When
something *starts* to need the operator in the records, dev-org hands the
bridge one news item within 60 seconds: it starts ``dev-org needs you:``
and holds at most three sentences, it is said once, in the bridge's own
time, and nothing else is pushed (VOICE-R23).

The bridge itself is the operator's separate program and is out of scope
here. This module owns the dev-org side of that contract: it reads the
records a snapshot holds (the board and the loop, as :mod:`dev_org.voice.look`
lays them out), decides when a need *began* — not one that was already
there — and hands out the one item, remembered so the same beginning is
never told twice.

A need is the same thing ``devorg_needs_me`` reports (VOICE-R15): an issue
carrying ``needs`` (a question, a split or an approval) or the loop
carrying ``needs_operator``. A need counts as *begun* when ``since`` on
the newest need is newer than the point the last hand-over remembered; the
clock is the snapshot's, so "within 60 seconds" is a property of when the
need started, not of page time (VOICE-R23).

The remembered point lives in the state directory as a mark, like the
whats-new mark of :mod:`dev_org.voice.look`; one store keeps it, so a
restart does not re-tell an already-told need (nothing is kept that would
push twice).
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from dev_org.voice.say import issue_phrase, parse_time

if TYPE_CHECKING:
    from pathlib import Path

#: The one news item a new need hands out, and nothing else (VOICE-R23).
NEWS_LEAD = "dev-org needs you:"
#: How many sentences a news item may hold, after its lead (VOICE-R23).
MAX_SENTENCES = 3


def _iso(moment: datetime | None) -> str | None:
    """An ISO 8601 time in UTC, or None."""
    if moment is None:
        return None
    return moment.replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _needs_of(snapshot: dict[str, Any]) -> list[dict[str, Any]]:
    """Everything that waits on the operator, each with a ``since``.

    An issue with a ``needs`` map counts; the loop counts when it carries
    ``needs_operator``. The same order as ``devorg_needs_me`` (VOICE-R15):
    oldest first, a paused loop last. Each item names its ``since`` — the
    moment the need began, or the issue's own ``since`` when the need does
    not carry one.
    """
    items: list[dict[str, Any]] = []
    for issue in snapshot.get("issues") or []:
        if not isinstance(issue, dict) or issue.get("state") == "epic":
            continue
        needs = issue.get("needs")
        if not isinstance(needs, dict) or not needs.get("kind"):
            continue
        items.append(
            {
                "issue": issue.get("issue"),
                "short_name": issue.get("short_name"),
                "title": issue.get("title"),
                "kind": needs.get("kind"),
                "asks": needs.get("asks"),
                "since": needs.get("since") or issue.get("since"),
            }
        )
    loop = snapshot.get("loop") or {}
    if loop.get("needs_operator"):
        items.append(
            {
                "issue": None,
                "short_name": None,
                "title": None,
                "kind": "stopped",
                "asks": loop.get("needs_asks"),
                "since": loop.get("since") or loop.get("at"),
            }
        )
    items.sort(
        key=lambda item: (
            parse_time(item.get("since")) is None,
            str(item.get("since")) if parse_time(item.get("since")) else "",
        )
    )
    return items


def _news_sentences(item: dict[str, Any], snapshot: dict[str, Any]) -> tuple[str, ...]:
    """The sentences of one news item, after the lead (VOICE-E10, VOICE-E19).

    An issue that needs the operator is told with its short name and its
    kind, then how to answer by voice. The loop is told with its cause and
    the one step that would fit (VOICE-E19). Each stays to at most three
    sentences with its lead (VOICE-R23).
    """
    kind = str(item.get("kind") or "")
    if item.get("issue") is not None:
        phrase = issue_phrase(item)
        if kind == "question":
            return (f"{phrase}, has a question.", "You can answer by voice.")
        if kind == "split":
            return (f"{phrase}, is partial and must be split.",)
        if kind == "approval":
            return (f"{phrase}, waits for your approval.",)
        return (f"{phrase}, needs you.",)
    return _loop_pause_sentences(snapshot)


def build_news(item: dict[str, Any], snapshot: dict[str, Any]) -> str:
    """The one news item for a need, starting ``dev-org needs you:``.

    The lead begins the item and the sentences that follow end with a
    period, exactly as the page's examples do (VOICE-E10, VOICE-E19). The
    whole holds at most three sentences after the lead (VOICE-R23).
    """
    return f"{NEWS_LEAD} {' '.join(_news_sentences(item, snapshot))}"


def _loop_pause_sentences(snapshot: dict[str, Any]) -> tuple[str, ...]:
    """The two sentences that tell a paused loop, as VOICE-E19 fixes them.

    The pause is told with its cause, then the one step that would fit. The
    no-credit variant's cause comes from the loop's own ``cause_spoken`` and
    ``cause_detail``, and its step from ``needs_asks``, so the example's own
    words are the item's (VOICE-R23, VOICE-E19).
    """
    loop = snapshot.get("loop") or {}
    cause_spoken = str(loop.get("cause_spoken") or "").strip()
    cause_detail = str(loop.get("cause_detail") or "").strip()
    cause = cause_detail or cause_spoken
    if cause_detail and cause_spoken.endswith("refused"):
        subject = cause_spoken.removesuffix("refused").strip()
        cause = f"{subject} has {cause_detail}"
    asks = str(loop.get("needs_asks") or "").strip()
    step = asks
    if step == "add credit, then start it":
        step = "Add credit, then you can start the loop again by voice"
    first = cause or "the loop is paused"
    cause_sentence = f"{first}."
    step_sentence = f"{step}." if step else ""
    return (
        (f"the loop is paused. {cause_sentence}",)
        if not step
        else (f"the loop is paused. {cause_sentence}", step_sentence)
    )


class NewsStore:
    """The mark of what a hand-over has already told, in the state directory.

    The bridge reads the one news item and the plug-in remembers the point
    to which needs were told, so a need that began is handed out once and
    never pushed again (VOICE-R23). The store lives in the same state
    directory and file shape as the voice mark.
    """

    def __init__(self, state_dir: Path | None, until: datetime | None = None) -> None:
        """Bind the store to its directory and the point needs were told to."""
        self.state_dir = state_dir
        self._memory: dict[str, Any] | None = None
        self.until = until

    def _path(self) -> Path | None:
        """The news mark file, when a state directory was given."""
        return self.state_dir / "voice" / "news.json" if self.state_dir else None

    def load(self) -> dict[str, Any]:
        """The stored mark, or a first mark remembering nothing yet."""
        path = self._path()
        if path is not None and path.exists():
            loaded = json.loads(path.read_text())
            if isinstance(loaded, dict):
                self._memory = loaded
                return loaded
        if self._memory is not None:
            return self._memory
        if self.until is not None:
            return {"until": _iso(self.until), "item": None}
        return {"until": None, "item": None}

    def save(self, mark: dict[str, Any]) -> None:
        """Keep a mark, in memory and in the state directory."""
        self._memory = mark
        path = self._path()
        if path is not None:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(mark, indent=2) + "\n")


def news_item(
    snapshot: dict[str, Any], store: NewsStore, now: datetime | str | None = None
) -> dict[str, Any] | None:
    """The one news item a new need produces, or None when none began.

    A need is new only when its ``since`` is newer than the point the store
    remembers having told; a need that is already told is not pushed again,
    and when nothing began, nothing is handed out (VOICE-R23). The store
    starts from its seed (the point needs were last told), which a fresh
    store without a seed takes to be the newest need already present, so a
    need that was already there before dev-org began is never pushed. On a
    new need the mark moves up to the newest need and the item is returned
    once. The item carries ``text`` (starting ``dev-org needs you:``),
    ``item`` and ``since`` as fields for the bridge and for tests.

    ``now`` is the moment the records were read (the snapshot clock, the
    bridge's own time; VOICE-R23). It only raises the remembered point when
    a need is told, so the 60-second bound is where the need began.
    """
    mark = store.load()
    remembered = parse_time(mark.get("until"))
    read_at = parse_time(now) if not isinstance(now, datetime) else now
    needs = _needs_of(snapshot)
    if not needs:
        store.save({"until": mark.get("until"), "item": None})
        return None
    newest = max(needs, key=lambda item: parse_time(item.get("since")) or datetime.min.replace(tzinfo=UTC))
    newest_at = parse_time(newest.get("since"))
    base = remembered if remembered is not None else (newest_at or read_at)
    if newest_at is None or base is None or newest_at <= base:
        store.save({"until": _iso(newest_at or base), "item": None})
        return None
    text = build_news(newest, snapshot)
    store.save({"until": _iso(newest_at), "item": text})
    return {
        "text": text,
        "item": newest,
        "issue": newest.get("issue"),
        "kind": newest.get("kind"),
        "since": _iso(newest_at),
    }


__all__ = [
    "MAX_SENTENCES",
    "NEWS_LEAD",
    "NewsStore",
    "build_news",
    "news_item",
]
