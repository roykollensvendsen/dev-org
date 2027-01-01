"""The workspace keeps a stopped attempt's work and brings it back once (issue #2041)."""

from __future__ import annotations

import pytest

from dev_org.core.delivery.workspace.workspace import preserve
from dev_org.model.contracts.delivery_error import DeliveryError

LISTING = "stash@{0}\tOn d/7-x: dev-org preserved GH-7 on d/7-x at 2026-12-20T10:00:00Z\n"


class FakeGit:
    """A git binding that records calls and fails ``stash apply`` on request."""

    def __init__(self, *, apply_fails: bool = False) -> None:
        self.calls: list[tuple[str, ...]] = []
        self.apply_fails = apply_fails

    def __call__(self, *args: str) -> str:
        self.calls.append(args)
        if args[:2] == ("stash", "list"):
            return LISTING
        if args[:2] == ("stash", "apply") and self.apply_fails:
            message = "conflict"
            raise DeliveryError(message)
        return ""


def test_the_preserved_stash_is_applied_and_dropped_once() -> None:
    git = FakeGit()
    stash = preserve.reapply_preserved_work(git, branch="d/7-x", external_id="GH-7")
    assert stash == "stash@{0}"
    assert ("stash", "drop", "stash@{0}") in git.calls


def test_a_conflicted_apply_keeps_the_stash_and_refuses() -> None:
    git = FakeGit(apply_fails=True)
    with pytest.raises(DeliveryError, match="could not reapply"):
        preserve.reapply_preserved_work(git, branch="d/7-x", external_id="GH-7")
    assert ("reset", "--hard", "HEAD") in git.calls
    assert not any(call[:2] == ("stash", "drop") for call in git.calls)


def test_no_preserved_stash_for_another_issue() -> None:
    assert preserve.preserved_stash_for(FakeGit(), branch="d/8-y", external_id="GH-8") is None
