"""``dev-org needs``: what waits on the operator, alone (P14).

The NEEDS YOU block of the overview as a screen of its own: every item that
waits on the operator, each ending with the command that answers it. It reads
the same view model as ``dev-org status``, so the two never disagree, and
``--json`` prints that model as one ``dev-org.view.v1`` document.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

from dev_org import cli_shell, cli_view
from dev_org.commands import status as _status

if TYPE_CHECKING:
    import argparse


def needs_document(overview: _status.Overview) -> dict[str, object]:
    """The needs view as one ``dev-org.view.v1`` document."""
    body = {"project": overview.repo, **_status.needs_body(overview)}
    return cli_view.view_document("needs", read_at=overview.now, body=body)


def needs(args: argparse.Namespace) -> int:
    """What waits on the operator, each item with the command that answers it.

    ``dev-org needs`` prints the overview's NEEDS YOU block alone: the
    question, the split or the stopped delivery, oldest first. ``--json``
    prints the same items as one ``dev-org.view.v1`` document.
    """
    overview = _status.read_overview([])
    if getattr(args, "json", False):
        cli_shell.result(json.dumps(needs_document(overview)))
        return 0
    for line in _status.needs_you_lines(overview):
        cli_shell.result(line)
    return 0


__all__ = ["needs", "needs_document"]
