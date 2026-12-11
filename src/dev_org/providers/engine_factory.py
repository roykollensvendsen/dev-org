"""The one factory that chooses which engine a delivery runs on.

Implements t-GH-347 (epic #198, specification 7.2, ADR-DEV-024). Choosing the
engine is the caller's job (ADR-DEV-012): the core's DeliveryRunner knows only
the ``EngineAdapter`` contract, and which engine adapter actually runs the
delivery is decided here, at composition time, and moved out of the delivery
entry in ``service.py``.

Two engines are reachable today:

- ``opencode`` (the default) builds the existing OpenCode ACP adapter, which
  runs the engine session on the hub machine. This is the delivery entry's
  long-standing engine.
- ``sandbox`` builds :class:`dev_org.agents.sandbox_engine.SandboxEngine`,
  which drives a rented, sealed-off machine through ``SandboxIO``: it sends
  the repository in as a git bundle, runs the agent there, and fetches the
  result back as a checked git bundle. This is what section 7.2 and
  ADR-DEV-024 call for, and it is proven end to end against the in-memory
  stand-in ``FakeSandbox``.

The factory stays small on purpose (a new abstraction needs real users, and a
new engine is added here in one place). It never touches the remote-dispatch
wrapper: whether a session runs on a rented *node* through ssh is a separate
transport decision the delivery entry already makes with ``RemoteEngine``.
"""

from __future__ import annotations

import pathlib
from collections.abc import Callable
from typing import TYPE_CHECKING

from dev_org.agents.acp_adapter import OpenCodeApcAdapter
from dev_org.agents.sandbox_engine import SandboxEngine

if TYPE_CHECKING:
    from collections.abc import Sequence

    from dev_org.agents.protocol import AgentAdapter
    from dev_org.providers.sandbox_io import SandboxIO

#: The engine kinds this factory can build. Unknown kinds are refused by name,
#: never silently downgraded to the default.
KINDS = frozenset({"opencode", "sandbox"})


def make_engine(  # noqa: PLR0913 - the factory's whole configuration surface
    kind: str,
    *,
    trace_path: pathlib.Path | None = None,
    event_sink: Callable[[dict[str, object]], None] | None = None,
    model: str | None = None,
    engine_env: dict[str, str] | None = None,
    sandbox: SandboxIO | None = None,
    agent_command: Sequence[str] | None = None,
    image: str | None = None,
    size: str | None = None,
    progress_interval_s: int = 60,
) -> AgentAdapter:
    """Build the engine adapter that ``kind`` names.

    ``kind`` decides which engine runs. Unknown kinds are a concrete refusal,
    never a silent fallback to the default (the delivery entry's own rule and
    DEL-R41). The other arguments are the adapter facts the entry resolves and
    hands over: the trace sink, the durable event sink, the chosen model and
    its platform key, and -- only for the ``sandbox`` kind -- the ``SandboxIO``
    backend, the agent command line, and the room's image and size.
    """
    if kind not in KINDS:
        msg = f"no engine adapter named {kind!r}; expected one of {sorted(KINDS)}"
        raise ValueError(msg)
    if kind == "sandbox":
        if sandbox is None:
            msg = "a sandbox engine needs a SandboxIO backend"
            raise ValueError(msg)
        if not agent_command:
            msg = "a sandbox engine needs an agent command to run in the room"
            raise ValueError(msg)
        if not image or not size:
            msg = "a sandbox engine needs the room's image and size"
            raise ValueError(msg)
        return SandboxEngine(
            sandbox=sandbox,
            agent_command=agent_command,
            image=image,
            size=size,
            trace=trace_path,
            event_sink=event_sink,
            progress_interval_s=progress_interval_s,
        )
    return OpenCodeApcAdapter(trace_path=trace_path, event_sink=event_sink, model=model, engine_env=engine_env)


__all__ = ["KINDS", "make_engine"]
