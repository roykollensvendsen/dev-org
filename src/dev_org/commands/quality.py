"""``dev-org quality``: the checkout's code quality per module, layer and system (issue #1609).

Measures ``src/dev_org`` of the current checkout with :mod:`dev_org.core.quality`,
and reads line and branch coverage from ``coverage.json`` when the checkout has
one. ``--json`` prints the whole ``dev-org.quality.v1`` document. ``--record``
appends the system's record for the checked-out commit to the history file in
the state folder, once per commit; ``--history`` prints that file.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from dev_org import cli_shell
from dev_org.agents.quality_python import PythonAdapter
from dev_org.core import quality, quality_profile
from dev_org.state import forms

if TYPE_CHECKING:
    import argparse

#: The history file's name in the state folder: one JSON line per main commit.
HISTORY_FILE = "quality-history.jsonl"
#: The coverage.py JSON report read when the checkout has one.
COVERAGE_FILE = "coverage.json"


def history_path() -> Path:
    """Where the quality history is kept."""
    return forms.state_dir() / HISTORY_FILE


def _git_dir(checkout: Path) -> Path:
    dot = checkout / ".git"
    if dot.is_file():
        return (checkout / dot.read_text(encoding="utf-8").removeprefix("gitdir:").strip()).resolve()
    return dot


def _ref(git_dir: Path, ref: str) -> str:
    common = git_dir / "commondir"
    places = [git_dir]
    if common.exists():
        places.append((git_dir / common.read_text(encoding="utf-8").strip()).resolve())
    for place in places:
        loose = place / ref
        if loose.is_file():
            return loose.read_text(encoding="utf-8").strip()
        packed = place / "packed-refs"
        if packed.is_file():
            for line in packed.read_text(encoding="utf-8").splitlines():
                if line.endswith(" " + ref):
                    return line.split()[0]
    return ""


def commit_of(checkout: Path) -> str:
    """The commit the checkout stands on, read from its git folder; empty outside git."""
    git_dir = _git_dir(checkout)
    head = git_dir / "HEAD"
    if not head.is_file():
        return ""
    text = head.read_text(encoding="utf-8").strip()
    return _ref(git_dir, text.removeprefix("ref:").strip()) if text.startswith("ref:") else text


def _coverage(checkout: Path) -> dict[str, Any] | None:
    path = checkout / COVERAGE_FILE
    if not path.exists():
        return None
    return dict(json.loads(path.read_text(encoding="utf-8")).get("files", {}))


def document(checkout: Path) -> dict[str, Any]:
    """The quality document of ``checkout``, with its commit and the time it was measured."""
    root = checkout / "src" / "dev_org"
    if not root.is_dir():
        raise cli_shell.usage(
            f"found no src/dev_org under {checkout}",
            why="dev-org quality measures a dev-org checkout",
            next_step="run it from the root of a dev-org checkout",
        )
    profile = quality_profile.load(checkout)
    doc = quality.measure(root, _coverage(checkout), adapter=PythonAdapter(), profile=profile)
    return {
        "commit": commit_of(checkout),
        "measured_at": datetime.now(UTC).isoformat(timespec="seconds"),
        **doc,
    }


def history_record(doc: dict[str, Any]) -> dict[str, Any]:
    """The line the history keeps for one measurement: commit, time, layers and system."""
    layers = {row["layer"]: row for row in doc["layers"]}
    return {
        "commit": doc["commit"],
        "measured_at": doc["measured_at"],
        "profile": doc["profile"],
        "layers": layers,
        "system": doc["system"],
    }


def _line(name: str, row: dict[str, Any]) -> str:
    cov = "-" if row["coverage"] is None else f"{row['coverage']}%"
    over = "-" if row["over_10"] is None else row["over_10"]
    return f"{row['grade'] or '-'}  {name:<28} lines {row['lines']:>6}  cc>10 {over:>3}  cov {cov}"


def quality_command(args: argparse.Namespace) -> int:
    """Code quality of this checkout: each module, each layer and the system, graded A to E.

    ``--json`` prints the whole document; ``--record`` appends this commit's
    record to the history once; ``--history`` prints the history.
    """
    if getattr(args, "history", False):
        cli_shell.result(json.dumps(quality.read_history(history_path()), indent=2))
        return 0
    doc = document(Path.cwd())
    if getattr(args, "record", False):
        written = quality.append_history(history_path(), history_record(doc))
        state = "recorded" if written else "already recorded"
        cli_shell.result(f"{state}: {doc['commit'][:8]} in {history_path()}")
        return 0
    if getattr(args, "json", False):
        cli_shell.result(json.dumps(doc, indent=2))
        return 0
    cli_shell.result(_line("system", doc["system"]))
    for row in doc["layers"]:
        cli_shell.result(_line(f"layer {row['layer']}", row))
    for row in doc["modules"]:
        cli_shell.result(_line(row["module"], row))
    return 0
