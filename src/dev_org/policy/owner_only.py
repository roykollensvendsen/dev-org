"""Which actions only the owner may take (P15, ADR-DEV-030, issue #781).

An action only the owner may take is never done by an agent, however it is
asked: it waits among what needs the owner. The rule lives here, in the policy
module, so the MCP server, the commands and the terminal view all ask the same
question and get the same answer.
"""

from __future__ import annotations

#: Commands only the owner may run: carrying out a split, answering a question.
OWNER_ONLY_COMMANDS: frozenset[str] = frozenset({"approve", "answer"})

#: Commands that are owner-only when they touch a protected target.
OWNER_ONLY_WHEN_PROTECTED: frozenset[str] = frozenset({"merge"})


def is_owner_only(command: str, *, protected: bool = False) -> bool:
    """Whether only the owner may run ``command`` on this target.

    ``protected`` says the target is in the protected class (DEL-R22), such as
    a pull request that changes the specification.
    """
    if command in OWNER_ONLY_COMMANDS:
        return True
    return protected and command in OWNER_ONLY_WHEN_PROTECTED


__all__ = ["OWNER_ONLY_COMMANDS", "OWNER_ONLY_WHEN_PROTECTED", "is_owner_only"]
