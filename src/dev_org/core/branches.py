"""The names dev-org gives its branches and the files a script writes.

Both the GitHub adapter and the core's delivery and merge services need these
two rules. Keeping them in one small module lets the adapter use them without
depending on the large delivery and merge files (module map, slice S0).
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Mapping

#: The longest slug a delivery branch may carry (the message table of
#: spec/surfaces/commits-and-pull-requests.md).
SLUG_LIMIT = 30

#: The files a script generates and the command that regenerates them, so a
#: conflict in one can be repaired by taking main's version and running the
#: script again instead of resolving by hand (t-GH-868 AC1). ``spec/README.md``
#: holds the rule counts that ``scripts/spec_pages.py`` rewrites. A file
#: listed here is machine-owned: a person's resolution of it is never needed.
GENERATED_FILES: Mapping[str, str] = {
    "spec/README.md": "python scripts/spec_pages.py --write",
}


def is_delivery_branch(name: str) -> bool:
    """Whether a branch name is one dev-org would have made (GIT-E8).

    The pattern ``devorg/([1-9][0-9]*)-([a-z0-9]+(-[a-z0-9]+)*)`` with the slug
    between 1 and 30 characters matches only dev-org's own delivery branches.
    A person's branch (``fix/13-decimals``), the generation-1 form
    (``devorg-t-GH-13-fix``), a zero-padded number (``devorg/013-...``) and a
    capitalised or underscored slug are all refused, so dev-org pushes to and
    deletes only a branch its own naming made (GIT-R2).
    """
    match = re.fullmatch(r"devorg/([1-9][0-9]*)-([a-z0-9]+(-[a-z0-9]+)*)", name)
    return match is not None and 1 <= len(match.group(2)) <= SLUG_LIMIT


def issue_number_from_branch(branch: str) -> str | None:
    """The issue number a dev-org delivery branch names, or None.

    A delivery branch takes the delivery shape ``devorg-t-GH-<n>-fix`` or the
    board-grammar shape ``devorg/<n>-<slug>``; both name the issue after the
    ``devorg-``/``devorg/`` prefix. The number is read so a release record can
    point at the issue the released partial PR belonged to. A branch that does
    not carry a number (a person's branch) yields None.
    """
    text = str(branch or "")
    if text.startswith("devorg-t-GH-"):
        rest = text[len("devorg-t-GH-") :]
        end = rest.find("-fix")
        number = rest[: end if end != -1 else len(rest)]
    elif text.startswith("devorg/"):
        rest = text[len("devorg/") :]
        number = rest.split("-", 1)[0]
    else:
        return None
    return number or None


__all__ = ["GENERATED_FILES", "SLUG_LIMIT", "is_delivery_branch", "issue_number_from_branch"]
