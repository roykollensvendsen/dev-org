"""Chooses the adapter that reaches another machine for ``dev-org deploy`` (issue #3596).

The core's contract (``dev_org.model.contracts.adapter_contracts.host``) names what the
command may ask of the machine. This module is the composition that picks who
answers: the gateway's SSH adapter. Nothing is worked out here.
"""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from dev_org.adapters.gateway.ssh_host import SshHost
    from dev_org.model.contracts.adapter_contracts.host import RemoteMachine


def remote_machine(host: str) -> RemoteMachine:
    """The machine that ``ssh <host>`` reaches."""
    # Loaded on the first call, not with this module: every command loads this
    # module at start, and only ``dev-org deploy`` reaches another machine.
    adapter: type[SshHost] = importlib.import_module("dev_org.adapters.gateway.ssh_host").SshHost
    return adapter(host)
