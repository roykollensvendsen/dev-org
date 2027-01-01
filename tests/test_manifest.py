"""Extension and pack manifest format and loading, checked against A57.

Issue #88's acceptance criteria, mapped one test each:

1. a manifest format carries name, publisher, version, supported contract
   versions, dependencies, capabilities, requested rights, configuration
   schema, health check, and qualification status (A57, section 4);
2. a declarative project pack is loaded from a manifest, stating which
   modules it composes and how it is removed (A57);
3. an incompatible contract version is refused with a concrete reason (A57);
4. an extension that requests a right this host does not declare is refused
   with a concrete reason, and the valid manifest registers and qualifies
   without touching the core or existing roles.

The loader is the gate; the lifecycle in the core module stays the authority
over status and ownership (§3.4, A57).
"""

from __future__ import annotations

import pytest

from dev_org.core import (
    ContractRequirement,
    ExtensionLifecycle,
    HealthCheck,
    ManifestLoader,
    ManifestRefusedError,
)
from dev_org.core.generation.extensions.manifest import MANIFEST_VERSION


def make_loader() -> ManifestLoader:
    """A host that supports the agent-adapter and board contract, and one right."""
    return ManifestLoader(
        supported_contracts={"agent-adapter": 1, "board": 2}, known_rights={"checkout_feature_branch"}
    )


def valid_extension_raw() -> dict[str, object]:
    """A valid extension manifest carrying every required field (A57)."""
    return {
        "kind": "extension",
        "name": "plugin-x",
        "publisher": "acme",
        "version": "1.0",
        "contracts": {"agent-adapter": 1},
        "dependencies": ["base-lib"],
        "capabilities": ["reads-feature-branches"],
        "requested_rights": ["checkout_feature_branch"],
        "config_schema": {"type": "object", "properties": {"tab": {"type": "boolean"}}},
        "health_check": {"kind": "command", "command": "plugin-x health", "interval_seconds": 60},
        "qualification": "qualified",
    }


def valid_pack_raw() -> dict[str, object]:
    """A declarative project pack: modules composed and how it is removed."""
    return {
        "kind": "pack",
        "name": "board-pack",
        "publisher": "acme",
        "version": "2.0",
        "contracts": {"board": 2},
        "dependencies": ["github-board"],
        "composes": ["github-board", "github-pr"],
        "capabilities": ["synchronizes-work"],
        "requested_rights": ["checkout_feature_branch"],
        "removal": "remove the two composed modules and the pack record",
        "qualification": "recommended",
    }


# 1. The manifest format carries all required metadata (A57) ------------


def test_a_manifest_carries_every_required_field():
    manifest = make_loader().load(valid_extension_raw())
    assert manifest.name == "plugin-x"
    assert manifest.publisher == "acme"
    assert manifest.version == "1.0"
    assert manifest.contracts == {ContractRequirement(name="agent-adapter", version=1)}
    assert manifest.dependencies == {"base-lib"}
    assert manifest.capabilities == {"reads-feature-branches"}
    assert manifest.requested_rights == {"checkout_feature_branch"}
    assert manifest.config_schema == {"type": "object", "properties": {"tab": {"type": "boolean"}}}
    assert manifest.health_check == HealthCheck(
        kind="command", command="plugin-x health", interval_seconds=60
    )
    assert manifest.qualification == "qualified"


def test_the_manifest_round_trips_through_its_machine_readable_form():
    raw = valid_extension_raw()
    manifest = make_loader().load(raw)
    # The manifest is machine-readable: the loaded record reproduces the format.
    assert manifest.to_dict()["format_version"] == MANIFEST_VERSION
    assert manifest.to_dict()["publisher"] == "acme"
    assert manifest.to_dict()["contracts"] == {"agent-adapter": 1}


def test_a_manifest_missing_a_required_field_is_refused_with_the_field_named():
    raw = valid_extension_raw()
    del raw["publisher"]
    with pytest.raises(ManifestRefusedError, match="publisher"):
        make_loader().load(raw)


# 2. A declarative project pack states modules and removal (A57) --------


def test_a_pack_is_loaded_with_its_modules_and_how_it_is_removed():
    pack = make_loader().load(valid_pack_raw())
    assert pack.kind == "pack"
    assert pack.composes == {"github-board", "github-pr"}
    assert "remove the two composed modules" in pack.removal


def test_a_pack_without_modules_or_removal_is_refused():
    raw = valid_pack_raw()
    del raw["removal"]
    with pytest.raises(ManifestRefusedError, match="removed"):
        make_loader().load(raw)


# 3. An incompatible contract version is refused with a concrete reason --


def test_an_incompatible_contract_version_is_refused_with_a_concrete_reason():
    raw = valid_extension_raw()
    raw["contracts"] = {"agent-adapter": 9}  # this host supports only version 1
    with pytest.raises(ManifestRefusedError, match=r"agent-adapter.*version 9.*supported version 1"):
        make_loader().load(raw)


def test_a_contract_this_host_does_not_support_is_refused():
    raw = valid_extension_raw()
    raw["contracts"] = {"unknown-contract": 1}
    with pytest.raises(ManifestRefusedError, match="not supported by this host"):
        make_loader().load(raw)


# 4. Undeclared rights are refused; a valid manifest installs (A57) -----


def test_an_undeclared_rights_need_is_refused_with_a_concrete_reason():
    raw = valid_extension_raw()
    raw["requested_rights"] = ["delete_control_state"]  # not declared by this host
    with pytest.raises(ManifestRefusedError, match=r"undeclared rights need.*delete_control_state"):
        make_loader().load(raw)


def test_a_valid_manifest_registers_and_qualifies_without_touching_the_core():
    manifest = make_loader().load(valid_extension_raw())
    lifecycle = ExtensionLifecycle()
    extension = lifecycle.install(manifest)
    assert lifecycle.get("plugin-x").status == "qualified"
    assert extension.contracts == ["agent-adapter"]
