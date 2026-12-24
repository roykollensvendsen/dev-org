"""The GitHub parts the loop's merge step is built from, chosen here (issue #3607).

The merge step in ``commands/merge_step_wiring.py`` hands red pull requests
back and hands on conflicting ones. It needs GitHub's adapter type, the CI
hand-back's reads and the gateway service. This door, a composition root (ADR-DEV-012),
is the one place that names them, so the command imports no adapter
(epic #3322). It works nothing out itself; it only names the parts.
"""

from __future__ import annotations

from dev_org.gateway.github import GitHubAdapter
from dev_org.gateway.github_ci_handback import (
    main_logs_on,
    red_partials_released_on,
    red_prs_on,
    red_run_source,
    rerun_on,
)
from dev_org.gateway.service import GatewayService

__all__ = [
    "GatewayService",
    "GitHubAdapter",
    "main_logs_on",
    "red_partials_released_on",
    "red_prs_on",
    "red_run_source",
    "rerun_on",
]
