"""The command a person runs to try the change, as the pull request shows it (issue #2855).

An issue may name that command under ``## How to try it``. The delivery runs
it after its own checks, as one more check, so a command that fails goes back
to the engine and keeps the pull request a draft. This file marks that result
and writes it for the reader: the command and the first lines it printed.
"""

from __future__ import annotations

#: The key that marks a check result as the issue's command, holding its first lines.
FIRST_LINES = "first_lines"

#: How many printed lines the pull request shows, and how much of each.
MOST_LINES = 10
_WIDEST = 200


def first_lines(printed: str) -> list[str]:
    """The first lines a command printed, blank ones left out and long ones cut."""
    lines = [line.rstrip()[:_WIDEST] for line in printed.splitlines() if line.strip()]
    return lines[:MOST_LINES]


def split_results(items: list[dict[str, object]]) -> tuple[list[dict[str, object]], list[dict[str, object]]]:
    """The project's own checks, and the issue's command when it ran."""
    own = [item for item in items if FIRST_LINES not in item]
    return own, [item for item in items if FIRST_LINES in item]


def tried_block(item: dict[str, object], verified_head: str) -> list[str]:
    """The command, how it ended, and the first lines it printed in a code block."""
    status = "passed" if item.get("passed") else "FAILED"
    if item.get("timeout"):  # it ran out of time: say so in plain words (issue #3265)
        status = "not tried, because it did not finish in time"
    shown = item.get(FIRST_LINES)
    lines = shown if isinstance(shown, list) and shown else ["(it printed nothing)"]
    # Indented, and without a fence of its own, no printed line can end the
    # block or read as a heading of the pull request.
    printed = ["  " + str(line).replace("```", "'''") for line in lines]
    return [
        f"- Tried at {verified_head[:7]}: `{item.get('command')}`: {status}. The first lines it printed:",
        "",
        "```text",
        *printed,
        "```",
        "",
    ]
