"""Decide whether what a tool was given reads a file that holds keys (issue #2901).

The rules only judge text: a path, a search pattern, or a shell command. Which
tools are checked is the adapter's choice, and what a refusal does is decided in
``credential_guard.py``. This file imports no other dev-org module, so a safety
rule changes only when the rule itself does.
"""

from __future__ import annotations

import re

#: The credential files a claude-code delivery must never read (t-GH-284, AC2).
#: dev-org holds the operator's subscription keys in ``keys.env`` and ``auth.json``
#: and the GitHub App private key in ``dev-org-app.pem``; a delivery reads none of
#: them. The permission rules refuse a path whose basename is here whatever tool a
#: model uses, so dev-org cannot expose what a delivery is never allowed to hold.
CREDENTIAL_FILES = frozenset({"keys.env", ".env", "dev-org-app.pem", "auth.json"})

#: Words that point a command at the operator's real files rather than a test's
#: own: the home folder in any spelling, and the folders the keys live in (t-GH-960).
#: A bare ``/home/`` is not one: every delivery's own working folder sits under it.
_OPERATOR_PLACES = (
    "~",
    "$home",
    "${home}",
    ".config/dev-org",
    ".claude/",
    "home()",
    "expanduser",
)

#: The credential basenames as one regular-expression alternative.
_CREDENTIAL_NAMES = "|".join(re.escape(name) for name in sorted(CREDENTIAL_FILES))

#: A command that reads or copies the file it is given, directly on a credential.
_READ_VERB = re.compile(
    r"(?:^|[\s;|&(])(?:cat|less|more|head|tail|cp|mv|scp|rsync|base64|xxd|od|strings|source|tar|zip)"
    r"\s[^\n;|&]*?(?:" + _CREDENTIAL_NAMES + r")"
)

#: Input redirected from a credential file (``< keys.env``).
_READ_REDIRECT = re.compile(r"<\s*[\"']?\S*(?:" + _CREDENTIAL_NAMES + r")")


def read_targets(tool_input: dict[str, object]) -> tuple[str, ...]:
    """The candidate file targets a read tool's input names."""
    targets: list[str] = []
    for key in ("file_path", "path", "pattern"):
        value = tool_input.get(key)
        if isinstance(value, str) and value:
            targets.append(value)
    command = tool_input.get("command")
    if isinstance(command, str) and command:
        targets.append(command)
    return tuple(targets)


def is_credential_path(text: str) -> bool:
    """Whether ``text`` names a credential file, by basename or as a substring.

    A credential file is matched by its basename so a full path
    (``~/.config/dev-org/keys.env``) is refused like a bare ``keys.env`` is; the
    ``.env`` basename matches any ``.env``-bearing name (``keys.env``,
    ``.env.local``) wherever it sits, so a single name inside a Bash command is
    caught too. The check is a guard on the reported denial or tool input, never a
    claim about what the model actually opened.
    """
    lower = text.lower()
    return any(token in lower for token in CREDENTIAL_FILES)


def command_reads_credential(command: str) -> bool:
    """Whether a shell command reads a credential file, not merely names one (t-GH-960).

    A command is refused when it names a credential file and either points at the
    operator's own folders, or reads the file directly (``cat keys.env``,
    ``< keys.env``). A command that only writes the name into a test, where the
    file sits in the test's own folder, is allowed: on 15 December the old
    substring match stopped the very delivery that kept tests away from the keys.
    """
    if not is_credential_path(command):
        return False
    lower = command.lower()
    if any(place in lower for place in _OPERATOR_PLACES):
        return True
    return bool(_READ_VERB.search(lower) or _READ_REDIRECT.search(lower))


__all__ = ["CREDENTIAL_FILES", "command_reads_credential", "is_credential_path", "read_targets"]
