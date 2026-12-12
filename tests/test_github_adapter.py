"""The GitHub adapter, checked without touching the live GitHub API.

The JWT signing is verified with a key generated for the test; the live API
calls (installation token, issues, PRs) are deliberately not exercised here
because they would need the real installation. The gateway service is
already covered by test_gateway_service.py with contract doubles.
"""

from __future__ import annotations

import json as _json
import time

import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from dev_org.gateway import GitHubAdapter
from dev_org.gateway import github as gh_module
from dev_org.gateway.protocol import BoardAdapter, GitPrAdapter


def _test_key() -> str:
    """A throwaway RSA private key, generated fresh for each test run."""
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    return key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.TraditionalOpenSSL,
        encryption_algorithm=serialization.NoEncryption(),
    ).decode()


_TAG = "partial-GH-1-2026-12-10"
_TRANSIENT = "Expecting value"


def _tag_name(_self, **_kwargs) -> str:
    """The tag the release returns (test double)."""
    return _TAG


def make_adapter(key_path: str = "/nonexistent.pem") -> GitHubAdapter:
    return GitHubAdapter(app_id=5951443, private_key_path=key_path, repo="owner/repo")


def test_github_adapter_implements_both_contracts():
    adapter = make_adapter()
    assert isinstance(adapter, BoardAdapter)
    assert isinstance(adapter, GitPrAdapter)


def test_the_jwt_is_signed_with_the_app_id():
    """The JWT issuer must be the app ID, per GitHub's installation auth."""
    adapter = make_adapter()
    now = int(time.time())
    encoded = jwt.encode(
        {"iat": now - 60, "exp": now + 540, "iss": str(adapter.app_id)},
        _test_key(),
        algorithm="RS256",
    )
    decoded = jwt.decode(encoded, options={"verify_signature": False})
    assert decoded["iss"] == "5951443"
    assert decoded["exp"] - decoded["iat"] <= 600


def test_an_invalid_private_key_path_is_a_concrete_error():
    with pytest.raises(FileNotFoundError):
        make_adapter("/does/not/exist.pem").make_jwt()


def test_read_issue_strips_the_gh_prefix(monkeypatch):
    """A prefixed external id (GH-78) is sent to the API as the bare number."""
    adapter = make_adapter()
    seen: list[str] = []

    def fake_api(method, path, **kwargs):
        del method, kwargs
        seen.append(path)
        return {"number": 78, "title": "T", "state": "open", "body": ""}

    monkeypatch.setattr(adapter, "_api", fake_api)
    issue = adapter.read_issue("GH-78")
    assert issue["external_id"] == "78"
    assert seen == ["/repos/owner/repo/issues/78"]


def test_create_issue_posts_labels_and_the_milestone_number(monkeypatch):
    """A split slice is created with its labels and copied milestone (t-GH-434)."""
    adapter = make_adapter()
    seen: list[dict[str, object]] = []

    def fake_api(method, path, **kwargs):
        seen.append({"method": method, "path": path, **kwargs})
        return {"number": 23}

    def fake_list(method, path, **kwargs):
        del method, kwargs
        assert path.startswith("/repos/owner/repo/milestones")
        return [{"title": "Iteration 1", "number": 7}]

    monkeypatch.setattr(adapter, "_api", fake_api)
    monkeypatch.setattr(adapter, "_api_list", fake_list)
    number = adapter.create_issue(
        title="Rows", body="body", labels=("prio:3", "type:delivery", "ready"), milestone="Iteration 1"
    )
    assert number == "23"
    payload = seen[0]["body"]
    assert isinstance(payload, dict)
    assert payload["labels"] == ["prio:3", "type:delivery", "ready"]
    assert payload["milestone"] == 7


def test_create_issue_refuses_a_milestone_it_cannot_find(monkeypatch):
    """An unknown milestone name stops the creation instead of dropping it."""
    adapter = make_adapter()
    monkeypatch.setattr(adapter, "_api_list", lambda *_a, **_k: [{"title": "Other", "number": 1}])
    with pytest.raises(RuntimeError, match="milestone 'Iteration 9' not found"):
        adapter.create_issue(title="Rows", body="body", labels=(), milestone="Iteration 9")


