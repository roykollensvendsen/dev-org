"""The interfaces reach the outside world only through the core (issue #3417, epic #3322).

An interface is a part people or programs talk to: the terminal view
(``tui/``), the voice part (``voice/``), the two network entries (``rest/``
and ``mcp/``) and the commands (``commands/``). An adapter is the code that
talks to one outside thing, and lives in ``agents/``, ``gateway/``,
``providers/`` or ``runtime/``.

The four clean interfaces must stay clean: no non-test file in them imports
an adapter, also not inside a function or for type checking only. The
command files that still import one are named below, and that list may only
shrink. The view's own tests reach the Python adapter through one helper,
``tui/tests/complexity_door.py``; the ones that do not yet are listed too.
"""

from __future__ import annotations

import ast
import pathlib

PACKAGE = pathlib.Path(__file__).resolve().parents[1] / "src" / "dev_org"

ADAPTER_PACKAGES = ("agents", "gateway", "providers", "runtime")
CLEAN_INTERFACES = ("tui", "voice", "rest", "mcp")
#: Every interface layer: the clean ones and the commands (the README drawing is checked against it).
INTERFACE_PACKAGES = ("commands", *CLEAN_INTERFACES)
#: Where each interface sits below the package, in the layer folders of ADR-DEV-047.
FOLDER_OF = {
    "commands": "entries/commands",
    "tui": "entries/tui",
    "voice": "entries/voice",
    "rest": "entries/api/rest",
    "mcp": "entries/api/mcp",
}
#: The layer folder every adapter package sits in (ADR-DEV-047).
ADAPTER_LAYER = ("dev_org", "adapters")

# Command files that import an adapter today; a file leaves this list once it
# reaches the outside world through the core instead.
COMMANDS_IMPORTING_AN_ADAPTER: frozenset[str] = frozenset()  # refill_wiring.py left it (issue #3720)


def _is_test(path: pathlib.Path) -> bool:
    return "tests" in path.parts or path.name.startswith("test_") or path.name == "conftest.py"


def _module_parts(path: pathlib.Path, root: pathlib.Path) -> list[str]:
    """The dotted name of ``path`` below ``root``, the package's own folder, as parts."""
    parts = ["dev_org", *path.relative_to(root).with_suffix("").parts]
    return parts[:-1] if parts[-1] == "__init__" else parts


def _absolute(node: ast.ImportFrom, path: pathlib.Path, root: pathlib.Path) -> list[str]:
    """The absolute names a ``from ... import`` reaches, with a relative one resolved."""
    if not node.level:
        return [node.module or ""]
    package = _module_parts(path, root)
    if path.name != "__init__.py":
        package = package[:-1]
    base = package[: len(package) - node.level + 1]
    if node.module:
        return [".".join([*base, node.module])]
    return [".".join([*base, alias.name]) for alias in node.names]


def _imported_names(node: ast.Import | ast.ImportFrom, path: pathlib.Path, root: pathlib.Path) -> list[str]:
    if isinstance(node, ast.Import):
        return [alias.name for alias in node.names]
    return _absolute(node, path, root)


def _is_adapter(name: str) -> bool:
    return tuple(name.split(".")[:2]) == ADAPTER_LAYER


def _imports(path: pathlib.Path) -> list[ast.Import | ast.ImportFrom]:
    tree = ast.parse(path.read_text(), filename=str(path))
    return [node for node in ast.walk(tree) if isinstance(node, (ast.Import, ast.ImportFrom))]


def adapter_imports(path: pathlib.Path, root: pathlib.Path = PACKAGE) -> list[str]:
    """Every import of an adapter in ``path``, as ``file:line name``, at any depth of the file."""
    found: list[str] = []
    for node in _imports(path):
        names = [name for name in _imported_names(node, path, root) if _is_adapter(name)]
        found.extend(f"{path.relative_to(root)}:{node.lineno} {name}" for name in names)
    return found


def _sources(folder: pathlib.Path) -> list[pathlib.Path]:
    return sorted(path for path in folder.rglob("*.py") if not _is_test(path))


def breaches(root: pathlib.Path, folders: tuple[str, ...]) -> list[str]:
    """The adapter imports in the non-test files of ``folders`` below ``root``."""
    found: list[str] = []
    for folder in folders:
        for path in _sources(root / FOLDER_OF.get(folder, folder)):
            found.extend(adapter_imports(path, root))
    return found


def commands_importing_an_adapter(root: pathlib.Path = PACKAGE) -> set[str]:
    """The command files, relative to ``commands/``, that import an adapter."""
    folder = root / FOLDER_OF["commands"]
    return {path.relative_to(folder).as_posix() for path in _sources(folder) if adapter_imports(path, root)}


