"""``dev-org tests owners``: which module owns each test file in ``tests/`` (issue #5759).

ADR-DEV-036 lets each module keep its tests in its own folder. Before any
file moves, this lists the owner each test would get: the declared module it
imports most, by distinct imported names, or ``none`` when it imports no
declared module. A file that imports more than one declared module is
shared, and still goes to the one it imports most; a tie goes to the name
that sorts first. Each module's line says how many test files it would get
and how many of those also import another module.
"""

from __future__ import annotations

import json
from collections import Counter
from typing import TYPE_CHECKING, Any

from dev_org.core.delivery.checks.module_tests import read_modules
from dev_org.core.plan.modules import maintainers
from dev_org.entries.cli import cli_shell
from dev_org.entries.commands.modules import dev_org_targets

if TYPE_CHECKING:
    import argparse
    from collections.abc import Sequence
    from pathlib import Path

#: The owner a test file gets when it imports no declared module.
NO_OWNER = "none"


def _declared(target: str, names: Sequence[str]) -> str | None:
    """The deepest declared module a dotted name lies in, or None."""
    owners = [name for name in names if f"{target}.".startswith(f"{name}.")]
    return max(owners, key=len, default=None)


def imported_modules(path: Path, names: Sequence[str]) -> Counter[str]:
    """How many distinct names a file imports from each declared module."""
    found = (_declared(target, names) for target in dev_org_targets(path))
    return Counter(name for name in found if name is not None)


def _owner(counts: Counter[str]) -> str:
    """The module imported most; the first name wins a tie."""
    if not counts:
        return NO_OWNER
    return min(counts, key=lambda name: (-counts[name], name))


def _file_entry(path: Path, root: Path, names: Sequence[str]) -> dict[str, Any]:
    counts = imported_modules(path, names)
    return {
        "path": path.relative_to(root).as_posix(),
        "owner": _owner(counts),
        "shared": len(counts) > 1,
        "imports": dict(sorted(counts.items())),
    }


def _module_summary(names: Sequence[str], files: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Each declared module with the test files it would get and how many of them are shared."""
    summary = []
    for name in sorted(names):
        owned = [entry for entry in files if entry["owner"] == name]
        shared = sum(1 for entry in owned if entry["shared"])
        summary.append({"module": name, "files": len(owned), "shared": shared})
    return summary


def report(root: Path) -> dict[str, Any]:
    """The owner of every Python file under ``tests/`` of the checkout at ``root``."""
    names = [module.name for module in read_modules(root)]
    paths = sorted(path for path in (root / "tests").rglob("*.py") if "__pycache__" not in path.parts)
    files = [_file_entry(path, root, names) for path in paths]
    return {
        "schema": "dev-org.test-owners.v1",
        "files": files,
        "modules": _module_summary(names, files),
        "unowned": sum(1 for entry in files if entry["owner"] == NO_OWNER),
    }


def lines(found: dict[str, Any]) -> list[str]:
    """The summary as a person reads it: one line per module that would get a test."""
    out = [f"TEST FILES {len(found['files'])}"]
    out.extend(
        f"{module['module']}: {module['files']} files, {module['shared']} shared"
        for module in found["modules"]
        if module["files"]
    )
    out.append(f"{NO_OWNER}: {found['unowned']} files")
    return out


def tests_command(args: argparse.Namespace) -> int:
    """List which declared module owns each test file in tests/, the one it imports most.

    ``--json`` prints every file with its owner, and each module's count of
    files and shared files, as one ``dev-org.test-owners.v1`` document.
    """
    found = report(maintainers.default_root())
    if getattr(args, "json", False):
        cli_shell.result(json.dumps(found))
        return 0
    for line in lines(found):
        cli_shell.result(line)
    return 0


__all__ = ["NO_OWNER", "imported_modules", "lines", "report", "tests_command"]
