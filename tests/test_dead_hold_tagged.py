"""A draft on a closed issue is tagged and read back before it closes (GIT-R33, issue #4930).

An issue can close by hand, or as not planned, while its draft's commits exist
nowhere else. The merge pass keeps them under a ``partial/<issue>/<utc>`` tag at
the head, read back, before the draft closes and its branch goes.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.adapters.gateway.github import GitHubAdapter
from dev_org.core.merge.drafts.dead_draft import drop_dead_drafts
from dev_org.core.merge.steps.merge import PullRequest

if TYPE_CHECKING:
    import pytest

_TAG = "partial/462/20261227T120000Z"
_HEAD = "abc123"
_BRANCH = "devorg/462-merge-own-prs"
_DRAFT = PullRequest(
    number="586", branch=_BRANCH, author="dev-org-app[bot]", draft=True, partial=True, head_sha=_HEAD
)

type Record = tuple[str, dict[str, object], str]


class _FakeGitHub:
    """GitHub's answers to the tag, the read-back, the close and the delete, recorded in order."""

    def __init__(self, *, tag_sha: str | None) -> None:
        self.tag_sha = tag_sha
        self.calls: list[tuple[str, str]] = []

    def api(self, method: str, path: str, **_kwargs: object) -> dict[str, object]:
        self.calls.append((method, path))
        if method == "GET" and "/git/ref/tags/" in path:
            if self.tag_sha is None:
                missing = "HTTP 404: Not Found"
                raise RuntimeError(missing)
            return {"object": {"sha": self.tag_sha}}
        return {}


class _Gateway:
    """The merge pass's gateway: every issue is closed, the tag step is GitHub's own."""

    def __init__(self, adapter: GitHubAdapter) -> None:
        self.release_partial_pr = adapter.release_partial_pr

    def closed_issue_numbers(self, *, issues: list[str]) -> set[str]:
        return set(issues)


def _drop(monkeypatch: pytest.MonkeyPatch, fake: _FakeGitHub) -> tuple[list[PullRequest], list[Record]]:
    monkeypatch.setattr(GitHubAdapter, "_api", fake.api)
    monkeypatch.setattr(GitHubAdapter, "_partial_tag_name", staticmethod(lambda **_named: _TAG))
    adapter = GitHubAdapter(app_id=1, private_key_path="/nonexistent.pem", repo="owner/repo")
    records: list[Record] = []
    kept = drop_dead_drafts(_Gateway(adapter), [_DRAFT], lambda *entry: records.append(entry))
    return kept, records


def test_the_close_and_delete_come_only_after_the_tag_is_read_back(monkeypatch: pytest.MonkeyPatch) -> None:
    """Criterion 1: tag at the head, read back, then close and delete."""
    fake = _FakeGitHub(tag_sha=_HEAD)

    kept, records = _drop(monkeypatch, fake)

    assert kept == []
    assert fake.calls == [
        ("POST", "/repos/owner/repo/git/refs"),
        ("GET", f"/repos/owner/repo/git/ref/tags/{_TAG}"),
        ("PATCH", "/repos/owner/repo/pulls/586"),
        ("DELETE", f"/repos/owner/repo/git/refs/heads/{_BRANCH}"),
    ]
    assert records[-1][0] == "merge.dead_draft_closed"
    assert records[-1][1]["tag"] == _TAG


def test_a_tag_not_read_back_leaves_the_draft_and_branch_alone(monkeypatch: pytest.MonkeyPatch) -> None:
    """Criterion 2: nothing is closed or deleted; the reason is recorded for the next pass."""
    for tag_sha in (None, "other999"):
        fake = _FakeGitHub(tag_sha=tag_sha)

        kept, records = _drop(monkeypatch, fake)

        assert kept == [_DRAFT]
        assert [call for call in fake.calls if call[0] in {"PATCH", "DELETE"}] == []
        assert [record[0] for record in records] == ["merge.dead_draft_failed"]


def test_a_gateway_with_no_tag_step_leaves_the_draft_open() -> None:
    """Criterion 3: a gateway that can read closed issues but not tag never closes untagged."""

    class _NoTag:
        def closed_issue_numbers(self, *, issues: list[str]) -> set[str]:
            return set(issues)

        def close_pr(self, *, pr: str, comment: str) -> None:
            raise AssertionError((pr, comment))

    records: list[Record] = []

    kept = drop_dead_drafts(_NoTag(), [_DRAFT], lambda *entry: records.append(entry))

    assert kept == [_DRAFT]
    assert records == []
