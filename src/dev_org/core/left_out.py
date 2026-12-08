"""What the candidate for generation 2 leaves out: capabilities that stay text.

GEN-R45: a capability stays text until it is core — core is when an example
on a page of Parts 1 to 4 needs it. Nothing else is built into the candidate,
and the record lists what was left out. OD-GEN-8 settled what generation 2
leaves out: the seven capabilities of the GEN-R45 table, plus the nine
non-daily commands of CLI-R34 that stay in generation 2, named in the help.

The record's ``Left out`` body line lists the seven capabilities (GEN-E5,
GEN-E15); the nine commands are not on that list (GEN-R45) but are still left
out of the candidate and stay only as named commands. This module owns both
lists: the record's ``left_out`` field, and the helper the help surface reads
to name the nine commands that stay.
"""

from __future__ import annotations

#: The seven capabilities of the GEN-R45 table, in the record's own order.
SEVEN_CAPABILITIES: tuple[str, ...] = (
    "worker-pools",
    "decentralized-work",
    "extension-manifests",
    "node-registry",
    "snapshot-restore",
    "knowledge-scopes",
    "web-dashboard",
)

#: The nine non-daily commands of CLI-R34 that stay in generation 2 (OD-GEN-8).
NINE_COMMANDS: tuple[str, ...] = (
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


def left_out_list() -> list[str]:
    """The record's ``left_out`` field: the seven capabilities that stay text.

    GEN-E5 and GEN-E15 keep this list as the record's own, in this order; the
    record's ``Left out`` body line counts and names them. It lists the seven
    capabilities only — the nine commands of OD-GEN-8 stay out of the field,
    as GEN-R45 says they are not on the list.
    """
    return list(SEVEN_CAPABILITIES)


def left_out_with_nine() -> list[str]:
    """Everything generation 2 leaves out: the seven capabilities and the nine commands.

    OD-GEN-8 leaves out the seven capabilities and the nine non-daily commands
    of CLI-R34. A caller that wants the full extent of what stays text — the
    help surface, a plan — reads this; the record reads :func:`left_out_list`.
    """
    return [*SEVEN_CAPABILITIES, *NINE_COMMANDS]
