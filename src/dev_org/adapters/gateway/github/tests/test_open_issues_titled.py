"""GitHub lists every open issue of one title mark, for the older red-main titles (issue #6759)."""

from __future__ import annotations

from typing import Any

from dev_org.adapters.gateway.github.main_watch import GitHubMainWatchMixin


class IssuesHost(GitHubMainWatchMixin):
    """GitHub with two old red-main issues, one other issue, and a pull request of the same title."""

    repo = "o/r"

    def _api_list(self, method: str, path: str, *, body: object = None) -> list[dict[str, Any]]:
        del method, body
        assert path == "/repos/o/r/issues?state=open&per_page=100"
        return [
            {"number": 4366, "title": "Mend red main: tests/a.py::t"},
            {"number": 6526, "title": "Mend red main: tests/b.py::u"},
            {"number": 6600, "title": "feat: Something else"},
            {"number": 6601, "title": "Mend red main: tests/c.py::v", "pull_request": {}},
        ]


def test_only_open_issues_of_the_mark_are_listed() -> None:
    """Issues of another title and pull requests of the same title are left out."""
    assert IssuesHost().open_issues_titled("Mend red main:") == [
        ("4366", "Mend red main: tests/a.py::t"),
        ("6526", "Mend red main: tests/b.py::u"),
    ]
