"""The checks ``dev-org deliver <issue>`` makes before anything starts (DEL-R33).

This moved here from the stop command, so stopping an issue loads no board
reader and no gateway module of its own (issue #3549).
"""

from __future__ import annotations

from dev_org.entries.cli import cli_shell
from dev_org.model.board.board import wait_reasons
from dev_org.model.board.board_holds import EDITED_BY_OTHER_REASON, READY_BY_OTHER_REASON, UNTRUSTED_TEXT
from dev_org.service.hosts import board_wiring
from dev_org.service.journal.sinks.engine_refusal import NOT_READY


def refusal_code(message: str) -> str:
    """The log's reason code for a refusal: ``untrusted_text`` for DEL-R39's guard, else ``not_ready``."""
    if any(words in message for words in (READY_BY_OTHER_REASON, EDITED_BY_OTHER_REASON)):
        return UNTRUSTED_TEXT
    return NOT_READY


def guard_deliverable(number: int, *, repo: str) -> None:
    """The DEL-R33 issue checks a ``dev-org deliver`` makes before any start.

    ``dev-org deliver <issue>`` answers within five seconds because these
    checks come first (CLI-R27): the board is read, and an issue that is not
    clear to deliver is refused with the reason, so nothing starts — no
    lease, no engine session — and the operator is told which command fits
    the state instead (CLI-R28). ``wait_reasons`` names every gate at once
    (a slice not ready, an open dependency, a missing expected-files body),
    so the operator sees the whole reason, not one guess. The hub's own
    checks (doctor rows, a node that answers) stay in the service's delivery.
    """
    issues = board_wiring.fetch_open_issues(repo)
    target = next((issue for issue in issues if issue.external_id == str(number)), None)
    if target is None:
        message = f"#{number} is not on the board"
        raise cli_shell.no_such_issue(
            message,
            why="a delivery starts an issue on this board, and this number is not open here",
            next_step="dev-org status",
        )
    reasons = wait_reasons(target, peers=issues)
    if reasons:
        refused = f"#{number} was refused: {reasons[0]}"
        raise cli_shell.wrong_state(
            refused,
            why="the checks of DEL-R33 must pass before an attempt starts",
            next_step=f"dev-org show {number}",
        )
