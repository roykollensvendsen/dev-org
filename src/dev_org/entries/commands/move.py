"""``dev-org move SOURCE NAME TARGET``: move one symbol and rewrite its imports (issue #3718).

The command knows only the move contract (ADR-DEV-012): ``quality_reading.mover_for``
picks the mover of the checkout's language. It prints each file the mover
changed; when NAME is missing or the language has no mover, nothing changes and
the command says which, with exit code 1. After a move it runs the layer check
on the changed files and names each upward import the move created, with exit
code 1; nothing is undone (issue #3759). It also names each import a changed
file makes into a module its ``module.toml`` does not use, the same way (issue #4874).
"""

from __future__ import annotations

import tempfile
from pathlib import Path
from typing import TYPE_CHECKING

from dev_org.core.observe.quality import quality_door as quality
from dev_org.entries.cli import cli_shell
from dev_org.entries.commands import modules
from dev_org.model.contracts.adapter_contracts.move import MOVED
from dev_org.service.journal import quality_reading
from dev_org.service.loop import cli_errors

if TYPE_CHECKING:
    import argparse

    from dev_org.model.contracts.adapter_contracts.language import FileFacts, LanguageAdapter


def move(args: argparse.Namespace) -> int:
    """Run the checkout's mover, print the files it changed and the upward imports it created."""
    if None in (args.source, args.name, args.target):
        raise cli_errors.usage(
            "dev-org move needs SOURCE NAME TARGET",
            next_step="dev-org move src/pkg/a.py helper src/pkg/b.py",
        )
    root = Path.cwd()
    measured = root / "src" / "dev_org"
    adapter = quality_reading.adapter_for(root)
    before = _texts(measured, adapter)
    result = quality_reading.mover_for(root).move(root, args.source, args.name, args.target)
    if result.status != MOVED:
        cli_shell.result(f"moved nothing ({result.status}): {result.reason}")
        return 1
    cli_shell.result(f"moved {args.name} from {args.source} to {args.target}; changed:")
    for path in result.changed:
        cli_shell.result(f"  {path}")
    found = _created(root, measured, adapter, before, result.changed)
    for line in found:
        cli_shell.result(f"upward import created: {measured.relative_to(root)}/{line}")
    missing = _undeclared(root, result.changed)
    for line in missing:
        cli_shell.result(f"undeclared import: {line}")
    return 1 if found or missing else 0


def _undeclared(root: Path, changed: tuple[str, ...]) -> list[str]:
    """Each import in a changed file into a module its own ``module.toml`` does not list (issue #4874)."""
    src = root / "src"
    if not src.is_dir():
        return []
    known = modules.read_modules(src)
    lines = []
    for path in (root / name for name in changed):
        owner = modules.owner_of(path, known)
        if owner is None or owner.uses is None or not path.is_file():
            continue
        targets = modules.dev_org_targets(path)
        found = modules.undeclared(owner, targets, known)
        lines += [modules.undeclared_line(owner, path.name, target) for target in found]
    return lines


def _texts(measured: Path, adapter: LanguageAdapter) -> dict[Path, str]:
    """The text of each measured file before the move; empty outside a measured Python tree."""
    if not measured.is_dir():
        return {}
    return {path: path.read_text(encoding="utf-8") for path in adapter.files(measured)}


def _created(
    root: Path, measured: Path, adapter: LanguageAdapter, before: dict[Path, str], changed: tuple[str, ...]
) -> list[str]:
    """The upward imports the changed files hold now that their old text did not."""
    if not measured.is_dir():
        return []
    paths = [root / name for name in changed if (root / name).is_relative_to(measured)]
    after = [adapter.read(measured, path) for path in paths if path.is_file()]
    profile = quality.load_profile(root)
    known = {quality.module_of(p.relative_to(measured), profile) for p in adapter.files(measured)}
    return quality.upward_imports_created(_old_facts(measured, adapter, before, paths), after, known, profile)


def _old_facts(
    measured: Path, adapter: LanguageAdapter, before: dict[Path, str], paths: list[Path]
) -> list[FileFacts]:
    """The facts of each changed file as it read before the move, read from a copy of its old text."""
    with tempfile.TemporaryDirectory() as folder:
        copy = Path(folder) / measured.name
        out = []
        for path in (p for p in paths if p in before):
            old = copy / path.relative_to(measured)
            old.parent.mkdir(parents=True, exist_ok=True)
            old.write_text(before[path], encoding="utf-8")
            out.append(adapter.read(copy, old))
        return out
