"""The session messages take only the kinds of stored record they use (issue #3283)."""

from __future__ import annotations

import inspect
import pathlib
import re
from typing import TYPE_CHECKING, get_protocol_members

from dev_org.core.run.sessions import comm, message_channel, session_registry
from dev_org.foundation.state.store import EventStore, KnowledgeStore, SessionStore

if TYPE_CHECKING:
    from collections.abc import Callable

#: The contract for every kind of record, and the two stores that keep them all.
WHOLE_STORE = re.compile(r"\b(?:Store|InMemoryStore|PostgresStore)\b")
#: The small contracts of issue #2916 a session message may draw on.
SMALL = (EventStore, SessionStore, KnowledgeStore)
#: Each module, and the records it says it takes.
ASKED = {
    comm: comm.CommsRecords,
    message_channel: message_channel.MessageEvents,
    session_registry: session_registry.SessionRecords,
}


def _small_operation(name: str) -> Callable[..., object]:
    """The one operation of that name in the small contracts."""
    found: list[Callable[..., object]] = [vars(c)[name] for c in SMALL if name in vars(c)]
    assert len(found) == 1, name
    return found[0]


def test_session_messages_name_only_the_record_contracts_they_use() -> None:
    for module, records in ASKED.items():
        source = pathlib.Path(inspect.getfile(module)).read_text(encoding="utf-8")
        assert not WHOLE_STORE.search(source), module.__name__

        # Every operation asked for is one of the small contracts, signature for signature.
        for name in get_protocol_members(records):
            owner = next(c for c in records.__mro__ if name in vars(c))
            asked = vars(owner)[name]
            assert inspect.signature(asked) == inspect.signature(_small_operation(name)), name
