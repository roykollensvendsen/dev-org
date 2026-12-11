#!/usr/bin/env python3
"""Check a pull request body before a coding assistant sends it to GitHub.

Claude Code runs this before each shell command it is about to run (a
PreToolUse hook in .claude/settings.json). When the command opens or edits
a pull request with a body, the body is read and given to the same check
CI's `pr-body` job runs. A body of the wrong form is refused here, with the
faults, so it is fixed before anyone on GitHub reads it. Every other command
passes untouched.

The hook reads the event as JSON on standard input. Exit 0 lets the command
run; exit 2 refuses it and shows standard error to the assistant.
"""

from __future__ import annotations

import json
import pathlib
import re
import shlex
import sys

sys.path.insert(0, str(pathlib.Path(__file__).parent))

import check_pr_body

PR_COMMAND = re.compile(r"\bgh\s+pr\s+(create|edit)\b")
REFUSE = 2


def _words(command: str) -> list[str] | None:
    try:
        return shlex.split(command)
    except ValueError:
        return None


def _body(words: list[str], cwd: pathlib.Path) -> tuple[str | None, str]:
    """The body the command would send, or None and why it cannot be read."""
    for flag in ("--body-file", "-F"):
        if flag in words[:-1]:
            path = pathlib.Path(words[words.index(flag) + 1])
            if str(path) == "-":
                return None, "a body read from standard input cannot be checked; use --body-file <file>"
            path = path if path.is_absolute() else cwd / path
            try:
                return path.read_text(encoding="utf-8"), ""
            except OSError as error:
                return None, f"the body file cannot be read: {error}"
    for flag in ("--body", "-b"):
        if flag in words[:-1]:
            text = words[words.index(flag) + 1]
            if "$(" in text or "`" in text:
                return (
                    None,
                    "a body built by the shell cannot be checked; write it to a file and use --body-file",
                )
            return text, ""
    return None, ""


def verdict(event: dict[str, object]) -> tuple[int, str]:  # noqa: PLR0911 - one exit per case
    """Exit code and message for one PreToolUse event."""
    tool_input = event.get("tool_input")
    command = tool_input.get("command", "") if isinstance(tool_input, dict) else ""
    if not isinstance(command, str):
        return 0, ""
    match = PR_COMMAND.search(command)
    if not match:
        return 0, ""
    words = _words(command)
    if words is None:
        return REFUSE, "the pull request command cannot be read; give the body with --body-file <file>"
    cwd = pathlib.Path(str(event.get("cwd") or "."))
    body, why = _body(words, cwd)
    if body is None:
        if why:
            return REFUSE, why
        if match.group(1) == "edit":
            return 0, ""  # an edit of the title or labels only
        return REFUSE, "a pull request needs a body in the project's layout; give it with --body-file <file>"
    blocking, warnings = check_pr_body.faults(body)
    if blocking:
        lines = [f"fault: {fault}" for fault in blocking] + [f"warning: {w}" for w in warnings]
        lines.append("The layout: .github/pull_request_template.md and CONTRIBUTING.md.")
        return REFUSE, "\n".join(lines)
    return 0, "\n".join(f"warning: {w}" for w in warnings)


def main() -> int:
    """Read one event from standard input and answer it."""
    try:
        event = json.load(sys.stdin)
    except json.JSONDecodeError:
        return 0
    code, message = verdict(event if isinstance(event, dict) else {})
    if message:
        print(message, file=sys.stderr)  # noqa: T201
    return code


if __name__ == "__main__":
    sys.exit(main())
