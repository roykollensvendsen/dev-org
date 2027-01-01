"""Set the approved demo's pictures apart from the screens' (issue #3395).

The view draws each view of the approved demo as ``demo-<screen>`` beside
its own pictures. A demo picture is not a screen of the pull request: it is
never compared, only shown beside the changed screen of the same name.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.adapters.gateway.pr_shots.text import Comparison

if TYPE_CHECKING:
    from collections.abc import Mapping

#: The first part of a demo picture's name; the rest names the screen it stands beside.
PREFIX = "demo-"


def split(pictures: Mapping[str, bytes]) -> tuple[dict[str, bytes], dict[str, bytes]]:
    """The screens' pictures, and the demo's keyed by the screen they stand beside."""
    screens = {name: svg for name, svg in pictures.items() if not name.startswith(PREFIX)}
    demos = {name.removeprefix(PREFIX): svg for name, svg in pictures.items() if name.startswith(PREFIX)}
    return screens, demos


def beside(comparison: Comparison, demos: Mapping[str, bytes]) -> Comparison:
    """The comparison, naming each changed screen the demo also draws."""
    shown = tuple(name for name in comparison.changed if name in demos)
    return Comparison(comparison.changed, comparison.unchanged, shown)
