"""Ask a reviewer to look at a pull request again, for the GitHub adapter.

A "changes requested" review keeps blocking a pull request after the retry
has answered it (issue #1333). The merge pass asks the reviewer for a new
review once the answer is pushed and CI is green; this mixin is the GitHub
side of that request. It is mixed in through ``GitHubCiMixin`` so the large
``github.py`` does not grow.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Sequence

    JSON = dict[str, Any]


class GitHubReviewRequestMixin:
    """Request a new review from named reviewers."""

    if TYPE_CHECKING:
        repo: str

        def _api(self, method: str, path: str, *, body: JSON | None = None) -> JSON: ...

    def request_reviewers(self, *, pr: str, reviewers: Sequence[str]) -> None:
        """Ask each reviewer in ``reviewers`` to review PR ``pr`` again."""
        self._api(
            "POST",
            f"/repos/{self.repo}/pulls/{pr}/requested_reviewers",
            body={"reviewers": list(reviewers)},
        )
