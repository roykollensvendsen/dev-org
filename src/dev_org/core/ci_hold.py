"""A change to CI's own workflow files waits for the operator (issue #1471).

The owner decided that dev-org's merge pass never merges a pull request that
changes a file under ``.github/workflows/``: CI is what judges every other
change, so a change to it is read by a person first. On 17 Dec PR #1467
changed ``checks.yml`` and the loop armed it as low risk; nothing held it.

This module owns that rule. It knows no Git and no GitHub adapter: the
caller names a pull request's changed paths and hands in a gateway that may
offer ``add_issue_label``, ``disarm_auto_merge`` and ``pr_reviews``. A held
pull request is handed to the merge gates with the same in-memory hold
``needs:human`` gives, and is labelled ``needs:human`` on the board so
``dev-org needs`` lists it.

The owner says yes for one head commit (issue #1602): by removing
``needs:human`` after the pass put it on that commit, or by an approving
review on it. The pass remembers the released commit in :class:`HoldMemory`
and never labels that commit again; a new push is held afresh.
"""

from __future__ import annotations

import contextlib
import json
from dataclasses import dataclass
from typing import TYPE_CHECKING

from dev_org.core.labels import NEEDS_HUMAN_LABEL, label_names
from dev_org.core.protected_paths import pattern_matches
from dev_org.state import forms

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from pathlib import Path

#: The paths of CI's own workflow files, in the protected-class pattern form.
CI_WORKFLOW_PATHS: tuple[str, ...] = (".github/workflows/**",)

#: Why a held pull request waits, in the merge pass's own words.
WAITS_TEXT = "changes CI's workflow files and waits for the operator"

#: How a released pull request is named, before the commit it was released at.
RELEASED_TEXT = "changes CI's workflow files; released by the owner at"


class HoldMemory:
    """Which head commit of each pull request was held, and which the owner released.

    Kept as one small JSON file in the state folder, so the release outlives a
    loop restart. An unreadable file reads as empty: nothing is released.
    """

    def __init__(self, path: Path | None = None) -> None:
        """Keep the memory at ``path``, or in the state folder's ``ci-hold.json``."""
        self.path = path or forms.ci_hold_path()

    def _read(self) -> dict[str, dict[str, str]]:
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except OSError, ValueError:
            return {"held": {}, "released": {}}
        if not isinstance(raw, dict):
            raw = {}
        return {
            key: {str(k): str(v) for k, v in dict(raw.get(key) or {}).items()} for key in ("held", "released")
        }

    def _write(self, key: str, pr: str, head: str) -> None:
        data = self._read()
        data[key][pr] = head
        with contextlib.suppress(OSError):
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps(data, indent=2, sort_keys=True), encoding="utf-8")

    def held_at(self, pr: str) -> str:
        """The head commit the pass last held ``pr`` at, or empty."""
        return self._read()["held"].get(pr, "")

    def released_at(self, pr: str) -> str:
        """The head commit the owner released ``pr`` at, or empty."""
        return self._read()["released"].get(pr, "")

    def hold(self, pr: str, head: str) -> None:
        """Remember that the pass held ``pr`` at ``head``."""
        self._write("held", pr, head)

    def release(self, pr: str, head: str) -> None:
        """Remember that the owner released ``pr`` at ``head``."""
        self._write("released", pr, head)


def changes_ci(paths: Sequence[str]) -> bool:
    """Whether any changed path is one of CI's workflow files."""
    return any(pattern_matches(pattern, path) for path in paths for pattern in CI_WORKFLOW_PATHS)


def hold(
    snapshot: Mapping[str, object], gateway: object = None, *, memory: HoldMemory | None = None
) -> dict[str, object]:
    """The merge snapshot, held for the operator when it changes CI's workflow files.

    The snapshot names its changed paths under ``changed_paths`` and its head
    commit under ``head_sha``. A held pull request is never armed: it carries
    ``needs_human``, any armed auto-merge is switched off, and the board gets
    the ``needs:human`` label. A head commit the owner released is let go with
    ``ci_released`` naming it. A label or disarm that fails is ignored.
    """
    shaped = dict(snapshot)
    if not changes_ci(_counted_paths(shaped)):
        return shaped
    memory = memory or HoldMemory()
    facts = _read_facts(shaped)
    if facts.head and _released(memory, gateway, facts):
        memory.release(facts.number, facts.head)
        return {**shaped, "ci_hold": False, "ci_released": facts.head}
    _put_in_place(memory, gateway, facts)
    return {**shaped, "needs_human": True, "auto_merge_armed": False, "ci_hold": True}


