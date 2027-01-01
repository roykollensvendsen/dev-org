"""Name the epic files that a changed requirement touches (issue #4478).

``dev-org spec-check --file SPEC --epic EPIC... --touches R7`` reads the
specification and the given epic files, refuses an id the specification does
not hold, and prints each epic file that names the id, in the order given.
``--json`` prints them as one list.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from dev_org.model.backlog import spec_coverage
from dev_org.service.loop import cli_errors


def print_touches(spec_path: str, epic_paths: list[str], requirements: list[str], *, as_json: bool) -> int:
    """Print the epic files naming each requirement; refuse an id the spec lacks."""
    held = set(spec_coverage.requirement_ids(_read(spec_path)))
    for requirement in requirements:
        if requirement not in held:
            raise cli_errors.failed(
                f"the specification does not hold {requirement}",
                why=f"{spec_path} names no requirement {requirement}",
                next_step="check the requirement id",
            )
    texts = {path: _read(path) for path in epic_paths}
    found = {requirement: _touching(requirement, texts) for requirement in requirements}
    if as_json:
        document = found[requirements[0]] if len(requirements) == 1 else found
        sys.stdout.write(json.dumps(document, ensure_ascii=False) + "\n")
    else:
        for requirement, paths in found.items():
            sys.stdout.write(f"{requirement}: {', '.join(paths) or 'no epic names it'}\n")
    sys.stdout.flush()
    return int(cli_errors.Exit.OK)


def _touching(requirement: str, texts: dict[str, str]) -> list[str]:
    """The epic paths whose text names the requirement, in the order given."""
    named = set(spec_coverage.touches(requirement, texts.values()))
    return [path for path, text in texts.items() if text in named]


def _read(path_text: str) -> str:
    """The file's text, or an error that names the file."""
    path = Path(path_text)
    try:
        return path.read_text(encoding="utf-8")
    except OSError as error:
        raise cli_errors.failed(
            f"cannot read {path}",
            why=error.strerror or str(error),
            next_step="check the file exists and is readable",
        ) from None


__all__ = ["print_touches"]
