#!/usr/bin/env python3
"""Warn about each new shortcut a branch adds past the core's front doors (issue #3423, epic #3322).

An interface is a part people or programs talk to: the commands, the
terminal view, the voice part and the network entries. It should reach the
core only through the service layer, its front doors. A shortcut is an
import, in an interface's source file, of a layer below the interfaces that
the repository's quality profile does not let that interface import, such as
the core itself or an adapter.

The script lists the shortcuts of the checkout and of its merge-base with
``main``, and prints one line per shortcut the checkout adds, with its file
and line. It always exits 0: the warning never fails the checks.

    python scripts/check_shortcuts.py [--base origin/main] [--root CHECKOUT]
"""

from __future__ import annotations

import argparse
import ast
import subprocess
import sys
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from dev_org.core.observe.quality.quality import profile as quality_profile
from dev_org.foundation.support.git_run import run_git

if TYPE_CHECKING:
    from collections.abc import Mapping

#: The layers that are interfaces in the core-in-the-middle drawing (epic #3322).
INTERFACES = ("commands", "tui", "voice", "api")
#: The package folder below a checkout whose imports are listed.
PACKAGE = "src/dev_org/"


@dataclass(frozen=True)
class Shortcut:
    """One import of a layer an interface may not import, where it stands."""

    file: str
    line: int
    target: str

    @property
    def key(self) -> tuple[str, str]:
        """What two checkouts compare on: the file and the module, never the moving line."""
        return self.file, self.target


def module_parts(file: str) -> list[str]:
    """The dotted name of the package file ``file``, without the ``dev_org`` prefix, as parts."""
    parts = file.removeprefix(PACKAGE).removesuffix(".py").split("/")
    return parts[:-1] if parts[-1] == "__init__" else parts


def package_of(file: str) -> list[str]:
    """The parts of the package a relative import in ``file`` starts from."""
    here = module_parts(file)
    return here if file.endswith("/__init__.py") else here[:-1]


def targets(node: ast.Import | ast.ImportFrom, package: list[str]) -> list[str]:
    """The ``dev_org`` modules ``node`` imports, without the prefix; a relative import is resolved."""
    if isinstance(node, ast.Import):
        names = [alias.name for alias in node.names]
    elif node.level:
        base = ["dev_org", *package[: len(package) - node.level + 1]]
        tails = [node.module] if node.module else [alias.name for alias in node.names]
        names = [".".join([*base, tail]) for tail in tails]
    else:
        names = [node.module or ""]
    return [name.removeprefix("dev_org.") for name in names if name.startswith("dev_org.")]


def layer_of(profile: quality_profile.Profile, module: str) -> str:
    """The layer of ``module``: the longest dotted prefix the profile names, else its default."""
    parts = module.split(".")
    for end in range(len(parts), 0, -1):
        layer = profile.members.get(".".join(parts[:end]))
        if layer is not None:
            return layer
    return profile.default_layer


def is_interface_source(file: str, profile: quality_profile.Profile) -> bool:
    """True when ``file`` is a non-test Python file of an interface layer."""
    parts = file.split("/")
    if not file.startswith(PACKAGE) or not file.endswith(".py") or "tests" in parts:
        return False
    if parts[-1].startswith("test_") or parts[-1] == "conftest.py":
        return False
    return layer_of(profile, ".".join(module_parts(file))) in INTERFACES


def file_shortcuts(file: str, text: str, profile: quality_profile.Profile) -> list[Shortcut]:
    """The shortcuts in the interface file ``file``, whose source is ``text``, at any depth."""
    layer = layer_of(profile, ".".join(module_parts(file)))
    # One interface importing another goes past no front door, so it is not a shortcut here.
    allowed = (*INTERFACES, *profile.paths.get(layer, ()))
    package = package_of(file)
    imports = [
        node
        for node in ast.walk(ast.parse(text, filename=file))
        if isinstance(node, ast.Import | ast.ImportFrom)
    ]
    return [
        Shortcut(file, node.lineno, "dev_org." + target)
        for node in imports
        for target in targets(node, package)
        if layer_of(profile, target) not in allowed
    ]


def shortcuts(sources: Mapping[str, str], profile: quality_profile.Profile) -> list[Shortcut]:
    """Every shortcut in ``sources``, a map from each interface file to its text, in file order."""
    found: list[Shortcut] = []
    for file in sorted(sources):
        found.extend(file_shortcuts(file, sources[file], profile))
    return found


def new_shortcuts(base: list[Shortcut], head: list[Shortcut]) -> list[Shortcut]:
    """The shortcuts of ``head`` beyond what ``base`` held for the same file and module."""
    left = Counter(s.key for s in base)
    added = []
    for shortcut in head:
        if left[shortcut.key]:
            left[shortcut.key] -= 1
        else:
            added.append(shortcut)
    return added


def line(shortcut: Shortcut) -> str:
    """The warning for one new shortcut."""
    return (
        f"{shortcut.file}:{shortcut.line}: new shortcut to {shortcut.target};"
        " reach it through the service layer, the core's front door, instead"
    )


def git(root: Path, *args: str) -> str:
    """The output of ``git args`` in ``root``; a failing command raises ``ValueError``."""
    code, out = run_git(root, args)
    if code:
        msg = f"git {' '.join(args)} failed with code {code}"
        raise ValueError(msg)
    return out


def head_sources(root: Path, profile: quality_profile.Profile) -> dict[str, str]:
    """The interface files of the checkout at ``root`` as they stand on disk."""
    files = (path.relative_to(root).as_posix() for path in (root / PACKAGE).rglob("*.py"))
    return {
        file: (root / file).read_text(encoding="utf-8")
        for file in files
        if is_interface_source(file, profile)
    }


def base_sources(root: Path, base: str, profile: quality_profile.Profile) -> dict[str, str]:
    """The interface files of the merge-base of ``HEAD`` and ``base``, read from git."""
    commit = git(root, "merge-base", "HEAD", base).strip()
    files = git(root, "ls-tree", "-r", "--name-only", commit, "--", PACKAGE).splitlines()
    return {
        file: git(root, "show", f"{commit}:{file}") for file in files if is_interface_source(file, profile)
    }


def warnings(root: Path, base: str) -> list[str]:
    """One line per shortcut the checkout at ``root`` adds to its merge-base with ``base``."""
    profile = quality_profile.load(root)
    old = shortcuts(base_sources(root, base, profile), profile)
    return [line(s) for s in new_shortcuts(old, shortcuts(head_sources(root, profile), profile))]


def main(argv: list[str] | None = None) -> int:
    """Print the warning lines, and a count or why none was worked out; always return 0."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--base", default="origin/main", help="the branch to compare with")
    parser.add_argument("--root", type=Path, default=Path.cwd(), help="the checkout (default: here)")
    args = parser.parse_args(argv)
    try:
        found = warnings(args.root, args.base)
    except (OSError, ValueError, SyntaxError, RuntimeError, subprocess.TimeoutExpired) as error:
        sys.stderr.write(f"The shortcuts could not be compared with {args.base}: {error}\n")
        return 0
    for text in found:
        sys.stdout.write(text + "\n")
    sys.stderr.write(f"{len(found)} new shortcut(s) past the core's front doors, against {args.base}.\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
