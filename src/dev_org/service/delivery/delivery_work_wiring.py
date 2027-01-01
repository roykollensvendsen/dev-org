"""Build the per-delivery work measure the board loop asks (issue #3884, epic #3322).

This is a composition root in the service layer, beside ``board_wiring``. It
moved out of the service, which used to build the concrete GitHub adapter for
it, so the service no longer chooses an adapter (ADR-DEV-012). The work
command and loop control's one look both take the measure from here.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Protocol

from dev_org.adapters.gateway.github import GitHubAdapter
from dev_org.core.observe.log.log import DeliveryWork, measure_delivery_work
from dev_org.model.names.branches import branch_for_pick
from dev_org.service import settings

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

__all__ = ["delivery_work_measure"]


class WorkGateway(Protocol):
    """The two pull request reads the measure needs from a gateway."""

    def find_pr(self, *, branch: str) -> str | None:
        """The number of the open pull request on ``branch``, or ``None``."""

    def pr_work(self, *, pr: str) -> dict[str, object]:
        """The pull request's commits and diff size, as a plain mapping."""


def _github(app_id: int, key: Path, repo: str) -> WorkGateway:
    return GitHubAdapter(app_id=app_id, private_key_path=key, repo=repo)


def delivery_work_measure(
    repo: str,
    *,
    gateway: Callable[[int, Path, str], WorkGateway] = _github,
) -> Callable[[Any], object | None]:
    """A per-delivery work measurement wired into the loop (t-GH-501).

    Returns a callable the ``BoardLoop`` asks once, right after a delivery
    returns, for how much work the resulting PR did: distinct commits and the
    diff size. The loop only knows the callable; this seam picks the concrete
    gateway, resolves the delivery's branch from the issue, and reads the open
    PR by it. The best-effort rule is the core contract
    ``measure_delivery_work`` (A28): a missing app key or key file, a missing
    PR, or a failed gateway call yields unknown work, never a failure.
    ``gateway`` builds the adapter; tests hand in a fake.
    """

    def measure(issue: object) -> object | None:
        app_id = settings.read_key("GITHUB_APP_ID")
        if not app_id or not settings.PEM_FILE.exists():
            return None

        def reader(_: object) -> DeliveryWork:
            adapter = gateway(int(app_id), settings.PEM_FILE, repo)
            pr = adapter.find_pr(branch=branch_for_pick(issue))
            if pr is None:
                return DeliveryWork()
            return DeliveryWork.from_dict(adapter.pr_work(pr=pr))

        return measure_delivery_work(reader, "question").to_dict()

    return measure
