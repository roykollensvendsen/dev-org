#!/usr/bin/env python3
"""Warn a pull request about each new shortcut past the core, with its place (issue #3879).

A shortcut is an import from an interface (the commands, the terminal view,
the voice part, the network entries) straight into an adapter (the agents,
the gateway, the machines), past the core. The quality ratchet refuses a
module whose shortcut count rose (issue #3545); this script tells the
author first. It measures the base and the head checkout with the same
quality measure the ratchet reads, and prints one line per shortcut the head
adds: its file, line, imported name, the adapter it reaches, and the front
door to use instead. It prints nothing when no shortcut was added, and it
always exits 0: the warning never fails the checks.

    python scripts/shortcut_warning.py --base BASE_DIR --head HEAD_DIR
"""

from __future__ import annotations

import argparse
import sys
from collections import Counter
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).parent))

from layer_warning import measured

from dev_org.core.observe.quality.quality import shortcuts

#: Where an interface should import from instead of an adapter.
FRONT_DOOR = "the service layer (dev_org.service.loop.service)"
#: The package folder the measure reads, which its file names are relative to.
PACKAGE = "src/dev_org"
#: One shortcut: its file, its line, the name it imports and the module it reaches.
Found = tuple[str, int, str, str]


def found(document: dict[str, Any]) -> list[Found]:
    """Every shortcut the quality ``document`` lists, in file and line order."""
    entries = [e for record in document.get("modules", []) for e in record.get(shortcuts.FIELD) or ()]
    return sorted((e["file"], e["line"] or 0, e["name"], e["to"]) for e in entries)


def added(base: list[Found], head: list[Found]) -> list[Found]:
    """The shortcuts of ``head`` beyond those ``base`` held for the same file, name and adapter."""
    left = Counter((file, name, to) for file, _, name, to in base)
    out = []
    for file, line, name, to in head:
        if left[file, name, to]:
            left[file, name, to] -= 1
        else:
            out.append((file, line, name, to))
    return out


def line(shortcut: Found) -> str:
    """The warning sentence about one new ``shortcut``."""
    file, number, name, to = shortcut
    return f"{file}:{number} imports {name}, which reaches the adapter {to}; import it through {FRONT_DOOR}."


def in_checkout(shortcut: Found, head: Path) -> Found:
    """``shortcut`` with its file and name as they read in ``head``, not in the measured package."""
    if not (head / PACKAGE).is_dir():
        return shortcut
    file, number, name, to = shortcut
    return f"{PACKAGE}/{file}", number, f"dev_org.{name}", to


def warnings(base: Path, head: Path) -> list[str]:
    """One line per shortcut the ``head`` checkout adds over the ``base`` checkout."""
    new = added(found(measured(base)), found(measured(head)))
    return [line(in_checkout(s, head)) for s in new]


def main(argv: list[str] | None = None) -> int:
    """Print one line per new shortcut, and always return 0."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--base", type=Path, required=True)
    parser.add_argument("--head", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        lines = warnings(args.base, args.head)
    except (OSError, ValueError, KeyError, SyntaxError) as error:
        sys.stderr.write(f"The shortcuts could not be compared: {error}\n")
        return 0
    for text in lines:
        sys.stdout.write(text + "\n")
    sys.stderr.write(f"{len(lines)} new shortcut(s) past the core.\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
