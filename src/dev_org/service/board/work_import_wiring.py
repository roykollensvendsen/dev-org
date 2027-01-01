"""Read a dev-org.work.v2 task file and save it into an empty store (issue #4328).

``dev-org import FILE`` reads the file an export wrote and saves each task
through the store's narrow task contract. The reading and the checks live in
the gateway's migration module, beside the export that writes the file. This
use case in the service layer, like ``session_history_wiring``, calls them and
turns a refusal into the command's error, so the commands never import the
gateway (ADR-DEV-012).
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

from dev_org.adapters.gateway import migration
from dev_org.service.hosts import hub_store
from dev_org.service.loop import cli_errors

if TYPE_CHECKING:
    from dev_org.foundation.state.models import BacklogTask
    from dev_org.foundation.state.store import BacklogStore

#: Who the store records as having saved the imported tasks.
IMPORTED_BY = "dev-org import"

#: The next step every refused file names.
NEXT = "dev-org import FILE"


def read(file: str | None) -> list[BacklogTask]:
    """The tasks in the typed file, or the command's error for a file that cannot be imported."""
    if not file:
        msg = "dev-org import needs a file"
        raise cli_errors.usage(msg, next_step=NEXT)
    try:
        return migration.read_work_v2(Path(file))
    except OSError as error:
        msg = f"{file} cannot be read"
        raise cli_errors.usage(msg, why=error.strerror or str(error), next_step=NEXT) from None
    except ValueError as refused:  # a refused file, broken JSON, or a task that does not validate
        msg = "the file was refused"
        raise cli_errors.usage(msg, why=str(refused)[:300], next_step=NEXT) from None


def save(store: BacklogStore, tasks: list[BacklogTask]) -> int:
    """Save the tasks into an empty store; the number saved, or the command's error."""
    try:
        return migration.import_work_v2(store, tasks, by=IMPORTED_BY, at=datetime.now(UTC))
    except migration.ImportRefusedError as refused:
        msg, step = "the import was refused", "import into an empty dev-org"
        raise cli_errors.wrong_state(msg, why=str(refused), next_step=step) from None
    except hub_store.UNREACHABLE as error:
        msg = "the stored tasks cannot be read"
        raise cli_errors.unreachable(msg, why=str(error)[:200], next_step="dev-org doctor") from None


__all__ = ["IMPORTED_BY", "read", "save"]
