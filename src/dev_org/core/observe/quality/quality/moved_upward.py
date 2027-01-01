"""The upward imports a change created in a few files, by file and line (issue #3759).

``dev-org move`` carries a function with its imports and does not know the
layers, so a move can leave the moved code importing a higher layer. This
module checks only the files the move changed: it lists their upward imports
before and after, and names each one the move added.
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any

from dev_org.core.observe.quality.quality import upward
from dev_org.core.observe.quality.quality.measure import module_of, target_module

if TYPE_CHECKING:
    from dev_org.core.observe.quality.quality.profile import Profile
    from dev_org.model.contracts.adapter_contracts.language import FileFacts


def upward_in(files: list[FileFacts], known: set[str], profile: Profile) -> list[dict[str, Any]]:
    """The imports of ``files`` that point up the profile's layers; none when it names no layer."""
    if not (profile.has_layers() and profile.names_any(known)):
        return []
    layer = {m: profile.layer_of(m) for m in known}
    rank = {m: profile.ranks.get(name, 0) for m, name in layer.items()}

    def target(name: str) -> str | None:
        return target_module(name, known, profile)

    out = []
    for facts in files:
        module = module_of(Path(facts.path), profile)
        if module in known:
            out += upward.found_in(facts, module, target, layer, rank)
    return out


def created(before: list[FileFacts], after: list[FileFacts], known: set[str], profile: Profile) -> list[str]:
    """Each upward import of ``after`` that ``before`` did not hold, as ``file:line imports module``."""
    return upward.new_imports(upward_in(before, known, profile), upward_in(after, known, profile))
