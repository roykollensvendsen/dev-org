"""No command module holds a shortcut line, as the quality tool counts them (issue #5231).

Epic #3322 wants every interface to reach an adapter through a front door in
the core. The quality document lists each import that skips the core in a
module's ``shortcut_lines``. These tests read the source the way the quality
tool does and pin the count for every module of the commands layer at zero,
so a new shortcut shows up as a red test on the branch that adds it.
"""

from __future__ import annotations

import pathlib
from typing import Any

from dev_org.core.observe.quality import quality_door as quality
from dev_org.core.observe.quality.quality import shortcuts
from dev_org.core.observe.quality.quality.measure import module_of, target_module
from dev_org.service.journal import quality_reading

ROOT = pathlib.Path(__file__).resolve().parents[7]
SOURCE = ROOT / "src" / "dev_org"


def _shortcuts_by_module() -> dict[str, list[dict[str, Any]]]:
    """Each module of the commands layer, with the shortcut lines the quality tool finds in it."""
    adapter = quality_reading.adapter_for(ROOT)
    profile = quality.load_profile(ROOT)
    paths = list(adapter.files(SOURCE))
    module = {path: module_of(path.relative_to(SOURCE), profile) for path in paths}
    layer = {mod: profile.layer_of(mod) for mod in set(module.values())}

    def target(name: str) -> str | None:
        return target_module(name, set(layer), profile)

    found: dict[str, list[dict[str, Any]]] = {}
    for path, mod in module.items():
        if layer[mod] != "commands":
            continue
        hits = shortcuts.found_in(adapter.read(SOURCE, path), mod, target, layer)
        found.setdefault(mod, []).extend(hits)
    return found


def test_every_command_module_holds_no_shortcut_line() -> None:
    found = _shortcuts_by_module()
    assert len(found) > 10, "the commands layer was not read"
    held = {mod: hits for mod, hits in found.items() if hits}
    assert held == {}, f"A command imports an adapter; reach it through a front door in the core: {held}"


def test_the_shortcut_reading_catches_a_command_that_imports_an_adapter(tmp_path: pathlib.Path) -> None:
    adapter = quality_reading.adapter_for(ROOT)
    source = tmp_path / "dev_org"
    (source / "commands").mkdir(parents=True)
    bad = source / "commands" / "bad.py"
    bad.write_text("from dev_org.gateway.github import GitHubAdapter\n")
    layer = {"commands.bad": "commands", "gateway.github": "gateway"}
    hits = shortcuts.found_in(
        adapter.read(source, bad), "commands.bad", lambda _name: "gateway.github", layer
    )
    assert [hit["to"] for hit in hits] == ["gateway.github"]
