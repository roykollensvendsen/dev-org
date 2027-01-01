"""A partial draft closes only once its tag is read back at the head (GIT-R32, issue #4929)."""

from __future__ import annotations

import pytest

from dev_org.adapters.gateway.github import GitHubAdapter
from dev_org.adapters.gateway.github.pulls import PartialTagNotConfirmedError

_TAG = "partial/4929/20261227T120000Z"
_HEAD = "abc123"
_BRANCH = "devorg-t-GH-4929-fix"


class _FakeGitHub:
    """Answers the release's calls and records them in order."""

    def __init__(self, *, tag_sha: str | None, create_error: str = "") -> None:
        self.tag_sha = tag_sha
        self.create_error = create_error
        self.calls: list[tuple[str, str]] = []

    def api(self, method: str, path: str, **_kwargs: object) -> dict[str, object]:
        self.calls.append((method, path))
        if method == "POST" and self.create_error:
            raise RuntimeError(self.create_error)
        if method == "GET" and "/git/ref/tags/" in path:
            if self.tag_sha is None:
                msg = "HTTP 404: Not Found"
                raise RuntimeError(msg)
            return {"ref": f"refs/tags/{_TAG}", "object": {"sha": self.tag_sha}}
        if method == "GET":
            return {"head": {"sha": ""}}
        return {}

    def closed_or_deleted(self) -> list[tuple[str, str]]:
        return [call for call in self.calls if call[0] in {"PATCH", "DELETE"}]


def _adapter(monkeypatch: pytest.MonkeyPatch, fake: _FakeGitHub) -> GitHubAdapter:
    monkeypatch.setattr(GitHubAdapter, "_api", fake.api)
    monkeypatch.setattr(GitHubAdapter, "_partial_tag_name", staticmethod(lambda **_named: _TAG))
    return GitHubAdapter(app_id=1, private_key_path="/nonexistent.pem", repo="owner/repo")


def _release(adapter: GitHubAdapter, head_sha: str = _HEAD) -> str:
    return adapter.release_partial_pr(pr="7", branch=_BRANCH, head_sha=head_sha, issue="4929")


def test_the_tag_is_read_back_before_the_close_and_the_delete(monkeypatch):
    fake = _FakeGitHub(tag_sha=_HEAD)
    assert _release(_adapter(monkeypatch, fake)) == _TAG
    methods = [method for method, _path in fake.calls]
    assert methods == ["POST", "GET", "PATCH", "DELETE"]
    assert fake.calls[1][1] == f"/repos/owner/repo/git/ref/tags/{_TAG}"


@pytest.mark.parametrize("tag_sha", [None, "other999"])
def test_a_missing_or_wrong_tag_leaves_the_branch_in_place(monkeypatch, tag_sha):
    fake = _FakeGitHub(tag_sha=tag_sha)
    with pytest.raises(PartialTagNotConfirmedError, match=rf"PR #7 .*{_TAG}"):
        _release(_adapter(monkeypatch, fake))
    assert fake.closed_or_deleted() == []


def test_an_empty_head_sha_closes_nothing(monkeypatch):
    fake = _FakeGitHub(tag_sha=_HEAD)
    with pytest.raises(PartialTagNotConfirmedError, match=rf"PR #7 .*{_TAG}"):
        _release(_adapter(monkeypatch, fake), head_sha="")
    assert fake.closed_or_deleted() == []
    assert ("POST", "/repos/owner/repo/git/refs") not in fake.calls


def test_a_tag_already_at_the_head_is_accepted_again(monkeypatch):
    fake = _FakeGitHub(tag_sha=_HEAD, create_error="HTTP 422: Reference already exists")
    assert _release(_adapter(monkeypatch, fake)) == _TAG
    assert len(fake.closed_or_deleted()) == 2
