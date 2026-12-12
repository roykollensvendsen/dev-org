"""The constructed-backlog regression suite (epic #198, t-GH-444).

The suite builds a backlog out of plain issue files, injects a known fault
(stale selection, a torn trace line, an open dependency, a missing ``ready``
label), runs the whole loop through the file-based board adapter
(``LocalBoard`` / ``--repo local:<dir>``), and asserts the full event trail.
Every new failure class adds exactly one scenario when its delivery lands, so
the loop's board-facing workflow is re-tested end to end as things change.
"""

from tests.backlog.runner import Trail, run_loop

__all__ = ["Trail", "run_loop"]
