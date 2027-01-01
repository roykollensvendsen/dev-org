"""A tmux command as the test double of ``test_tmux_sessions`` reads it (issue #6266).

The code sends ``tmux -L <server> ...`` with exact targets (``=name``,
``=name:``); the double keeps plain names, so both are taken off first.
"""

from __future__ import annotations


def plain_command(command: list[str]) -> list[str]:
    """``command`` without the dedicated-server prefix, each ``-t`` target read as a plain name."""
    if command[:2] == ["tmux", "-L"]:
        command = ["tmux", *command[3:]]
    plain = list(command)
    for index in range(1, len(plain)):
        if plain[index - 1] == "-t":
            plain[index] = plain[index].removeprefix("=").removesuffix(":")
    return plain
