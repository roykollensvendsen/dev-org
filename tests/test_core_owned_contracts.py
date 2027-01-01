"""The plan for moving the adapter contracts into the core stays true (issue #3371).

ADR-DEV-043 says the core owns the contracts its adapters fulfil, and lists
every module that moves. These tests compare its tables with the imports in
the code, so a new core import of an adapter layer cannot appear without the
record saying what becomes of it.
"""

from __future__ import annotations

import ast
import pathlib
import re
import tomllib

ROOT = pathlib.Path(__file__).resolve().parents[1]
SRC = ROOT / "src" / "dev_org"
DECISIONS = ROOT / "decisions"
RECORD = DECISIONS / "ADR-DEV-043-core-owns-adapter-contracts.md"
AMENDED = DECISIONS / "ADR-DEV-012-core-depends-on-contracts-not-concretes.md"
MODULE_MAP = ROOT / "docs" / "design" / "module-map.md"
#: The contracts' folder as the record names it, from before the layer folders of ADR-DEV-047.
RECORD_HOME = "core/adapter_contracts/"
NEW_HOME = "model/contracts/adapter_contracts/"
#: The packages that hold adapters, which the core stops importing, as the record names them.
ADAPTER_LAYERS = ("agents", "gateway", "providers", "runtime")
#: Where the adapter packages sit now, below ``src/dev_org`` (ADR-DEV-047).
ADAPTER_FOLDERS = ("adapters.agents", "adapters.gateway", "adapters.machines")
#: The old measured name of each module and its name in the layer folders.
RENAMES: dict[str, str] = tomllib.loads(
    (SRC / "core" / "observe" / "quality" / "quality" / "renames.toml").read_text(encoding="utf-8")
)["renames"]


def now(path: str) -> str:
    """A file or folder the record names, as it is called after the layer-folder move."""
    parts = path.removesuffix("/").removesuffix(".py").split("/")
    for size in range(len(parts), 0, -1):
        old = ".".join(parts[:size])
        if old in RENAMES:
            parts = [*RENAMES[old].split("."), *parts[size:]]
            break
    moved = "/".join(parts)
    return moved + "/" if path.endswith("/") else moved + ".py" * path.endswith(".py")


def _section(path: pathlib.Path, heading: str) -> str:
    """The text under ``heading``, down to the next heading of its level or above."""
    level = len(heading) - len(heading.lstrip("#"))
    after = path.read_text(encoding="utf-8").split(f"\n{heading}\n", 1)[1]
    return re.split(rf"^#{{1,{level}}} ", after, maxsplit=1, flags=re.MULTILINE)[0]


def _rows(text: str) -> list[list[str]]:
    """The body rows of the one table in ``text``, each cell without its code marks."""
    lines = [line for line in text.splitlines() if line.startswith("|")]
    return [[cell.strip().strip("`") for cell in line.strip("|").split("|")] for line in lines[2:]]


def _moves() -> list[list[str]]:
    return _rows(_section(RECORD, "### What moves, in delivery order"))


def _others() -> list[list[str]]:
    return _rows(_section(RECORD, "### Core imports that are not contracts"))


def _targets(path: pathlib.Path) -> set[str]:
    """Every dotted name ``path`` imports, wherever the import stands."""
    found: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            found.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            found.update(f"{node.module}.{alias.name}" for alias in node.names)
    return found


def _file_of(target: str) -> str:
    """The source file a dotted ``dev_org`` name comes from, as the record writes it."""
    parts = target.split(".")[1:]
    # The last part may be a class or a function inside the module, not a file.
    for size in range(len(parts), 0, -1):
        name = "/".join(parts[:size])
        if (SRC / f"{name}.py").is_file():
            return f"{name}.py"
        if (SRC / name / "__init__.py").is_file():
            return f"{name}/__init__.py"
    return f"{parts[0]}/__init__.py"


def adapter_files(core: pathlib.Path) -> set[str]:
    """The adapter-layer files the code under ``core`` imports."""
    layers = tuple(f"dev_org.{layer}." for layer in ADAPTER_FOLDERS)
    targets = {
        target
        for path in core.rglob("*.py")
        if "tests" not in path.relative_to(core).parts
        for target in _targets(path)
    }
    return {_file_of(target) for target in targets if f"{target}.".startswith(layers)}


def test_the_record_gives_the_core_the_contracts_and_says_why_not_otherwise() -> None:
    """Criterion 1: the owner, the folder, and each rejected option with its reason."""
    decision = " ".join(_section(RECORD, "## Decision").split())
    assert "The core owns the contracts adapters fulfil." in decision
    assert f"`src/dev_org/{RECORD_HOME}`" in decision
    assert now(RECORD_HOME) == NEW_HOME

    options = _section(RECORD, "## Options considered").split("\n- ")[1:]
    rejected = [" ".join(option.split()) for option in options if "Rejected" in option]
    assert len(rejected) == len(options) - 1, "every option but the chosen one is rejected"
    without_reason = [option for option in rejected if not re.search(r"Rejected[^:]*: \S+", option)]
    assert without_reason == []


