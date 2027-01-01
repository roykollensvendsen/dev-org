"""Extension and pack manifests: their machine-readable format and loading.

Implements issue #88 and acceptance test A57 (section 4 / 3.4): every
extension and pack is described by a machine-readable manifest carrying a
stable name and publisher, version, supported contract versions,
dependencies, capabilities, requested rights, configuration schema, health
check, and qualification status. Packs additionally state which modules they
compose and how they are removed.

Manifest loading is the gate before an extension or pack joins the
lifecycle: an incompatible contract version or an undeclared requested right
is refused with a concrete reason (A57), so nothing untrusted reaches
activation. This module holds the format and the loader; the lifecycle in
``extensions.py`` stays the authority over status and ownership.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

if TYPE_CHECKING:
    from dev_org.core.generation.extensions.extensions import ExtensionStatus

#: The manifest file format version (the machine-readable surface, A57).
MANIFEST_VERSION = 1

#: Kind of extension described by a manifest (section 3.4).
ManifestKind = Literal["extension", "pack", "recipe"]

#: The form of a manifest's health check (section 3.4).
HealthCheckKind = Literal["command", "endpoint"]

#: Required string identities every manifest must carry (A57).
REQUIRED_FIELDS: tuple[str, ...] = ("name", "publisher", "version")

#: The manifest lifecycle statuses, identical to the extension lifecycle.
VALID_QUALIFICATIONS: set[ExtensionStatus] = {
    "experimental",
    "qualified",
    "recommended",
    "deprecated",
}


@dataclass(frozen=True)
class ContractRequirement:
    """One contract the extension needs, with the version it supports.

    A contract is the interface the extension plugs into (an agent adapter,
    a board, a pack). ``version`` is the highest contract interface version
    the manifest declares it works against; the host must offer a version
    at least that far along for the install to be compatible (A57).
    """

    name: str
    version: int


@dataclass(frozen=True)
class HealthCheck:
    """How the extension reports itself healthy (section 3.4).

    A command is run locally; an endpoint is probed externally. The check is
    descriptive here: running it and acting on its result is the caller's
    job, so a failed check is isolated to the function that uses it.
    """

    kind: HealthCheckKind
    command: str = ""
    url: str = ""
    interval_seconds: int = 0


@dataclass(frozen=True)
class ExtensionManifest:
    """The loaded manifest: everything an install needs to be qualified.

    ``contracts`` holds the supported contract versions, ``composes`` the
    modules a pack puts together, and ``removal`` how the pack is taken out
    again (A57). A plain extension leaves ``composes`` and ``removal`` empty.
    """

    name: str
    publisher: str
    version: str
    contracts: frozenset[ContractRequirement]
    dependencies: frozenset[str] = frozenset()
    capabilities: frozenset[str] = frozenset()
    requested_rights: frozenset[str] = frozenset()
    config_schema: dict[str, object] | None = None
    health_check: HealthCheck | None = None
    qualification: ExtensionStatus = "experimental"
    kind: ManifestKind = "extension"
    composes: frozenset[str] = frozenset()
    removal: str = ""

    def to_dict(self) -> dict[str, object]:
        """The manifest as its machine-readable file content (A57)."""
        result: dict[str, object] = {
            "format_version": MANIFEST_VERSION,
            "kind": self.kind,
            "name": self.name,
            "publisher": self.publisher,
            "version": self.version,
            "contracts": {
                requirement.name: requirement.version
                for requirement in sorted(self.contracts, key=lambda r: r.name)
            },
            "dependencies": sorted(self.dependencies),
            "capabilities": sorted(self.capabilities),
            "requested_rights": sorted(self.requested_rights),
            "qualification": self.qualification,
        }
        if self.config_schema is not None:
            result["config_schema"] = self.config_schema
        if self.health_check is not None:
            result["health_check"] = {
                "kind": self.health_check.kind,
                "command": self.health_check.command,
                "url": self.health_check.url,
                "interval_seconds": self.health_check.interval_seconds,
            }
        if self.composes:
            result["composes"] = sorted(self.composes)
        if self.removal:
            result["removal"] = self.removal
        return result


class ManifestRefusedError(RuntimeError):
    """An install was refused: an incompatible contract or an invalid manifest.

    The message is the concrete reason a caller and a project can act on
    (A57): it names the contract and both the requested and the supported
    versions, or the malformed field.
    """


class ManifestLoader:
    """Load and validate a machine-readable manifest against this host.

    The loader knows what contract versions and rights this host supports;
    it refuses a manifest whose needs exceed them before anything is
    registered. Choosing a manifest to load and acting on the loaded result
    is the caller's job; the loader only formats and gates (section 3.4).
    """

    def __init__(
        self,
        *,
        supported_contracts: Mapping[str, int],
        known_rights: set[str],
    ) -> None:
        """Bind the loader to the host's supported contracts and declareable rights.

        ``supported_contracts`` maps a contract name to the highest interface
        version this host offers. ``known_rights`` is the set of action names
        an extension may request; anything else is an undeclared rights need.
        """
        self._supported_contracts = dict(supported_contracts)
        self._known_rights = frozenset(known_rights)

    def load(self, raw: Mapping[str, object]) -> ExtensionManifest:
        """Validate and load a manifest mapping, refusing a bad or incompatible one.

        Section 3.4 and A57: an incompatible contract version or a requested
        right this host does not declare is rejected before activation with a
        concrete explanation. A malformed or missing required field is
        likewise refused with the field named.
        """
        self._check_required(raw)
        name = self._required_string(raw, "name")
        publisher = self._required_string(raw, "publisher")
        version = self._required_string(raw, "version")
        kind = self._read_kind(raw)

        requirements = self._read_contracts(raw, owner=f"{name} {raw['publisher']} {raw['version']}")
        requested_rights = self._read_strings(raw, "requested_rights")

        self._check_contracts(requirements, owner=name)
        self._check_rights(requested_rights, owner=name)

        manifest = ExtensionManifest(
            name=name,
            publisher=publisher,
            version=version,
            contracts=requirements,
            dependencies=frozenset(self._read_strings(raw, "dependencies")),
            capabilities=frozenset(self._read_strings(raw, "capabilities")),
            requested_rights=requested_rights,
            config_schema=self._read_schema(raw),
            health_check=self._read_health_check(raw),
            qualification=self._read_qualification(raw),
            kind=kind,
            composes=frozenset(self._read_strings(raw, "composes")),
            removal=self._read_removal(raw),
        )
        self._check_pack(manifest)
        return manifest

    def _check_required(self, raw: Mapping[str, object]) -> None:
        """Refuse a manifest missing a required field or carrying a wrong type."""
        if "kind" in raw and raw["kind"] not in ("extension", "pack", "recipe"):
            msg = f"manifest kind {raw['kind']!r} is not one of extension, pack, recipe"
            raise ManifestRefusedError(msg)
        for field_name in REQUIRED_FIELDS:
            value = raw.get(field_name)
            if not isinstance(value, str) or not value:
                msg = f"manifest field '{field_name}' must be a non-empty string"
                raise ManifestRefusedError(msg)

    def _required_string(self, raw: Mapping[str, object], field_name: str) -> str:
        """Read a required string field; the caller already validated it."""
        value = raw[field_name]
        assert isinstance(value, str)  # noqa: S101 - _check_required guarantees this
        return value

    def _read_kind(self, raw: Mapping[str, object]) -> ManifestKind:
        """The manifest kind, defaulting to ``extension``."""
        value = raw.get("kind", "extension")
        if value not in ("extension", "pack", "recipe"):
            msg = f"manifest kind {value!r} is not one of extension, pack, recipe"
            raise ManifestRefusedError(msg)
        return value

    def _read_contracts(self, raw: Mapping[str, object], *, owner: str) -> frozenset[ContractRequirement]:
        """The manifest's supported contract versions, as a name-to-version map.

        The machine format binds each contract name to the version the
        extension supports, for example ``{"agent-adapter": 1}``.
        """
        value = raw.get("contracts", {})
        if not isinstance(value, Mapping):
            msg = f"manifest field 'contracts' must be a mapping of contract name to version ({owner})"
            raise ManifestRefusedError(msg)
        requirements: set[ContractRequirement] = set()
        for contract_name, version in value.items():
            if not isinstance(contract_name, str) or not isinstance(version, int) or version < 0:
                msg = f"contract {contract_name!r} must map to a non-negative integer version ({owner})"
                raise ManifestRefusedError(msg)
            requirements.add(ContractRequirement(name=contract_name, version=version))
        return frozenset(requirements)

    def _check_contracts(self, requirements: frozenset[ContractRequirement], *, owner: str) -> None:
        """Refuse a contract the host does not offer, or a version above its own."""
        for requirement in sorted(requirements, key=lambda r: r.name):
            supported = self._supported_contracts.get(requirement.name)
            if supported is None:
                msg = f"contract '{requirement.name}' requested by {owner} is not supported by this host"
                raise ManifestRefusedError(msg)
            if requirement.version > supported:
                msg = (
                    f"contract '{requirement.name}' version {requirement.version} requested by {owner} "
                    f"is incompatible with this host's supported version {supported}"
                )
                raise ManifestRefusedError(msg)

    def _check_rights(self, requested_rights: frozenset[str], *, owner: str) -> None:
        """Refuse a requested right the host does not declare (an undeclared need)."""
        undeclared = sorted(requested_rights - self._known_rights)
        if undeclared:
            msg = f"undeclared rights need by {owner}: {', '.join(undeclared)}"
            raise ManifestRefusedError(msg)

    def _read_strings(self, raw: Mapping[str, object], field_name: str) -> frozenset[str]:
        """A list of non-empty strings, or an empty set when the field is absent."""
        value = raw.get(field_name, [])
        if not isinstance(value, list):
            msg = f"manifest field '{field_name}' must be a list of strings"
            raise ManifestRefusedError(msg)
        result: set[str] = set()
        for item in value:
            if not isinstance(item, str) or not item:
                msg = f"manifest field '{field_name}' entries must be non-empty strings"
                raise ManifestRefusedError(msg)
            result.add(item)
        return frozenset(result)

    def _read_schema(self, raw: Mapping[str, object]) -> dict[str, object] | None:
        """The optional configuration schema mapping."""
        value = raw.get("config_schema")
        if value is None:
            return None
        if not isinstance(value, Mapping) or not isinstance(value, dict):
            msg = "manifest field 'config_schema' must be a mapping"
            raise ManifestRefusedError(msg)
        return dict(value)

    def _read_health_check(self, raw: Mapping[str, object]) -> HealthCheck | None:
        """The optional health check record."""
        value = raw.get("health_check")
        if value is None:
            return None
        if not isinstance(value, Mapping):
            msg = "manifest field 'health_check' must be a mapping"
            raise ManifestRefusedError(msg)
        kind = value.get("kind")
        if kind not in ("command", "endpoint"):
            msg = "manifest field 'health_check.kind' must be 'command' or 'endpoint'"
            raise ManifestRefusedError(msg)
        return HealthCheck(
            kind=kind,
            command=str(value.get("command", "")),
            url=str(value.get("url", "")),
            interval_seconds=int(value.get("interval_seconds", 0) or 0),
        )

    def _read_qualification(self, raw: Mapping[str, object]) -> ExtensionStatus:
        """The manifest's declared qualification status (A57, section 3.4)."""
        value = raw.get("qualification", "experimental")
        if value not in VALID_QUALIFICATIONS:
            msg = f"manifest qualification {value!r} is not one of {sorted(VALID_QUALIFICATIONS)}"
            raise ManifestRefusedError(msg)
        return value

    def _read_removal(self, raw: Mapping[str, object]) -> str:
        """How the pack is removed: a non-empty string only for a pack."""
        value = raw.get("removal", "")
        if not isinstance(value, str):
            msg = "manifest field 'removal' must be a string"
            raise ManifestRefusedError(msg)
        return value

    def _check_pack(self, manifest: ExtensionManifest) -> None:
        """A pack must compose modules and state how it is removed (A57)."""
        if manifest.kind != "pack":
            return
        if not manifest.composes:
            msg = f"pack {manifest.name} must state which modules it composes"
            raise ManifestRefusedError(msg)
        if not manifest.removal:
            msg = f"pack {manifest.name} must state how it is removed"
            raise ManifestRefusedError(msg)


__all__ = [
    "MANIFEST_VERSION",
    "ContractRequirement",
    "ExtensionManifest",
    "HealthCheck",
    "ManifestKind",
    "ManifestLoader",
    "ManifestRefusedError",
]
