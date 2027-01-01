"""The words lane: one lead session, its address, and the operator's words.

What needs thought goes, in the operator's own words, to the session that
leads dev-org (VOICE-R2, VOICE-E9). Under the default of OD-VOICE-5,
dev-org starts one lead session of a kind the bridge can reach and gives
the bridge its address; the bridge carries the operator's words to it, and
its reply comes back as news.

This module owns the dev-org side of that contract, and is placed in the
core because it is a lifecycle and policy service (ADR-DEV-011): it names
the lead, records its address for the bridge, decides which words go to it
and which never are passed on, and turns its reply into a news item. It
knows only the contract of how a live session is reached — a sink handed
in by the caller — never the concrete engine (ADR-DEV-012). The bridge
itself, playing the words and holding the address, is the operator's
separate program and is out of scope here.

VOICE-R2 fixes what is never passed on: a request to approve a merge or a
split, to merge, close or delete, or to stop one delivery. For those the
assistant answers by calling ``devorg_needs_me`` with the issue instead.
Everything else that addresses dev-org is carried word for word after
"From the operator, by voice:", with only the words that address dev-org
left out.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, Protocol

if TYPE_CHECKING:
    from pathlib import Path

#: The words that open every carried word, kept unchanged (VOICE-R2, VOICE-E9).
FROM_OPERATOR = "From the operator, by voice:"

#: The one lead kind the bridge can reach (OD-VOICE-5): an opencode engine
#: session, reachable by its session id over opencode's own HTTP surface.
LEAD_KIND = "opencode"


def _iso(moment: datetime | None) -> str | None:
    """An ISO 8601 time in UTC, or None."""
    if moment is None:
        return None
    aware = moment if moment.tzinfo is not None else moment.replace(tzinfo=UTC)
    return aware.replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _now_utc() -> datetime:
    """The moment a start without a set clock is read, in UTC."""
    return datetime.now(UTC)


class WordsSink(Protocol):
    """The surface a word is delivered through to a live session.

    Matches the engine's delivery contract the bridge already relies on,
    so carrying the operator's words to the lead is the caller's choice of
    engine, and the core names none (ADR-DEV-012).
    """

    def deliver_words(self, *, address: str, text: str) -> str:
        """Deliver one word to the lead at ``address``; return the message id."""


@dataclass(frozen=True)
class LeadSession:
    """One lead session, of a kind the bridge can reach, with its address.

    ``address`` is the concrete id the bridge uses to reach it (the engine
    session id); ``kind`` names the reachable kind. The reply comes back as
    news (VOICE-R2).
    """

    kind: str
    address: str
    started_at: str | None = None

    @classmethod
    def begin(cls, address: str, *, now: str | None = None) -> LeadSession:
        """The one lead started now, of the reachable kind (OD-VOICE-5)."""
        return cls(kind=LEAD_KIND, address=address, started_at=now or _iso(_now_utc()))


@dataclass(frozen=True)
class WordsDecision:
    """What the operator's words came to: carried to the lead, or needs-me.

    ``carried_to_lead`` is true when the words were passed on verbatim
    after "From the operator, by voice:"; ``needs_me`` is true for a
    decide-class request that is never passed on and is instead answered by
    ``devorg_needs_me`` with the issue (VOICE-R2). ``text`` and ``issue``
    carry what the assistant needs to act. ``reason`` says why a word was
    not carried (a decide request, no lead, the sink failing).
    """

    carried_to_lead: bool = False
    needs_me: bool = False
    text: str | None = None
    reason: str | None = None
    issue: int | None = None


#: A request to approve, merge, close, delete, or stop something by voice.
_DECIDE_WORD = re.compile(r"\b(approve|merg|close|delet|stop|throw)\w*\b", re.IGNORECASE)
#: A decide request names an issue by number, or "the <short name>".
_NUMBER = re.compile(r"#?(\d{1,3})")
#: Number words, so "sixteen" names issue 16 (VOICE-E14).
_NUMBER_WORDS = {
    "one": 1,
    "two": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "six": 6,
    "seven": 7,
    "eight": 8,
    "nine": 9,
    "ten": 10,
    "eleven": 11,
    "twelve": 12,
    "thirteen": 13,
    "fourteen": 14,
    "fifteen": 15,
    "sixteen": 16,
    "seventeen": 17,
    "eighteen": 18,
    "nineteen": 19,
    "twenty": 20,
}
_WORD_NUMBER = re.compile(r"\b([a-z]+)\b")


def classify_words(words: str) -> WordsDecision:
    """What the operator's words call for (VOICE-R2).

    A request to approve a merge or a split, to merge, close, delete or
    throw away, or to stop one delivery is a decide-class request: it is
    never passed on, and the assistant answers it with ``devorg_needs_me``
    and the issue. Anything else that addresses dev-org is words to the
    lead, carried word for word after "From the operator, by voice:". Only
    the words that address dev-org are left out.
    """
    text = words.strip()
    if not text:
        return WordsDecision(reason="empty")
    if _DECIDE_WORD.search(text):
        issue = None
        number = _NUMBER.search(text)
        if number:
            value = int(number.group(1))
            issue = value if value > 0 else None
        if issue is None:
            for token in _WORD_NUMBER.findall(text):
                if token in _NUMBER_WORDS:
                    issue = _NUMBER_WORDS[token]
                    break
        return WordsDecision(needs_me=True, text=text, reason="decide_class", issue=issue)
    return WordsDecision(carried_to_lead=True, text=text)


class LeadStore:
    """The bridge-facing record of the one lead, in the state directory.

    The bridge reads the lead's kind and address from here, so "the address
    the bridge knows" is a concrete, durable record (OD-VOICE-5). It lives
    in the same state directory as the other voice marks.
    """

    def __init__(self, state_dir: Path | None) -> None:
        """Bind the store to its directory."""
        self.state_dir = state_dir
        self._memory: dict[str, Any] | None = None

    def _path(self) -> Path | None:
        """The lead record file, when a state directory was given."""
        return self.state_dir / "voice" / "lead.json" if self.state_dir else None

    def load(self) -> dict[str, Any]:
        """The stored lead, or an empty record when there is none."""
        path = self._path()
        if path is not None and path.exists():
            loaded = json.loads(path.read_text())
            if isinstance(loaded, dict):
                self._memory = loaded
                return loaded
        if self._memory is not None:
            return self._memory
        return {}

    def save(self, session: LeadSession) -> None:
        """Keep the lead's record, in memory and in the state directory."""
        record = {
            "kind": session.kind,
            "address": session.address,
            "started_at": session.started_at,
        }
        self._memory = record
        path = self._path()
        if path is not None:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(record, indent=2) + "\n")


