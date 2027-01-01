"""The environment dev-org runs ``git filter-branch`` in (issue #1959).

Unless ``FILTER_BRANCH_SQUELCH_WARNING`` is set, ``git filter-branch`` prints
a warning and sleeps 10 seconds on every call. A delivery runs it up to three
times, and the delivery tests run it hundreds of times.
"""

from __future__ import annotations

import os
import shlex

from dev_org.model.results.delivery_identity import identity_env


def quiet_filter_branch_env() -> dict[str, str]:
    """The current environment, with git's filter-branch pause switched off."""
    return {**os.environ, "FILTER_BRANCH_SQUELCH_WARNING": "1"}


def identity_filter() -> str:
    """The ``--env-filter`` that makes dev-org author and committer of each rewritten commit (GIT-R9).

    filter-branch keeps each commit's own author and committer, so an engine
    that committed under another name would keep it; this step replaces both.
    """
    return "; ".join(f"export {key}={shlex.quote(value)}" for key, value in identity_env().items())
