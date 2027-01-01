"""The runner's part that holds an issue's claim for the whole attempt (issue #1178).

Every delivery, whether the loop picked it or a person started it with
``dev-org deliver``, enters through :meth:`AttemptClaimMixin.deliver`. It
takes the issue's claim before any folder is touched, runs the delivery,
and gives the claim up however the delivery ends. A second attempt on an
issue a live attempt holds is refused here, before it can stash, move or
reset the first one's workspace.
"""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING

from dev_org.core.delivery.attempts import attempt_claim
from dev_org.core.delivery.steps.delivery.errors import DeliveryError
from dev_org.foundation.state import forms

if TYPE_CHECKING:
    import pathlib

#: The reason code a refused second attempt carries to the loop.
CLAIMED_REASON = "issue_claimed"


class AttemptClaimMixin:
    """Hold the issue's claim around the runner's own delivery."""

    #: The folder of claims; None means the state folder's own (GEN-R37).
    claims_root: pathlib.Path | None = None

    def _claims_dir(self) -> pathlib.Path:
        """Where the claims live: the runner's own folder, or the state folder's."""
        return self.claims_root if self.claims_root is not None else forms.claims_dir()

    def _guard_claim(self, issue: str, attempt_id: str) -> str:
        """Refuse to touch a workspace another live attempt holds; return ``issue``."""
        try:
            attempt_claim.refuse_foreign(self._claims_dir(), issue, attempt_id)
        except attempt_claim.ClaimRefusedError as error:
            raise DeliveryError(str(error), reason=CLAIMED_REASON) from None
        return issue

    def deliver(
        self,
        *,
        external_id: str,
        attempt_id: str | None = None,
        attempt_number: int | None = None,
    ) -> dict[str, object]:
        """Claim the issue, deliver it, and release the claim however it ends."""
        attempt_id = attempt_id or f"a-t-{external_id}-{uuid.uuid4().hex[:10]}"
        try:
            claim = attempt_claim.take(self._claims_dir(), external_id=external_id, attempt_id=attempt_id)
        except attempt_claim.ClaimRefusedError as error:
            raise DeliveryError(str(error), reason=CLAIMED_REASON) from None
        try:
            return self._deliver_claimed(
                external_id=external_id, attempt_id=attempt_id, attempt_number=attempt_number
            )
        finally:
            attempt_claim.release(claim)

    def _deliver_claimed(
        self,
        *,
        external_id: str,
        attempt_id: str | None = None,
        attempt_number: int | None = None,
    ) -> dict[str, object]:
        """The delivery itself, run while the claim is held; the runner defines it."""
        raise NotImplementedError


def delivery_running(issue: str) -> bool:
    """Whether a live attempt holds issue ``issue`` (a bare number) right now (issue #1739)."""
    return attempt_claim.live_holder(forms.claims_dir(), f"GH-{issue.removeprefix('GH-')}") is not None


__all__ = ["CLAIMED_REASON", "AttemptClaimMixin", "delivery_running"]
