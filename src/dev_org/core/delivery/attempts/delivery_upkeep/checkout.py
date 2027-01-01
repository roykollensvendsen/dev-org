"""Where the shared delivery checkout lives (ADR-DEV-020, issue #5306)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.foundation.state import forms

if TYPE_CHECKING:
    import pathlib


def default_workspace() -> pathlib.Path:
    """The shared delivery checkout to use when the caller does not supply one.

    The checkout is the base git repository every per-delivery worktree is
    created from (ADR-DEV-020). It lives as dev-org's own clone of the project
    under the repository-clones folder of DEL-R28 (:func:`dev_org.foundation.state.forms.repos_dir`,
    ``~/.local/state/dev-org/repos/dev-org``), never in ``/tmp``: on 14
    December 2026 a clean-up of ``/tmp`` removed the old checkout and every
    delivery after 10.10 ended four seconds after it started, before its
    engine, with the cause in nobody's log. A caller that manages its own
    checkout names it outright with ``--workspace`` (the ``start`` seams and
    the remote-node dispatch do); this is the default when it does not.
    """
    return forms.repos_dir() / "dev-org"
