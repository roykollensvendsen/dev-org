"""Where a file sits says what it may import: the layer folders of ADR-DEV-047.

The source moves into six layer folders, bottom first, each holding domain
folders. A file in a layer folder may import its own layer or a lower one,
never a higher one. A file in one domain folder may import a sibling domain
of its layer only when its folder's ``module.toml`` lists it under ``uses``.
Only folders that exist count, so the rules hold from the first moved file:
today only ``core/`` is a layer folder, and its sub-folders are its domains.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING

from dev_org.entries.commands import modules as module_map

if TYPE_CHECKING:
    import pathlib

#: The layer folders, bottom first (ADR-DEV-047, rule 1).
LAYERS = ("foundation", "model", "adapters", "core", "service", "entries")
#: The file in a domain folder that lists the sibling domains it may use (ADR-DEV-036).
DECLARED_USES = "module.toml"
#: A folder of tests is no domain, and its files are not judged.
TESTS = "tests"


@dataclass(frozen=True)
class Place:
    """The layer folder and the domain folder inside it that a module sits in."""

    layer: str
    domain: str | None

    @property
    def rank(self) -> int:
        return LAYERS.index(self.layer)

    @property
    def domain_path(self) -> str:
        return f"{self.layer}/{self.domain}"


def place_of(src: pathlib.Path, parts: tuple[str, ...]) -> Place | None:
    """The place of a module given its dotted parts below the package, or None outside the layers."""
    if not parts or parts[0] not in LAYERS or not (src / parts[0]).is_dir():
        return None
    inner = parts[1] if len(parts) > 1 else ""
    is_domain = inner not in ("", TESTS) and (src / parts[0] / inner).is_dir()
    return Place(parts[0], inner if is_domain else None)


def code_files(src: pathlib.Path) -> list[pathlib.Path]:
    """Every non-test Python file inside a layer folder."""
    found = []
    for layer in LAYERS:
        folder = src / layer
        found += [path for path in sorted(folder.rglob("*.py")) if TESTS not in path.relative_to(src).parts]
    return found


def _targets(src: pathlib.Path, path: pathlib.Path) -> list[tuple[str, Place]]:
    """Each dev_org name a file imports that sits in a layer folder, with its place."""
    package = src.name
    found = []
    for target in sorted(module_map.dev_org_targets(path)):
        place = place_of(src, tuple(target.split("."))[1:]) if module_map.within(target, package) else None
        if place is not None:
            found.append((target, place))
    return found


def _own_place(src: pathlib.Path, path: pathlib.Path) -> Place:
    place = place_of(src, path.relative_to(src).with_suffix("").parts)
    assert place is not None, path
    return place


def upward_imports(src: pathlib.Path) -> list[str]:
    """Each import from a layer folder into a higher one, as ``file: target``."""
    found = []
    for path in code_files(src):
        own = _own_place(src, path)
        found += [
            f"{path.relative_to(src)}: {target}"
            for target, place in _targets(src, path)
            if place.rank > own.rank
        ]
    return found


def _declared(src: pathlib.Path, own: Place, other: Place) -> bool:
    """Whether the importing domain folder's ``module.toml`` lists the other domain or a part of it."""
    toml = src / own.layer / str(own.domain) / DECLARED_USES
    uses = module_map.read_module(toml).uses if toml.is_file() else None
    name = f"{src.name}.{other.layer}.{other.domain}"
    return any(
        module_map.within(name, use.module) or module_map.within(use.module, name) for use in uses or ()
    )


def _is_sideways(own: Place, other: Place) -> bool:
    same_layer = other.layer == own.layer
    return same_layer and None not in (own.domain, other.domain) and other.domain != own.domain


def sideways_pairs(src: pathlib.Path) -> dict[str, bool]:
    """Each pair of sibling domain folders one imports, as ``layer/a -> layer/b``, and whether it is declared."""
    pairs: dict[str, bool] = {}
    for path in code_files(src):
        own = _own_place(src, path)
        for _, other in _targets(src, path):
            if _is_sideways(own, other):
                pairs[f"{own.domain_path} -> {other.domain_path}"] = _declared(src, own, other)
    return pairs


