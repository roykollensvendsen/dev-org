"""The commands only the owner may carry out (P15, ADR-DEV-030).

A command named here is never done on an agent's behalf, not even with
``--yes`` and not even when the owner switched the agent's tool on: the call
is refused and waits among what needs the owner. Merging covers the protected
pull requests, approving covers every gate only the owner clears.
"""

from __future__ import annotations

#: Commands an agent may ask for but never perform itself.
OWNER_ONLY_COMMANDS: frozenset[str] = frozenset({"approve", "merge"})


def is_owner_only(command: str) -> bool:
    """Whether only the owner may carry out this command."""
    return command in OWNER_ONLY_COMMANDS


__all__ = ["OWNER_ONLY_COMMANDS", "is_owner_only"]
