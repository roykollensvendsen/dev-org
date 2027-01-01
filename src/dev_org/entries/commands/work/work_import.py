"""Read a dev-org.work.v2 task file into an empty dev-org (issue #4328).

``dev-org import FILE`` reads the file an export wrote, with every task's own
ID, text, priority, status, labels, dependencies, author and tracker numbers,
and saves each task through the store's narrow task contract. It refuses,
before anything is written, a file in another format, a file with a
dependency on a task it does not hold, and a store that already holds tasks.
The reading and saving are in ``work_import_wiring``; the handler that prints
the result is ``backup.import_tasks``, beside the backup, since an export is a
kept copy this reads back.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.entries.cli import durable_store
from dev_org.service.board import work_import_wiring
from dev_org.service.loop import cli_errors

if TYPE_CHECKING:
    from dev_org.foundation.state.store import BacklogStore


def import_file(file: str | None) -> int:
    """Read the typed file into dev-org's own store; the number of tasks saved.

    Raises the command's error for a file that cannot be imported, an
    unreachable store, or a store that already holds tasks.
    """
    tasks = work_import_wiring.read(file)
    store: BacklogStore | None = durable_store.open_store()
    if store is None:
        raise cli_errors.log_unreadable()
    return work_import_wiring.save(store, tasks)
