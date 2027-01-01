"""What generation 2 leaves out: seven capabilities, and the nine commands (GEN-R45, OD-GEN-8).

The lists are the specification's own: the seven capabilities of the GEN-R45
table and the nine non-daily commands of CLI-R34. The record's ``Left out``
field reads the seven; the help surface and a plan read the full extent.
These tests pin both lists against the settled decision OD-GEN-8.
"""

from __future__ import annotations

from dev_org.core.generation.build import left_out


def test_the_seven_capabilities_are_exactly_the_gen_r45_table():
    assert set(left_out.SEVEN_CAPABILITIES) == {
        "worker-pools",
        "decentralized-work",
        "extension-manifests",
        "node-registry",
        "snapshot-restore",
        "knowledge-scopes",
        "web-dashboard",
    }
    assert len(left_out.SEVEN_CAPABILITIES) == 7


def test_the_record_field_is_the_seven_in_record_order():
    # GEN-E15 keeps this order in the record's own ``left_out`` field.
    assert left_out.left_out_list() == list(left_out.SEVEN_CAPABILITIES)


def test_the_nine_commands_are_the_non_daily_surface_of_cli_r34():
    assert left_out.NINE_COMMANDS == (
        "workload",
        "compare",
        "flow",
        "knowledge",
        "cooperate",
        "reconstruct",
        "node",
        "model",
        "roles",
    )


def test_left_out_with_nine_is_the_seven_plus_the_nine():
    assert len(left_out.left_out_with_nine()) == 7 + 9
    assert left_out.left_out_with_nine()[:7] == list(left_out.SEVEN_CAPABILITIES)
    assert left_out.left_out_with_nine()[7:] == list(left_out.NINE_COMMANDS)