def _machines_imports(path: pathlib.Path) -> list[str]:
    names = [name for node in _imports(path) for name in _imported_names(node, path, PACKAGE)]
    machines = [name for name in names if name.split(".")[:2] == ["dev_org", "machines"]]
    return [f"{path.relative_to(PACKAGE)} {name}" for name in machines]


def test_no_command_holds_a_shortcut_into_an_adapter() -> None:
    # The quality tool's shortcuts also count the machines adapter (issue #5027).
    found = breaches(PACKAGE, ("commands",))
    found += [line for path in _sources(PACKAGE / "entries" / "commands") for line in _machines_imports(path)]
    assert not found, "A command imports an adapter; reach it through the core instead:\n" + "\n".join(found)


def test_the_screen_voice_and_network_entries_import_no_adapter() -> None:
    found = breaches(PACKAGE, CLEAN_INTERFACES)
    listed = "\n".join(found)
    assert not found, f"An interface imports an adapter; reach it through the core instead:\n{listed}"


def test_the_list_of_commands_importing_an_adapter_only_shrinks() -> None:
    found = commands_importing_an_adapter()
    unlisted = sorted(found - COMMANDS_IMPORTING_AN_ADAPTER)
    left = sorted(COMMANDS_IMPORTING_AN_ADAPTER - found)
    assert not unlisted, f"New command files import an adapter; reach it through the core instead: {unlisted}"
    assert not left, f"These command files no longer import an adapter; take them off the list: {left}"


# Tests of the terminal view that still import an adapter; issue #3693 moved the
# last ones to ``tui/tests/complexity_door.py``. These three came into the view's
# folder when every test moved next to its module, and still import one.
VIEW_TESTS_IMPORTING_AN_ADAPTER: frozenset[str] = frozenset(
    {"test_likeness_picture_code.py", "test_likeness_same_screens.py", "test_quality_measures.py"}
)


def view_tests_importing_an_adapter(root: pathlib.Path = PACKAGE) -> set[str]:
    """The files of the view's test folder, relative to it, that import an adapter."""
    folder = root / FOLDER_OF["tui"] / "tests"
    files = sorted(folder.rglob("*.py"))
    return {path.relative_to(folder).as_posix() for path in files if adapter_imports(path, root)}


def test_the_view_s_tests_import_no_adapter_but_the_listed_ones() -> None:
    found = view_tests_importing_an_adapter()
    unlisted = sorted(found - VIEW_TESTS_IMPORTING_AN_ADAPTER)
    left = sorted(VIEW_TESTS_IMPORTING_AN_ADAPTER - found)
    assert not unlisted, f"View tests import an adapter; use tui/tests/complexity_door.py instead: {unlisted}"
    assert not left, f"These view tests no longer import an adapter; take them off the list: {left}"


def test_the_view_test_rule_catches_a_test_that_imports_an_adapter(tmp_path: pathlib.Path) -> None:
    root = tmp_path / "dev_org"
    tests = root / "entries" / "tui" / "tests"
    tests.mkdir(parents=True)
    (tests / "test_bad.py").write_text("from dev_org.adapters.agents.quality_python import complexity\n")
    (tests / "test_good.py").write_text("from dev_org.entries.tui.tests.complexity_door import complexity\n")
    assert view_tests_importing_an_adapter(root) == {"test_bad.py"}


SAMPLE = """\
from __future__ import annotations

import typing

import dev_org.adapters.agents.acp
from dev_org.adapters.gateway import GitHubAdapter
from ...adapters.machines.providers import catalogue
from ... import adapters
from dev_org.core import ExtensionLifecycle
from ..core.quality import measure

if typing.TYPE_CHECKING:
    from dev_org.adapters.gateway.protocol import Gateway


def later() -> None:
    from dev_org.adapters.agents import CodexAdapter
"""


def test_the_interface_rule_catches_a_sample_of_each_import(tmp_path: pathlib.Path) -> None:
    root = tmp_path / "dev_org"
    view = root / "entries" / "tui" / "screen.py"
    view.parent.mkdir(parents=True)
    view.write_text(SAMPLE)
    (root / "entries" / "tui" / "tests").mkdir()
    (root / "entries" / "tui" / "tests" / "test_screen.py").write_text(
        "from dev_org.adapters.agents import CodexAdapter\n"
    )
    found = breaches(root, ("tui",))
    assert found == [
        "entries/tui/screen.py:5 dev_org.adapters.agents.acp",
        "entries/tui/screen.py:6 dev_org.adapters.gateway",
        "entries/tui/screen.py:7 dev_org.adapters.machines.providers",
        "entries/tui/screen.py:8 dev_org.adapters",
        "entries/tui/screen.py:13 dev_org.adapters.gateway.protocol",
        "entries/tui/screen.py:17 dev_org.adapters.agents",
    ]
