"""No command reaches the machines layer past the core, as the quality document counts it (issue #3618).

Epic #3322 once counted commands importing the rented-machine providers and the
container runtime straight, past the core. They now ask the core's front door,
``dev_org.model.machines.machines_door``, and ``dev_org.service.hosts.machines_choice`` picks the adapter
(issue #3502). This reads the same measure ``dev-org quality --json`` prints, so
a new shortcut into the machines layer fails here, not only in the ratchet.
"""

from __future__ import annotations

from tests.test_architecture import ROOT, SRC, _dev_org_targets

from dev_org.adapters.agents.quality_python import PythonAdapter
from dev_org.core.observe.quality.quality import measure as quality
from dev_org.core.observe.quality.quality import profile as quality_profile


def test_the_quality_document_shows_no_command_shortcut_into_the_machines_layer() -> None:
    profile = quality_profile.load(ROOT)
    doc = quality.measure(SRC, adapter=PythonAdapter(), profile=profile)
    found = [
        line
        for module in doc["modules"]
        if module["layer"] == "commands"
        for line in module["shortcut_lines"]
        if profile.layer_of(line["to"]) == "machines"
    ]
    assert not found, f"a command imports the machines layer past the core again: {found}"


def test_a_shortcut_line_names_a_module_whose_layer_is_looked_up() -> None:
    """A shortcut's ``to`` is a module such as ``adapters.machines.providers``; its layer is ``machines``."""
    profile = quality_profile.load(ROOT)
    assert profile.layer_of("adapters.machines.providers") == "machines"
    assert profile.layer_of("adapters.machines.runtime") == "machines"


def test_the_rented_room_command_asks_the_front_door() -> None:
    targets = _dev_org_targets(SRC / "entries" / "commands" / "sandbox.py")
    assert any(target.startswith("dev_org.model.machines.machines_door") for target in targets)
