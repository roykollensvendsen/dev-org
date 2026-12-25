"""Name a pull request that has waited too long for the likeness check (issue #3798).

On 24 December PR #3771 waited for a person to compare its view with the
demo (``likeness:ok``) for over half an hour, and nobody was told. The merge
pass now writes down when each such wait began. After ``WAIT_LIMIT`` it
writes one ``flow.stalled`` record naming the PR and its view file, which the
needs view lists; once the wait ends, ``flow.unstalled`` takes the line off.

The wait is kept per pull request as ``<since>|<file>|<named>``, where
``named`` is ``1`` once the record was written.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, MutableMapping

    from dev_org.core.merge import PullRequest

    Record = Callable[[str, dict[str, object], str], None]

#: How long a PR may wait for the likeness check before the owner is told.
WAIT_LIMIT = timedelta(minutes=20)
#: The stall rule the needs view names the wait under.
RULE = "waits for the likeness check (likeness:ok)"


def subject(number: str, view_file: str) -> str:
    """The needs-view subject: the PR and the view file that holds it."""
    return f"PR #{number} ({view_file or 'a view file'})"


def note_wait(waits: MutableMapping[str, str], pr: PullRequest, now: datetime, record: Record) -> None:
    """Write down that ``pr`` waits for the likeness check; name it once after ``WAIT_LIMIT``."""
    since_text, _, rest = waits.get(pr.number, "").partition("|")
    view_file, _, named = rest.partition("|")
    since = _read(since_text) or now
    view_file = pr.likeness_file or view_file
    if not named and now - since >= WAIT_LIMIT:
        payload: dict[str, object] = {
            "rule": RULE,
            "subject": subject(pr.number, view_file),
            "pr": pr.number,
            "file": view_file,
            "age_seconds": int((now - since).total_seconds()),
        }
        record("flow.stalled", payload, f"PR #{pr.number} has waited for the likeness check since {since}")
        named = "1"
    waits[pr.number] = f"{since.isoformat()}|{view_file}|{named}"


def forget_ended(waits: MutableMapping[str, str], still_waiting: Iterable[str], record: Record) -> None:
    """Drop each wait that ended; a named one is taken off the needs view again."""
    keep = set(still_waiting)
    for number in [n for n in waits if n not in keep]:
        _, _, rest = waits.pop(number).partition("|")
        view_file, _, named = rest.partition("|")
        if named:
            payload: dict[str, object] = {"rule": RULE, "subject": subject(number, view_file), "pr": number}
            record("flow.unstalled", payload, f"PR #{number} no longer waits for the likeness check")


def _read(text: str) -> datetime | None:
    """A stored instant, or None when there is none."""
    try:
        return datetime.fromisoformat(text) if text else None
    except ValueError:
        return None