class LeadService:
    """Name the one lead and carry the operator's words to it (OD-VOICE-5).

    ``store`` records the lead's address for the bridge; ``sink`` is the
    engine deliverer chosen by the caller (ADR-DEV-012); ``now`` lets a set
    clock stand in for the real time in simulate mode (VOICE-R30).
    """

    def __init__(
        self,
        *,
        store: LeadStore,
        sink: WordsSink | None = None,
        now: datetime | str | None = None,
    ) -> None:
        """Bind the service to its store, sink, and clock."""
        self.store = store
        self.sink = sink
        self._now = now

    def current(self) -> LeadSession | None:
        """The named lead, or None before dev-org has named one."""
        record = self.store.load()
        if not record.get("address"):
            return None
        return LeadSession(
            kind=str(record.get("kind") or LEAD_KIND),
            address=str(record["address"]),
            started_at=record.get("started_at"),
        )

    def name(self, address: str) -> LeadSession:
        """Start and name the one lead, and give the bridge its address.

        The lead runs on the engine the caller chooses (ADR-DEV-012); this
        service records that one lead, of the reachable kind, with the
        address the bridge knows. Naming again replaces the lead.
        """
        moment = self._as_iso()
        session = LeadSession.begin(address, now=moment)
        self.store.save(session)
        return session

    def carry(self, words: str) -> WordsDecision:
        """Carry the operator's words to the lead, or refuse a decide request.

        A decide-class request is never passed on: it answers as needing the
        operator, to be handled by ``devorg_needs_me`` with the issue
        (VOICE-R2). Otherwise the words go to the lead word for word, after
        "From the operator, by voice:", through the sink, kept unchanged.
        """
        decision = classify_words(words)
        if decision.needs_me:
            return decision
        if not decision.carried_to_lead or decision.text is None:
            return decision
        # The lead the bridge knows; without one, there is nowhere to carry.
        lead = self.current()
        if lead is None:
            return WordsDecision(reason="no_lead", text=decision.text)
        carried = f"{FROM_OPERATOR} {decision.text}"
        if self.sink is None:
            return WordsDecision(carried_to_lead=True, text=carried, reason="no_sink")
        try:
            self.sink.deliver_words(address=lead.address, text=carried)
        except Exception:  # noqa: BLE001 - delivery is best-effort; a failure is named
            return WordsDecision(reason="delivery_failed", text=carried)
        return WordsDecision(carried_to_lead=True, text=carried)

    def lead_reply(self, reply: str) -> str:
        """A lead's reply, as a news item (VOICE-R2, VOICE-E9).

        The reply comes back as news, in the lead's own words quoted; the
        bridge's news carries it. The news feed is the same "one item, once"
        the plug-in already hands to the bridge.
        """
        return reply.strip() or ""

    def _as_iso(self) -> str | None:
        """The set clock as ISO, or the moment now."""
        moment = self._now
        if isinstance(moment, datetime):
            return _iso(moment)
        if isinstance(moment, str):
            try:
                return _iso(datetime.fromisoformat(moment))
            except ValueError:
                return _iso(_now_utc())
        return _iso(_now_utc())


__all__ = [
    "FROM_OPERATOR",
    "LEAD_KIND",
    "LeadService",
    "LeadSession",
    "LeadStore",
    "WordsDecision",
    "WordsSink",
    "classify_words",
]