def test_the_record_defines_called_contracts_in_the_core_for_adapters_to_import() -> None:
    """Issue #3388, criterion 1: where a contract is defined, who imports it, and the end state."""
    decision = " ".join(_section(RECORD, "## Decision").split())
    assert "A contract the core calls is defined in the core, and adapters import it from there." in decision
    after_the_moves = decision.split("When the last move has landed, the core imports nothing from ")[1]
    sentence = after_the_moves.split(". ")[0]
    assert [layer for layer in ADAPTER_LAYERS if f"`{layer}/`" not in sentence] == []


def test_the_record_names_the_modules_their_layer_and_how_long_an_old_address_lives() -> None:
    """Issue #3388, criterion 2: three modules, core-common, and a re-export until the last reader."""
    context = _section(RECORD, "## Context")
    named = set(re.findall(r"`dev_org\.([a-z_.]+)`", context))
    files = {name.replace(".", "/") + ".py" for name in named}
    assert files == {row[1] for row in _moves()}
    old_paths = {name for name in named if (SRC / now(name.replace(".", "/") + ".py")).is_file()}
    assert old_paths == {"agents.protocol", "gateway.protocol"}, "an old address outlived its last reader"

    decision = " ".join(_section(RECORD, "## Decision").split())
    assert "places that folder in `core-common`" in decision
    assert "no import points upward" in decision
    assert "becomes a re-export" in decision
    assert "It stays until its last reader has moved" in decision


def test_the_record_lists_every_protocol_module_the_core_imports_in_order() -> None:
    """Criterion 2: no core import of an adapter layer is missing, and ADR-DEV-012 is amended."""
    moves = _moves()
    assert [row[0] for row in moves] == [str(step) for step in range(1, len(moves) + 1)]
    assert [row for row in moves if not row[3].startswith(RECORD_HOME)] == []

    listed = {now(row[1]) for row in moves} | {now(row[0]) for row in _others()}
    unlisted = adapter_files(SRC / "core") - listed
    assert unlisted == set(), f"ADR-DEV-043 does not say where these core imports go: {unlisted}"

    assert "amends ADR-DEV-012" in " ".join(_section(RECORD, "## Status").split())
    assert RECORD.name in _section(AMENDED, "## Status")


def test_the_older_record_says_which_part_is_replaced_and_the_index_lists_the_new_one() -> None:
    """Issue #3388, criterion 3: the replaced part, the link, and the row in the index."""
    status = " ".join(_section(AMENDED, "## Status").split())
    link = f"[ADR-DEV-043]({RECORD.name})"
    assert link in status
    replaced = status.split("replaces one part of this record: ")[1].split(". ")[0]
    assert "the core imports its contracts from the adapter layers" in replaced
    assert "The rest of this record is not replaced." in status

    index = (DECISIONS / "README.md").read_text(encoding="utf-8")
    assert len([line for line in index.splitlines() if line.startswith(f"| {link} |")]) == 1


def test_each_listed_module_is_still_at_its_old_or_its_new_place() -> None:
    """A renamed module would leave the plan pointing at nothing."""
    gone = [
        row[1] for row in _moves() if not ((SRC / now(row[1])).is_file() or (SRC / now(row[3])).is_file())
    ]
    assert gone == []


def test_the_module_map_links_the_record_from_its_section_on_layers() -> None:
    """Criterion 3: the link stands with the order of the layers and leads to the record."""
    layers = _section(MODULE_MAP, "## Proposed modules")
    assert "Layers keep their order" in layers
    links = re.findall(r"\[ADR-DEV-043\]\(([^)]+)\)", layers)
    assert [(MODULE_MAP.parent / link).resolve() for link in links] == [RECORD]


def test_a_new_core_import_of_an_adapter_is_found(tmp_path: pathlib.Path) -> None:
    """Both import forms are read, and an import of the core's own code is left out."""
    (tmp_path / "merge").mkdir()
    (tmp_path / "a.py").write_text("from dev_org.adapters.gateway.local import LocalBoard\n")
    (tmp_path / "merge" / "b.py").write_text(
        "from dev_org.model.names import labels\ndef f():\n    import dev_org.adapters.machines.runtime.podman\n"
    )
    (tmp_path / "c.py").write_text("from dev_org.adapters.agents import AgentAdapter, registry\n")
    assert adapter_files(tmp_path) == {
        "adapters/agents/__init__.py",
        "adapters/agents/registry.py",
        "adapters/gateway/local.py",
        "adapters/machines/runtime/podman.py",
    }
