"""Read the issues of one milestone, for the GitHub adapter.

An iteration is a GitHub milestone named ``Iteration <n>`` (BOARD-R26), and
its report counts the slices that milestone holds (GEN-R6). This mixin is
the GitHub side of that read. It is mixed in through ``GitHubCiMixin`` so
the large ``github.py`` does not grow.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from dev_org.model.slices.slice_parser import parse_slice

if TYPE_CHECKING:
    JSON = dict[str, Any]


class GitHubMilestoneMixin:
    """The issues of a milestone, found by its title."""

    if TYPE_CHECKING:
        repo: str

        def _api_list(self, method: str, path: str, *, body: JSON | None = None) -> list[JSON]: ...

    def milestone_issues(self, title: str) -> list[dict[str, object]]:
        """Every issue of the milestone titled ``title``, open and closed.

        Each issue is ``number``, ``state`` (``open`` or ``closed``),
        ``state_reason`` and ``criteria_count``, the acceptance criteria its
        body holds (BOARD-R26). A title no milestone carries gives an empty list,
        the same answer as a milestone that holds nothing. Pull requests
        filed under the milestone are left out: they are not slices.
        """
        milestones = self._api_list("GET", f"/repos/{self.repo}/milestones?state=all&per_page=100")
        number = next(
            (item.get("number") for item in milestones if str(item.get("title") or "") == title),
            None,
        )
        if number is None:
            return []
        issues = self._api_list("GET", f"/repos/{self.repo}/issues?milestone={number}&state=all&per_page=100")
        return [
            {
                "number": int(issue["number"]),
                "state": str(issue.get("state") or ""),
                "state_reason": str(issue.get("state_reason") or ""),
                "criteria_count": len(parse_slice(str(issue.get("body") or "")).criteria),
            }
            for issue in issues
            if "pull_request" not in issue
        ]
