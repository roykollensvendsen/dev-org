"""Choose GitHub for the loop's already-on-main stop (issue #1801).

The core decides (:mod:`dev_org.core.already_on_main`) and the gateway talks
to GitHub; the caller joins them here, so neither imports the other
(ADR-DEV-012).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.core.already_on_main import AlreadyOnMain, MergedWork

if TYPE_CHECKING:
    from collections.abc import Iterator

    from dev_org.gateway.github.already_on_main import GitHubAlreadyOnMainMixin


class _Lazy:
    """Reads the merged work only when a verdict iterates it."""

    def __init__(self, github: GitHubAlreadyOnMainMixin) -> None:
        self.github = github

    def __iter__(self) -> Iterator[MergedWork]:
        return (MergedWork(*work) for work in self.github.merged_work())


def already_on_main(github: GitHubAlreadyOnMainMixin) -> AlreadyOnMain:
    """The loop's stop for issues whose work is on main, acting through ``github``."""
    return AlreadyOnMain(github, _Lazy(github))
