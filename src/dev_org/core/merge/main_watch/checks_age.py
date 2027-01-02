"""Say when main's last finished check run is old (issue #6955).

On 2 January main went forty minutes without a finished run: every run was
cancelled by the next merge, and the loop judged main by a red run from
before the fix. Each look the watch finds main's newest finished run, and when
it is older than :data:`STALE_AFTER` it journals ``main.checks_stale`` with
that run's time, so ``dev-org status`` can name the age.
"""

from __future__ import annotations

import datetime as dt
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Sequence

    from dev_org.model.results.main_runs import MainRun

#: The event a look writes while main's last finished run is old.
CHECKS_STALE = "main.checks_stale"
#: A last finished run older than this is named.
STALE_AFTER = dt.timedelta(minutes=30)


def last_finished(runs: Sequence[MainRun]) -> MainRun | None:
    """Main's newest run that passed or failed; a cancelled run finished nothing."""
    return max((run for run in runs if run.verdict), key=lambda run: run.finished, default=None)


def stale_record(runs: Sequence[MainRun], now: dt.datetime) -> dict[str, object] | None:
    """The ``main.checks_stale`` record when the last finished run is older than the bound, else None."""
    newest = last_finished(runs)
    if newest is None or now - newest.finished <= STALE_AFTER:
        return None
    minutes = int((now - newest.finished).total_seconds() // 60)
    return {"last_finished": newest.finished.isoformat(), "sha": newest.sha, "minutes": minutes}
