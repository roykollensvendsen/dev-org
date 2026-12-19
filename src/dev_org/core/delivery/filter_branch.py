"""The environment dev-org runs ``git filter-branch`` in (issue #1959).

Unless ``FILTER_BRANCH_SQUELCH_WARNING`` is set, ``git filter-branch`` prints
a warning and sleeps 10 seconds on every call. A delivery runs it up to three
times, and the delivery tests run it hundreds of times.
"""

from __future__ import annotations

import os


def quiet_filter_branch_env() -> dict[str, str]:
    """The current environment, with git's filter-branch pause switched off."""
    return {**os.environ, "FILTER_BRANCH_SQUELCH_WARNING": "1"}