def _counted_paths(snapshot: Mapping[str, object]) -> list[str]:
    """The changed paths, without a file whose change is only comments (issue #4662).

    ``words_only_paths`` comes from the risk facts, which read each file's text.
    """
    paths, words = snapshot.get("changed_paths"), snapshot.get("words_only_paths")
    if not isinstance(paths, list):
        return []
    skipped = {str(path) for path in words} if isinstance(words, list) else set()
    return [str(path) for path in paths if str(path) not in skipped]


@dataclass(frozen=True)
class _Facts:
    """What the hold needs to know about one pull request."""

    number: str
    head: str  #: the head commit, or empty when the snapshot names none
    labelled: bool  #: whether it carries ``needs:human``
    armed: bool  #: whether GitHub's auto-merge is switched on


def _read_facts(snapshot: Mapping[str, object]) -> _Facts:
    """The pull request's facts, read from its merge snapshot."""
    return _Facts(
        number=str(snapshot.get("number") or snapshot.get("pr") or ""),
        head=str(snapshot.get("head_sha") or ""),
        labelled=NEEDS_HUMAN_LABEL in {name.lower() for name in label_names(snapshot.get("labels"))},
        armed=bool(snapshot.get("auto_merge_armed")),
    )


def _put_in_place(memory: HoldMemory, gateway: object, facts: _Facts) -> None:
    """Label the pull request, remember the commit it is held at, and switch off auto-merge."""
    if not facts.labelled:
        _call(gateway, "add_issue_label", facts.number, NEEDS_HUMAN_LABEL)
    if facts.head:
        memory.hold(facts.number, facts.head)
    if facts.armed:
        _call(gateway, "disarm_auto_merge", pr=facts.number)


def _released(memory: HoldMemory, gateway: object, facts: _Facts) -> bool:
    """Whether the owner has said yes to this head commit."""
    if memory.released_at(facts.number) == facts.head:
        return True
    if not facts.labelled and memory.held_at(facts.number) == facts.head:
        return True  # the pass labelled this commit, and the owner took the label off
    return _owner_approved(gateway, facts.number, facts.head)


def _owner_approved(gateway: object, pr: str, head: str) -> bool:
    """Whether the repository's owner left an approving review on the head commit."""
    owner = str(getattr(gateway, "repo", "") or "").split("/")[0]
    reviews = getattr(gateway, "pr_reviews", None)
    if not owner or not callable(reviews):
        return False
    found: list[object] = []
    with contextlib.suppress(Exception):  # an unreadable review is no approval
        found = list(reviews(pr=pr))
    return any(_approves(review, owner, head) for review in found)


def _approves(review: object, owner: str, head: str) -> bool:
    """Whether this one review is the owner's approval of the head commit."""
    if not isinstance(review, dict):
        return False
    return (
        str(review.get("user") or "") == owner
        and str(review.get("state") or "").upper() == "APPROVED"
        and str(review.get("commit_id") or "") == head
    )


def waiting_text(reason: str, snapshots: Sequence[Mapping[str, object]]) -> str:
    """The pass's reason, followed by each pull request held or released for a CI change."""
    held = [f"PR #{s.get('number') or s.get('pr')} {WAITS_TEXT}" for s in snapshots if s.get("ci_hold")]
    released = [
        f"PR #{s.get('number') or s.get('pr')} {RELEASED_TEXT} {str(s['ci_released'])[:12]}"
        for s in snapshots
        if s.get("ci_released")
    ]
    return "; ".join([reason, *held, *released]) if held or released else reason


def _call(gateway: object, name: str, *args: object, **kwargs: object) -> None:
    method = getattr(gateway, name, None)
    if callable(method):
        with contextlib.suppress(Exception):
            method(*args, **kwargs)


__all__ = [
    "CI_WORKFLOW_PATHS",
    "RELEASED_TEXT",
    "WAITS_TEXT",
    "HoldMemory",
    "changes_ci",
    "hold",
    "waiting_text",
]