#: Sideways pairs no ``module.toml`` declares yet, each with its reason; the list may only shrink.
#: Seeded on 31.12.2026 with today's pairs: all 19 between the domain folders of ``core/`` are
#: declared already, so it starts empty, and the scripted move of ADR-DEV-047 writes ``uses`` lines.
SIDEWAYS_ALLOWED: dict[str, str] = {
    "core/board -> core/run": "1 import imports against the domain order, kept by the move; cut after it (ADR-DEV-047)",
    "core/generation -> core/observe": "1 import imports against the domain order, kept by the move; cut after it (ADR-DEV-047)",
    "model/slices -> model/board": "2 imports imports against the domain order, kept by the move; cut after it (ADR-DEV-047)",
}

#: Why a service domain may import a concrete adapter's name that no contract carries (issue #6677).
WIRING = "service wiring picks the concrete adapter (ADR-DEV-012); the name is in no contract yet"

#: Imports of a name a contract-providing module does not provide, as ``importer -> owner.part``,
#: each with its reason; the list may only shrink. Seeded by issue #6677, when the four service
#: domains of the folder move declared their uses and the contract check first read their code.
UNPROVIDED_ALLOWED: dict[str, str] = {
    f"dev_org.service.{importer} -> dev_org.{part}": WIRING
    for importer, parts in {
        "board": (
            "adapters.gateway.board_dir",
            "adapters.gateway.clock",
            "adapters.gateway.engine_script",
            "adapters.gateway.github_dir",
            "adapters.gateway.migration",
            "adapters.gateway.scenario",
        ),
        "delivery": (
            "adapters.agents.diagnosis_engine",
            "adapters.agents.engine_settings",
            "adapters.agents.reading_session",
            "adapters.agents.registry",
            "adapters.agents.session_history",
            "adapters.agents.session_store",
            "core.delivery.steps.delivery.DeliveryError",
            "core.delivery.steps.delivery.DeliveryRefusedError",
            "core.delivery.steps.delivery.DeliveryRunner",
            "core.delivery.steps.delivery.checks",
            "core.delivery.steps.delivery.default_worktrees_root",
            "core.delivery.steps.delivery.ensure_delivery_workspace",
            "core.delivery.steps.delivery.git_auth",
            "core.delivery.steps.delivery.make_policy",
            "core.delivery.steps.delivery.red_tests",
        ),
        "hosts": (
            "adapters.agents.ssh",
            "adapters.gateway.board_dir",
            "adapters.gateway.board_read",
            "adapters.gateway.clock",
            "adapters.gateway.dependency_reads",
            "adapters.gateway.github_dir",
            "adapters.gateway.service",
            "adapters.gateway.ssh_host",
        ),
        "journal": ("adapters.agents.move", "adapters.agents.quality_python", "adapters.agents.quality_rust"),
    }.items()
    for part in parts
}

_UNPROVIDED = re.compile(r"^(\S+) imports (\S+), which (\S+) does not provide \(.+\)$")


def unprovided_key(line: str) -> str | None:
    """The ``importer -> owner.part`` key of a contract check's refusal, or None for another line."""
    match = _UNPROVIDED.match(line)
    if match is None:
        return None
    importer, target, owner = match.groups()
    part = target.removeprefix(f"{owner}.").split(".")[0]
    return f"{importer} -> {owner}.{part}"


#: Imports into a higher layer folder, as ``file: target``, each with its reason; the list may only shrink.
#: The scripted move of ADR-DEV-047 writes the ones it finds and does not cut code to remove them.
UPWARD_ALLOWED: dict[str, str] = {
    "model/backlog/backlog_groom.py: dev_org.core.plan.groom.groom_hold.FailedProposals": "imports a higher layer, kept by the move; cut after it (ADR-DEV-047)",
}

_UNDECLARED = re.compile(r"^(\S+) \((.+?)\) imports (\S+), which it does not declare$")


def excused(src: pathlib.Path, line: str) -> bool:
    """Whether a module check's refusal is a sideways, upward or unprovided import the lists above allow.

    The refusal names the module, the file's name and the target; the file
    may sit in a folder below the module's own.
    """
    if unprovided_key(line) in UNPROVIDED_ALLOWED:
        return True
    match = _UNDECLARED.match(line)
    if match is None:
        return False
    module, file_name, target = match.groups()
    folder = "/".join(module.split(".")[1:])
    own, other = place_of(src, tuple(folder.split("/"))), place_of(src, tuple(target.split("."))[1:])
    if own is None or other is None:
        return False
    if _is_sideways(own, other):
        return f"{own.domain_path} -> {other.domain_path}" in SIDEWAYS_ALLOWED
    return other.rank > own.rank and any(
        key.startswith(f"{folder}/") and key.endswith(f"/{file_name}: {target}") for key in UPWARD_ALLOWED
    )
