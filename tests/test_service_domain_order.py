"""The loop, the delivery and the machine choice import no later service domain (issue #6439).

The folder plan of ADR-DEV-047 orders the service layer's domains settings,
hosts, journal, loop, delivery, board; a sideways import points to an earlier
domain. The board wiring imports only hosts and adapters, so its row sits in
the hosts domain, and the rented machines' trace facts moved out of the
delivery package to the trace readers of the state layer.
"""

from __future__ import annotations

import pathlib
import tomllib

from dev_org.entries.commands import modules as module_map

SRC = pathlib.Path(__file__).resolve().parents[1] / "src" / "dev_org"
RENAMES = tomllib.loads((SRC / "core" / "observe" / "quality" / "quality" / "renames.toml").read_text())[
    "renames"
]
#: The measured modules by their names after the move.
MEASURED = frozenset(RENAMES.values())
#: The service layer's domains, bottom first (ADR-DEV-047).
ORDER = (
    "service.settings",
    "service.hosts",
    "service.journal",
    "service.loop",
    "service.delivery",
    "service.board",
)
#: The importers the issue names.
IMPORTERS = (
    "service.loop.service",
    "service.loop.entry_service",
    "service.delivery.delivery_wiring",
    "service.hosts.machines_choice",
)


def _measured(target: str) -> str | None:
    """The measured module (a new name in the rename table) a dotted import name falls in, longest first."""
    parts = target.removeprefix("dev_org.").split(".")
    for n in range(len(parts), 0, -1):
        key = ".".join(parts[:n])
        if key in MEASURED:
            return key
    return None


def _imported_modules(module: str) -> set[str]:
    """The measured modules one module file imports."""
    path = SRC.joinpath(*module.split(".")).with_suffix(".py")
    return {key for target in module_map.dev_org_targets(path) if (key := _measured(target))}


def _domain(module: str) -> int | None:
    """Where a module's row falls in the service order, or None outside the service layer."""
    found = [i for i, name in enumerate(ORDER) if module.startswith(f"{name}.")]
    return found[0] if found else None


def _later_imports(importer: str) -> list[str]:
    """The service modules ``importer`` reaches that sit in a later domain than its own."""
    own = _domain(importer)
    assert own is not None, importer
    return sorted(t for t in _imported_modules(importer) if (d := _domain(t)) is not None and d > own)


def test_the_loop_delivery_and_machine_choice_import_no_later_domain() -> None:
    """AC1: no edge to board wiring or to the attempts package points up the domain order."""
    assert {importer: _later_imports(importer) for importer in IMPORTERS} == {i: [] for i in IMPORTERS}
    assert "service.delivery.attempts" not in _imported_modules("service.hosts.machines_choice")
    assert _domain("service.hosts.board_wiring") == ORDER.index("service.hosts")
