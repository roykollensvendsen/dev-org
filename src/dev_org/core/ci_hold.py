"""A change to CI's own workflow files waits for the operator (issue #1471).

The owner decided that dev-org's merge pass never merges a pull request that
changes a file under ``.github/workflows/``: CI is what judges every other
change, so a change to it is read by a person first. On 17 Dec PR #1467
changed ``checks.yml`` and the loop armed it as low risk; nothing held it.

This module owns that rule. It knows no Git and no GitHub adapter: the
caller names a pull request's changed paths and hands in a gateway that may
offer ``add_issue_label`` and ``disarm_auto_merge``. A held pull request is
handed to the merge gates with the same in-memory hold ``needs:human`` gives,
and is labelled ``needs:human`` on the board so ``dev-org needs`` lists it.
"""

from __future__ import annotations

import contextlib
from typing import TYPE_CHECKING

from dev_org.core.labels import NEEDS_HUMAN_LABEL
from dev_org.core.pr_risk import label_names
from dev_org.core.protected_paths import pattern_matches

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

#: The paths of CI's own workflow files, in the protected-class pattern form.
CI_WORKFLOW_PATHS: tuple[str, ...] = (".github/workflows/**",)

#: Why a held pull request waits, in the merge pass's own words.
WAITS_TEXT = "changes CI's workflow files and waits for the operator"


def changes_ci(paths: Sequence[str]) -> bool:
    """Whether any changed path is one of CI's workflow files."""
    return any(pattern_matches(pattern, path) for path in paths for pattern in CI_WORKFLOW_PATHS)


def hold(snapshot: Mapping[str, object], gateway: object = None) -> dict[str, object]:
    """The merge snapshot, held for the operator when it changes CI's workflow files.

    The snapshot names its changed paths under ``changed_paths``.
    A held pull request is never armed: it carries ``needs_human``, any armed
    auto-merge is switched off, and the board gets the ``needs:human`` label
    so the operator sees it among what waits on him. A label or disarm that
    fails is ignored; the in-memory hold alone keeps the pass from arming it.
    """
    shaped = dict(snapshot)
    paths = shaped.get("changed_paths")
    if not isinstance(paths, list) or not changes_ci([str(path) for path in paths]):
        return shaped
    number = str(shaped.get("number") or shaped.get("pr") or "")
    if NEEDS_HUMAN_LABEL not in {name.lower() for name in label_names(shaped.get("labels"))}:
        _call(gateway, "add_issue_label", number, NEEDS_HUMAN_LABEL)
    if shaped.get("auto_merge_armed"):
        _call(gateway, "disarm_auto_merge", pr=number)
    return {**shaped, "needs_human": True, "auto_merge_armed": False, "ci_hold": True}


def waiting_text(reason: str, snapshots: Sequence[Mapping[str, object]]) -> str:
    """The pass's reason, followed by each pull request held for a CI change."""
    held = [f"PR #{s.get('number') or s.get('pr')} {WAITS_TEXT}" for s in snapshots if s.get("ci_hold")]
    return "; ".join([reason, *held]) if held else reason


def _call(gateway: object, name: str, *args: object, **kwargs: object) -> None:
    method = getattr(gateway, name, None)
    if callable(method):
        with contextlib.suppress(Exception):
            method(*args, **kwargs)


__all__ = ["CI_WORKFLOW_PATHS", "WAITS_TEXT", "changes_ci", "hold", "waiting_text"]
