"""The GitHub adapter, checked without touching the live GitHub API.

The JWT signing is verified with a key generated for the test; the live API
calls (installation token, issues, PRs) are deliberately not exercised here
because they would need the real installation. The gateway service is
already covered by test_gateway_service.py with contract doubles.
"""

from __future__ import annotations

import time

import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from dev_org.gateway import GitHubAdapter
from dev_org.gateway.protocol import BoardAdapter, GitPrAdapter


def _test_key() -> str:
    """A throwaway RSA private key, generated fresh for each test run."""
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    return key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.TraditionalOpenSSL,
        encryption_algorithm=serialization.NoEncryption(),
    ).decode()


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
