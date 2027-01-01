"""The branch an earlier attempt of an issue made, kept for every later attempt (GIT-R2).

A branch's name is worked out from the issue's short name or title. When the
title is edited between two attempts, naming it again would make a second
branch and a second pull request for the same issue (issue #6194). So the
runner first looks for a delivery branch the issue already has, here or on
``origin``, and keeps that name.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.core.delivery.steps.delivery.errors import DeliveryError
from dev_org.model.names.branches import is_delivery_branch, issue_number_from_branch

if TYPE_CHECKING:
    from collections.abc import Callable

#: Where a delivery branch can stand: made in this repository, or pushed.
_REF_PREFIXES = ("refs/heads/", "refs/remotes/origin/")


def kept_branch(named: str, git: Callable[..., str]) -> str:
    """The issue's existing delivery branch, or ``named`` when it has none.

    ``named`` is the name worked out from the issue as it stands now; ``git``
    runs one git command in the repository and returns its output. A
    repository git cannot read keeps ``named``.
    """
    number = issue_number_from_branch(named)
    if number is None:
        return named
    patterns = [f"{prefix}devorg/{number}-*" for prefix in _REF_PREFIXES]
    try:
        listed = git("for-each-ref", "--format=%(refname)", *patterns)
    except DeliveryError, OSError:
        return named
    return _first_of_issue(listed.splitlines(), number) or named


def _first_of_issue(refs: list[str], number: str) -> str | None:
    """The first ref that is a delivery branch of issue ``number``, as a branch name."""
    for ref in refs:
        name = _branch_name(ref.strip())
        if is_delivery_branch(name) and issue_number_from_branch(name) == number:
            return name
    return None


def _branch_name(ref: str) -> str:
    """``ref`` without the prefix that says where it stands."""
    for prefix in _REF_PREFIXES:
        if ref.startswith(prefix):
            return ref[len(prefix) :]
    return ref