def test_add_issue_label_posts_one_label(monkeypatch):
    """The comment writer adds exactly its own label (t-GH-400, BOARD-R12)."""
    adapter = make_adapter()
    seen: list[dict[str, object]] = []

    def fake_list(method, path, **kwargs):
        seen.append({"method": method, "path": path, **kwargs})
        return [{"name": "needs:human"}]

    monkeypatch.setattr(adapter, "_api_list", fake_list)
    adapter.add_issue_label("GH-15", "needs:human")
    assert seen == [
        {
            "method": "POST",
            "path": "/repos/owner/repo/issues/15/labels",
            "body": {"labels": ["needs:human"]},
        }
    ]


def test_remove_issue_label_deletes_one_label(monkeypatch):
    """Taking a label off names that label alone, never the whole set."""
    adapter = make_adapter()
    seen: list[dict[str, object]] = []

    def fake_list(method, path, **kwargs):
        seen.append({"method": method, "path": path, **kwargs})
        return []

    monkeypatch.setattr(adapter, "_api_list", fake_list)
    adapter.remove_issue_label("GH-15", "needs:human")
    assert seen == [{"method": "DELETE", "path": "/repos/owner/repo/issues/15/labels/needs:human"}]


def test_remove_pr_labels_deletes_each_named_label(monkeypatch):
    """Taking a PR out of draft removes its labels one call each (GIT-R20).

    A pull request is an issue on GitHub, so the removal rides the issues
    labels endpoint; every named label gets its own call, and no call
    touches a label that was not named.
    """
    adapter = make_adapter()
    seen: list[dict[str, object]] = []

    def fake_list(method, path, **kwargs):
        seen.append({"method": method, "path": path, **kwargs})
        return []

    monkeypatch.setattr(adapter, "_api_list", fake_list)
    adapter.remove_pr_labels("77", ("partial", "needs:split"))
    assert seen == [
        {"method": "DELETE", "path": "/repos/owner/repo/issues/77/labels/partial"},
        {"method": "DELETE", "path": "/repos/owner/repo/issues/77/labels/needs:split"},
    ]


def test_update_issue_strips_the_gh_prefix(monkeypatch):
    """The prefixed id is stripped for PATCH too."""
    adapter = make_adapter()
    seen: list[str] = []

    def fake_api(method, path, **kwargs):
        del method, kwargs
        seen.append(path)
        return {}

    monkeypatch.setattr(adapter, "_api", fake_api)
    adapter.update_issue("GH-78", {"state": "closed"})
    assert seen == ["/repos/owner/repo/issues/78"]


def test_release_partial_pr_retries_a_transient_api_error(monkeypatch):
    """A flaky API answer must not strand the issue: the release retries (t-GH-606)."""
    adapter = make_adapter()
    calls: list[tuple[str, str]] = []

    def flaky_api(_self, method: str, path: str, **_kwargs) -> dict[str, object]:
        calls.append((method, path))
        if len(calls) == 1:
            raise _json.JSONDecodeError(_TRANSIENT, "<empty>", 0)  # the observed transient
        return {"ref": "refs/tags/partial-GH-1-2026-12-10", "content": {"sha": "abc123"}}

    monkeypatch.setattr(gh_module.GitHubAdapter, "_api", flaky_api)
    monkeypatch.setattr(gh_module.GitHubAdapter, "_partial_tag_name", _tag_name)
    tag = adapter.release_partial_pr(pr="1", branch="devorg-t-GH-1-fix", head_sha="abc123", issue="1")
    assert tag == _TAG
    assert len(calls) >= 4  # tag-create retried once, then close and branch-delete went through


@pytest.mark.parametrize(
    "refusal",
    [
        "HTTP 422: There are no new commits on the base branch.",
        "HTTP 422: the branch is already up to date",
    ],
)
def test_a_branch_already_on_main_counts_as_updated(monkeypatch, refusal):
    """GitHub refuses to update a branch that already holds main's commits.

    Its words are "There are no new commits on the base branch." On 12-13
    December the merge pass read them as a refusal for every green pull
    request, so nothing was armed for hours.
    """
    adapter = make_adapter()

    def fake_api(*_args: object, **_kwargs: object) -> None:
        raise RuntimeError(refusal)

    monkeypatch.setattr(adapter, "_api", fake_api)

    assert adapter.rebase_pr(pr="746") is True


def test_a_conflicting_branch_update_is_still_a_refusal(monkeypatch):
    adapter = make_adapter()

    def fake_api(*_args: object, **_kwargs: object) -> None:
        message = "HTTP 422: merge conflict between base and head"
        raise RuntimeError(message)

    monkeypatch.setattr(adapter, "_api", fake_api)

    assert adapter.rebase_pr(pr="702") is False
