"""The message commands' wiring: it chooses the engine sink a channel message is delivered through.

``dev-org message`` and ``dev-org answer`` write a message to the task's
event log and hand it to the recipient's running session through the
engine's ``deliver_message`` contract. Choosing and building that engine
adapter is the caller's job, never the service's (ADR-DEV-012, issue #3732),
so this module is the one place the message commands read the engine
registry and its settings.
"""

from __future__ import annotations

import contextlib
from typing import TYPE_CHECKING

from dev_org.agents import engine_settings
from dev_org.agents import registry as engine_registry
from dev_org.settings import engine_model, resolve_engine_key, scratch_dir

if TYPE_CHECKING:
    from dev_org.core.message_channel import MessageSink

__all__ = ["delivery_sink"]


def delivery_sink() -> MessageSink | None:
    """The delivery sink for channel messages, or ``None`` when it cannot be built.

    The OpenCode adapter carries a message to a running session by steering
    it, and needs no session id at construction: the channel passes the
    recipient's session id as ``recipient``. A sink that cannot be built
    never fails the channel, because the event in the log is the record.
    """
    with contextlib.suppress(Exception):
        model = engine_model()
        return engine_registry.opencode_adapter()(
            model=model,
            engine_env=engine_settings.engine_env(resolve_engine_key(model)),
            scratch_root=scratch_dir(),
        )
    return None
