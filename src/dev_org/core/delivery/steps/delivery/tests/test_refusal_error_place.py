"""The refusal of a delivery sits below the runner, where the board loop can name it (issue #2819)."""

from __future__ import annotations

import ast
import pathlib

from dev_org.core.delivery.steps import delivery
from dev_org.model.contracts import delivery_error

#: The board loop's own folder, whose files may not reach into the runner.
BOARD_LOOP = (
    pathlib.Path(__file__).resolve().parents[7] / "src" / "dev_org" / "core" / "board" / "loop" / "board_loop"
)
#: The delivery runner's package.
RUNNER = "dev_org.core.delivery.steps.delivery"


def _imported_names(source: str) -> set[str]:
    """Every full name a source text imports, whichever form the import takes."""
    names: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            # A relative import is resolved from the board loop's own package.
            package = ["dev_org", "core", "board", "loop", "board_loop"]
            above = package[: len(package) - node.level + 1] if node.level else []
            parts = [*above, *filter(None, [node.module])]
            names.update(".".join([*parts, alias.name]) for alias in node.names)
    return names


def _runner_imports(source: str) -> set[str]:
    """The names a source text imports from the delivery runner's package."""
    return {name for name in _imported_names(source) if f"{name}.".startswith(f"{RUNNER}.")}


def test_both_names_give_the_same_refusal_classes() -> None:
    """The shared file defines both classes, and the runner offers the very same ones."""
    assert delivery.DeliveryRefusedError is delivery_error.DeliveryRefusedError
    assert delivery.DeliveryRefusal is delivery_error.DeliveryRefusal
    assert delivery_error.DeliveryRefusedError.__module__ == "dev_org.model.contracts.delivery_error"
    assert delivery_error.DeliveryRefusal.__module__ == "dev_org.model.contracts.delivery_error"


def test_every_form_of_runner_import_is_seen() -> None:
    """The reader below catches each way to import the runner, and not its shared neighbour."""
    for line in (
        "import dev_org.core.delivery.steps.delivery",
        "from dev_org.core.delivery.steps import delivery",
        "from dev_org.core.delivery.steps.delivery import DeliveryRunner",
        "from dev_org.core.delivery.steps.delivery.errors import DeliveryError",
        "from ....delivery.steps.delivery import DeliveryRunner",
    ):
        assert _runner_imports(line), line
    assert not _runner_imports("from dev_org.model.contracts.delivery_error import DeliveryRefusedError")


def test_the_board_loop_imports_nothing_from_the_runner() -> None:
    """No file of the board loop imports from the delivery runner's package."""
    files = sorted(
        path for path in BOARD_LOOP.rglob("*.py") if "tests" not in path.relative_to(BOARD_LOOP).parts
    )
    assert files
    found = {path.name: _runner_imports(path.read_text(encoding="utf-8")) for path in files}
    assert {name: names for name, names in found.items() if names} == {}
