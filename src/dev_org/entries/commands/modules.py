"""``dev-org modules``: the module graph, each module's contracts and each use (MOD-R9, issue #1462).

A module folder's ``module.toml`` names the module, the modules or contracts it
``uses`` (MOD-R2) and the contracts it ``provides``: each a name, a major
version, a form and the public names that carry it, written down under the
folder's ``contracts/``. A use names a whole module (``dev_org.entries.cli.cli_view``) or a
contract and the major version it relies on (``dev_org.adapters.agents:engine@1``).
The architecture tests read the same files through this module.
"""

from __future__ import annotations

import ast
import json
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from dev_org.core.plan.modules import folder_files
from dev_org.entries.cli import cli_shell
from dev_org.service.journal import quality_reading

if TYPE_CHECKING:
    import argparse

#: The file in a module folder that declares the module (ADR-DEV-036).
MODULE_FILE = "module.toml"


@dataclass(frozen=True)
class Contract:
    """One agreement a module provides: its name, major version, form and carrying names."""

    name: str
    version: int
    form: str
    names: tuple[str, ...]
    file: str


@dataclass(frozen=True)
class Use:
    """One use: the module relied on and, when named, the contract and its major version."""

    module: str
    contract: str | None = None
    version: int | None = None

    @property
    def label(self) -> str:
        """The edge's label: ``contract@N``, or ``module`` for a use of a whole module."""
        return f"{self.contract}@{self.version}" if self.contract else "module"


@dataclass(frozen=True)
class Module:
    """A declared module; ``uses`` is None while its uses are not yet declared."""

    name: str
    folder: Path
    provides: tuple[Contract, ...]
    uses: tuple[Use, ...] | None


def within(target: str, name: str) -> bool:
    """Whether a dotted ``target`` is ``name`` or lies below it."""
    return target == name or target.startswith(name + ".")


def parse_use(text: str) -> Use:
    """``dev_org.adapters.agents:engine@1`` or a bare module name, as a :class:`Use`."""
    if ":" not in text:
        return Use(text)
    module, _, rest = text.partition(":")
    contract, at, version = rest.partition("@")
    if not at or not version.isdigit():
        raise ValueError(f"use {text!r} names a contract without its major version (name@N)")
    return Use(module, contract, int(version))


def read_module(path: Path) -> Module:
    """The module a ``module.toml`` declares."""
    declared = tomllib.loads(path.read_text())["module"]
    provides = tuple(
        Contract(
            name=entry["contract"],
            version=int(entry["version"]),
            form=entry["form"],
            names=tuple(entry["names"]),
            file=entry["file"],
        )
        for entry in declared.get("provides", [])
    )
    uses = declared.get("uses")
    return Module(
        name=declared["name"],
        folder=path.parent,
        provides=provides,
        uses=None if uses is None else tuple(parse_use(text) for text in uses),
    )


def read_modules(src: Path) -> list[Module]:
    """Every module declared under ``src``, by name."""
    return sorted((read_module(path) for path in src.rglob(MODULE_FILE)), key=lambda module: module.name)


def _missing_files(modules: list[Module]) -> list[str]:
    """Each provided contract that is not written down where its module says."""
    return [
        f"{module.name} provides {contract.name}@{contract.version}, but {contract.file} is missing"
        for module in modules
        for contract in module.provides
        if not (module.folder / contract.file).is_file()
    ]


def _unmet_uses(modules: list[Module]) -> list[str]:
    """Each use of a contract, in that major version, which its module does not provide."""
    offered = {(module.name, c.name, c.version) for module in modules for c in module.provides}
    return [
        f"{module.name} uses {use.module}:{use.label}, which is not provided"
        for module in modules
        for use in module.uses or ()
        if use.contract is not None and (use.module, use.contract, use.version) not in offered
    ]


def contract_problems(modules: list[Module]) -> list[str]:
    """Each contract whose file is missing and each use of a contract nobody provides."""
    return _missing_files(modules) + _unmet_uses(modules)


def allowed_names(module: Module, modules: list[Module]) -> list[str]:
    """The dotted names a module's code may import: its own, each used module, each used contract's names."""
    by_name = {other.name: other for other in modules}
    allowed = [module.name]
    for use in module.uses or ():
        provider = by_name.get(use.module)
        if use.contract is None or provider is None:
            allowed.append(use.module)
            continue
        allowed.extend(
            name
            for contract in provider.provides
            if (contract.name, contract.version) == (use.contract, use.version)
            for name in contract.names
        )
    return allowed


def dev_org_targets(path: Path) -> set[str]:
    """Every dev_org name a file imports, nested imports and ``from dev_org import x`` included."""
    targets: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text())):
        if isinstance(node, ast.Import):
            targets.update(alias.name for alias in node.names if alias.name.startswith("dev_org."))
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and within(node.module or "", "dev_org"):
            # ``from dev_org.commands import places`` uses dev_org.commands.places, not
            # all of dev_org.commands; a name that is no module still falls inside its own.
            targets.update(f"{node.module}.{alias.name}" for alias in node.names)
    return targets


