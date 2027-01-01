"""A failed git command's error never carries the user and secret of a URL it was given."""

from __future__ import annotations

import pytest

from dev_org.adapters.gateway.github.client import GitHubClient, _without_credentials


def test_the_user_and_secret_of_a_url_are_replaced():
    text = "git clone https://x-access-token:abc123SECRET@github.com/o/r.git failed: no"
    assert _without_credentials(text) == "git clone https://***@github.com/o/r.git failed: no"


def test_text_without_credentials_is_left_alone():
    text = "git fetch origin main failed: https://github.com/o/r.git not found"
    assert _without_credentials(text) == text


def test_a_failed_clone_raises_an_error_without_the_secret(tmp_path):
    remote = "https://x-access-token:abc123SECRET@127.0.0.1:9/o/r.git"
    with pytest.raises(RuntimeError) as raised:
        GitHubClient._run_git("clone", "--no-checkout", remote, str(tmp_path / "clone"))  # noqa: SLF001 - the runner under test
    assert "abc123SECRET" not in str(raised.value)
    assert "x-access-token" not in str(raised.value)
