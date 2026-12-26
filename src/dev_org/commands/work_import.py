"""Read a dev-org.work.v2 task file into an empty dev-org (issue #4328).

``dev-org import FILE`` reads the file an export wrote, with every task's own
ID, text, priority, status, labels, dependencies, author and tracker numbers,
and saves each task through the store's narrow task contract. It refuses,
before anything is written, a file in another format, a file with a
dependency on a task it does not hold, and a store that already holds tasks.
The handler that prints the result is ``backup.import_tasks``, beside the
backup, since an export is a kept copy this reads back.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

from dev_org import cli_errors, hub_store
from dev_org.commands import durable_store
from dev_org.gateway import migration

if TYPE_CHECKING:
    from dev_org.state.models import BacklogTask
    from dev_org.state.store import BacklogStore

#: Who the store records as having saved the imported tasks.
IMPORTED_BY = "dev-org import"

#: The next step every refused file names.
NEXT = "dev-org import FILE"


def import_file(file: str | None) -> int:
    """Read the typed file into dev-org's own store; the number of tasks saved.

    Raises the command's error for a file that cannot be imported, an
    unreachable store, or a store that already holds tasks.
    """
    tasks = _read(file)
    store: BacklogStore | None = durable_store.open_store()
    if store is None:
        raise cli_errors.log_unreadable()
    return import_into(store, tasks)


def import_into(store: BacklogStore, tasks: list[BacklogTask]) -> int:
    """Save the tasks into the store, or the command's error for a refused store."""
    try:
        return migration.import_work_v2(store, tasks, by=IMPORTED_BY, at=datetime.now(UTC))
    except migration.ImportRefusedError as refused:
        raise cli_errors.wrong_state(
            "the import was refused", why=str(refused), next_step="import into an empty dev-org"
        ) from None
    except hub_store.UNREACHABLE as error:
        raise cli_errors.unreachable(
            "the stored tasks cannot be read", why=str(error)[:200], next_step="dev-org doctor"
        ) from None


def _read(file: str | None) -> list[BacklogTask]:
    """The tasks in the typed file, or the command's error for a file that cannot be imported."""
    if not file:
        raise cli_errors.usage("dev-org import needs a file", next_step=NEXT)
    try:
        return migration.read_work_v2(Path(file))
    except OSError as error:
        why = error.strerror or str(error)
        raise cli_errors.usage(f"{file} cannot be read", why=why, next_step=NEXT) from None
    except ValueError as refused:  # a refused file, broken JSON, or a task that does not validate
        raise cli_errors.usage("the file was refused", why=str(refused)[:300], next_step=NEXT) from None
