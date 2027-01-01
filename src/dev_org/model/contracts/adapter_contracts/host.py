"""What ``dev-org deploy`` needs from another machine (ADR-DEV-043, issue #3596).

The core defines it: run a script there, copy a file there, and the result of
each. The core knows only what the machine offers, never how it is reached;
``dev_org.service.hosts.host_choice`` picks the adapter that fulfils this.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from pathlib import Path


class RemoteRan(Protocol):
    """What one command on another machine returned."""

    @property
    def code(self) -> int:
        """The exit code; 0 when it went well."""
        ...

    @property
    def out(self) -> str:
        """What the command printed."""
        ...


class RemoteMachine(Protocol):
    """What ``dev-org deploy`` asks of the machine it sets a hub up on (issue #3573)."""

    @property
    def host(self) -> str:
        """The name the machine is reached by."""
        ...

    def script(self, text: str) -> RemoteRan:
        """Run ``text`` as a shell script there, stopping at its first failure."""
        ...

    def copy(self, local: Path, remote: str) -> RemoteRan:
        """Copy one local file to ``remote``, a path below the home folder there, for its owner only."""
        ...
