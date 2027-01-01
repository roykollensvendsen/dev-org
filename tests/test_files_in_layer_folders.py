"""Every tracked source file sits in a layer folder, or is a named root file (issue #6686).

The move of ADR-DEV-047 put each module in a domain folder of one of six layer
folders. A branch cut before it can bring an old folder back with a new file,
and git sees no conflict: PR #6665 would have added a test in
``src/dev_org/core/views/tests/``. That path starts with a layer folder, so the
folder below the layer is judged too: it must be a domain folder, which is one
with a ``module.toml``, or the layer's own ``tests``.
"""

from __future__ import annotations

import subprocess
import tomllib
from pathlib import Path
from typing import TYPE_CHECKING

from tests._layer_folders import DECLARED_USES, LAYERS, TESTS

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

ROOT = Path(__file__).resolve().parents[1]
SRC = "src/dev_org/"
#: The files that stay outside the layer folders, each on purpose.
ROOT_FILES = frozenset({"__init__.py", "cli.py", "py.typed", "schemas/dev-org.view.v1.json"})
#: Where each module went in the move: its dotted name before, and its dotted place after.
RENAMES: dict[str, str] = tomllib.loads(
    (ROOT / SRC / "core/observe/quality/quality/renames.toml").read_text(encoding="utf-8")
)["renames"]


def tracked_files() -> list[str]:
    """Every tracked file under the package, relative to it."""
    listed = subprocess.run(
        ["git", "ls-files", "-z", "--", SRC], cwd=ROOT, capture_output=True, text=True, check=True
    )
    return [path.removeprefix(SRC) for path in listed.stdout.split("\0") if path]


def domain_folders(files: Iterable[str]) -> set[str]:
    """The domain folders, as ``layer/domain``: those with a ``module.toml`` of their own."""
    split = (path.split("/") for path in files)
    return {"/".join(parts[:2]) for parts in split if parts[2:] == [DECLARED_USES]}


def is_placed(path: str, domains: set[str]) -> bool:
    """Whether ``path`` is a named root file or sits where a layer folder may hold it."""
    if path in ROOT_FILES:
        return True
    layer, *inner = path.split("/")
    if layer not in LAYERS or not inner:
        return False
    return inner == ["__init__.py"] or (len(inner) > 1 and _is_domain(layer, inner[0], domains))


def _is_domain(layer: str, folder: str, domains: set[str]) -> bool:
    return folder == TESTS or f"{layer}/{folder}" in domains


def new_home(path: str, renames: Mapping[str, str]) -> str:
    """Where the old module that ``path`` belongs to lives now, or the choice of layers when unknown."""
    parts = path.removesuffix(".py").split("/")
    for end in range(len(parts), 0, -1):
        place = renames.get(".".join(parts[:end]))
        if place is not None:
            return f"its old module now lives in {SRC}{place.replace('.', '/')}"
    return f"put it in a domain folder of one of the layers {', '.join(LAYERS)}"


def misplaced(files: Iterable[str], renames: Mapping[str, str]) -> list[str]:
    """One line for each file outside the layer folders: the file, and where it belongs."""
    files = list(files)
    domains = domain_folders(files)
    return [f"{SRC}{path}: {new_home(path, renames)}" for path in files if not is_placed(path, domains)]


def test_every_tracked_file_sits_in_a_layer_folder() -> None:
    found = misplaced(tracked_files(), RENAMES)
    assert found == [], "files outside the layer folders (ADR-DEV-047):\n" + "\n".join(found)


def test_a_file_in_an_old_folder_is_refused_with_its_new_home() -> None:
    old = ["core/views/tests/test_new.py", "commands/audit.py", "cli_shell.py", "core/user_new.py"]
    found = misplaced([*tracked_files(), *old], RENAMES)
    assert found == [
        (
            "src/dev_org/core/views/tests/test_new.py: "
            "its old module now lives in src/dev_org/core/observe/views/views"
        ),
        f"src/dev_org/commands/audit.py: {new_home('commands/audit.py', RENAMES)}",
        "src/dev_org/cli_shell.py: its old module now lives in src/dev_org/entries/cli/cli_shell",
        (
            "src/dev_org/core/user_new.py: put it in a domain folder of one of the layers "
            "foundation, model, adapters, core, service, entries"
        ),
    ]
    assert "src/dev_org/entries/commands/" in found[1]


def test_each_named_root_file_is_tracked() -> None:
    assert set(tracked_files()) >= ROOT_FILES
