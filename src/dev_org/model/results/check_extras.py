"""The optional parts of the project the local checks install, the same as CI (DEL-R62, issue #5846).

CI installs every optional dependency group before it runs the checks. When
the local checks installed fewer, a test needing a missing group was skipped
on the hub and failed in CI, and the skip was read as a missing test (cause
A1 of epic #1277). Every local command that runs the checks takes its ``uv``
flag from here, so a group added to the project is installed by both, and
``src/dev_org/core/delivery/steps/delivery/tests/test_check_matches_ci.py`` fails when CI's workflow says
otherwise.
"""

from __future__ import annotations

#: The ``uv`` flag that installs the optional groups, as ``uv sync`` in CI does.
EXTRAS_FLAG = "--all-extras"

#: ``uv run`` with the same optional groups installed as CI's checks.
UV_RUN = f"uv run {EXTRAS_FLAG}"