def undeclared(module: Module, targets: set[str], modules: list[Module]) -> list[str]:
    """Each imported dotted name that falls in no module or contract ``module`` lists under ``uses``."""
    allowed = allowed_names(module, modules)
    return [target for target in sorted(targets) if not any(within(target, name) for name in allowed)]


def undeclared_line(module: Module, file_name: str, target: str) -> str:
    """The architecture check's words for one undeclared import."""
    return f"{module.name} ({file_name}) imports {target}, which it does not declare"


def owner_of(path: Path, modules: list[Module]) -> Module | None:
    """The innermost declared module whose folder holds ``path``, if any."""
    around = [module for module in modules if path.is_relative_to(module.folder)]
    return max(around, key=lambda module: len(module.folder.parts), default=None)


def _owner(target: str, providers: list[Module]) -> Module | None:
    """The innermost of ``providers`` that ``target`` falls in, if any."""
    around = [provider for provider in providers if within(target, provider.name)]
    return max(around, key=lambda provider: len(provider.name), default=None)


def _carries(provider: Module, target: str) -> bool:
    """Whether one of the provider's contracts carries ``target``."""
    return any(within(target, name) for contract in provider.provides for name in contract.names)


def unprovided(module: Module, targets: set[str], modules: list[Module]) -> list[str]:
    """Each imported name that falls in another module which provides contracts but not that name.

    A module inside the provider's own folder is part of it, so it may use the provider's helpers.
    """
    providers = [other for other in modules if other.provides and not within(module.name, other.name)]
    offenders = []
    for target in sorted(targets):
        owner = _owner(target, providers)
        if owner is None or within(target, module.name):
            continue
        if not _carries(owner, target):
            offenders.append(f"{module.name} imports {target}, which {owner.name} does not provide")
    return offenders


def graph_document(modules: list[Module]) -> dict[str, object]:
    """The module graph as one JSON-ready document: modules with their contracts, and labelled edges."""
    return {
        "schema": "dev-org.modules.v1",
        "modules": [
            {
                "name": module.name,
                "provides": [
                    {
                        "contract": contract.name,
                        "version": contract.version,
                        "form": contract.form,
                        "names": list(contract.names),
                        "file": contract.file,
                    }
                    for contract in module.provides
                ],
                "uses_declared": module.uses is not None,
            }
            for module in modules
        ],
        "edges": [
            {"from": module.name, "to": use.module, "contract": use.contract, "version": use.version}
            for module in modules
            for use in module.uses or ()
        ],
    }


def graph_lines(modules: list[Module]) -> list[str]:
    """The module graph as a person reads it: each module, what it provides, then its uses."""
    lines = [f"MODULES {len(modules)}"]
    for module in modules:
        lines.append(module.name)
        for contract in module.provides:
            names = ", ".join(contract.names)
            lines.append(f"  provides {contract.name}@{contract.version} ({contract.form}): {names}")
        if module.uses is None:
            lines.append("  uses (not yet declared)")
        lines.extend(f"  -> {use.module} [{use.label}]" for use in module.uses or ())
    return lines


def modules_root(checkout: Path) -> Path:
    """Where the modules are declared: a Rust crate's own source, or a Python project's ``src``.

    A folder with a ``Cargo.toml`` and no ``pyproject.toml`` is a Rust project, by
    the same rule ``dev-org quality`` uses; its ``module.toml`` files sit in the
    crate's ``mod`` folders. Any other checkout is a Python project whose modules
    live under its ``src`` folder, or at its root when there is no ``src`` (issue #4609).
    """
    if quality_reading.is_rust(checkout):
        return quality_reading.rust_source(checkout)
    src = checkout / "src"
    return src if src.is_dir() else checkout


def print_files(folder: Path) -> int:
    """Print a folder's files, each with its first sentence, the way the brief lists them (issue #4317)."""
    if not folder.is_dir():
        cli_shell.result(f"no folder {folder}")
        return 1
    cli_shell.result(f"FILES {folder.as_posix().rstrip('/')}/")
    for line in folder_files.file_lines(folder):
        cli_shell.result(line)
    return 0


def modules(args: argparse.Namespace) -> int:
    """The module graph: each module, the contracts it provides, and each use labelled with its contract.

    ``--json`` prints the same graph as one ``dev-org.modules.v1`` document.
    Run in a Rust project, it reads that crate's modules instead of dev-org's own.
    With a folder, it lists that folder's files instead, as a delivery's brief does.
    """
    folder = getattr(args, "folder", None)
    if folder:
        return print_files(Path(folder))
    found = read_modules(modules_root(Path.cwd()))
    if getattr(args, "json", False):
        cli_shell.result(json.dumps(graph_document(found)))
        return 0
    for line in graph_lines(found):
        cli_shell.result(line)
    return 0


__all__ = [
    "MODULE_FILE",
    "Contract",
    "Module",
    "Use",
    "allowed_names",
    "contract_problems",
    "graph_document",
    "graph_lines",
    "modules",
    "modules_root",
    "parse_use",
    "print_files",
    "read_module",
    "read_modules",
    "unprovided",
    "within",
]
