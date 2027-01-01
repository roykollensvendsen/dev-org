"""A move into folders that only group keeps what counts as one module (ADR-DEV-047, rule 6).

The same small tree is laid out twice: as dev-org's folders are today, and
as they are after the move into the layer, area and domain folders. Measured
with the profile's grouping folders, both give the same modules (once
today's names follow the rename table), the same import edges and the same
propagation cost. Measured without them, the moved tree collapses into a few
big modules, so the rule is what keeps the measure honest.
"""

from __future__ import annotations

import tomllib
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING, Any

from dev_org.adapters.agents.quality_python import PythonAdapter
from dev_org.core.observe.quality.quality import measure as quality
from dev_org.core.observe.quality.quality.profile import CLEAN

if TYPE_CHECKING:
    from collections.abc import Mapping

#: The rename table of the move: today's module name to its dotted path after it.
RENAMES = Path(quality.__file__).with_name("renames.toml")


def renames() -> dict[str, str]:
    with RENAMES.open("rb") as handle:
        return dict(tomllib.load(handle)["renames"])


#: Today's layout: core and commands are split, the rest are top-level modules.
TODAY = {
    "__init__.py": "",
    "state/__init__.py": "class Store:\n    pass\n",
    "state/forms.py": "from dev_org.state import Store\n",
    "trace_records.py": "from dev_org.state import Store\n",
    "core/__init__.py": "",
    "core/labels.py": "from dev_org.state import forms\n",
    "core/ci_rerun.py": "from dev_org.core import labels\n",
    "core/delivery/__init__.py": "from dev_org.core.delivery import checks\n",
    "core/delivery/checks.py": "from dev_org.core import ci_rerun\nfrom dev_org import trace_records\n",
    "service.py": "from dev_org.core import delivery\n",
    "commands/__init__.py": "",
    "commands/work.py": "from dev_org import service\n",
    "commands/loop_drain.py": "from dev_org.commands import work\n",
}
#: The same files after the move, each at the place the rename table gives it.
MOVED = {
    "__init__.py": "",
    "foundation/state/__init__.py": "class Store:\n    pass\n",
    "foundation/state/forms.py": "from dev_org.foundation.state import Store\n",
    "foundation/state/trace_records.py": "from dev_org.foundation.state import Store\n",
    "core/__init__.py": "",
    "model/names/labels.py": "from dev_org.foundation.state import forms\n",
    "core/merge/ci/ci_rerun.py": "from dev_org.model.names import labels\n",
    "core/delivery/steps/delivery/__init__.py": "from dev_org.core.delivery.steps.delivery import checks\n",
    "core/delivery/steps/delivery/checks.py": (
        "from dev_org.core.merge.ci import ci_rerun\nfrom dev_org.foundation.state import trace_records\n"
    ),
    "service/loop/service.py": "from dev_org.core.delivery.steps import delivery\n",
    "entries/commands/__init__.py": "",
    "entries/__init__.py": '"""What a person or another program starts."""\n',
    "core/merge/__init__.py": '"""Getting a pull request onto main."""\n',
    "core/merge/ci/__init__.py": '"""The CI runs of a pull request."""\n',
    "entries/commands/work/__init__.py": "from dev_org.service.loop import service\n",
    "entries/commands/work/loop_drain.py": "from dev_org.entries.commands import work\n",
}


def _measure(tmp_path: Path, name: str, files: Mapping[str, str], *, groups: bool = True) -> dict[str, Any]:
    root = tmp_path / name / "dev_org"
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    profile = CLEAN if groups else replace(CLEAN, groups={})
    if name != "moved":  # today's commands folder sat at the top, where the profile no longer splits
        profile = replace(profile, split=("core", "commands"))
    doc: dict[str, Any] = quality.measure(root, adapter=PythonAdapter(), profile=profile)
    return doc


def _modules(doc: dict[str, Any]) -> set[str]:
    return {row["module"] for row in doc["modules"]}


def test_the_moved_tree_keeps_every_module_and_the_propagation_cost(tmp_path: Path) -> None:
    table = renames()
    today = _measure(tmp_path, "today", TODAY)
    moved = _measure(tmp_path, "moved", MOVED)
    assert len(_modules(today)) == len(TODAY) - 2  # the state and the delivery package are one module each
    assert {table[m] for m in _modules(today)} == _modules(moved)
    assert {(table[a], table[b]) for a, b in today["module_edges"]} == {
        tuple(e) for e in moved["module_edges"]
    }
    assert today["system"]["propagation_cost"] == moved["system"]["propagation_cost"]


def test_without_the_grouping_folders_the_moved_tree_collapses(tmp_path: Path) -> None:
    today = _measure(tmp_path, "today", TODAY, groups=False)
    moved = _measure(tmp_path, "moved", MOVED, groups=False)
    assert _modules(today) == _modules(_measure(tmp_path, "grouped", TODAY))  # today nothing changes
    assert {"foundation", "model", "core.merge", "service", "entries"} <= _modules(moved)
    assert len(_modules(moved)) < len(_modules(today))
    assert moved["system"]["propagation_cost"] != today["system"]["propagation_cost"]


def test_a_file_named_like_a_grouped_folder_stays_in_its_package() -> None:
    # core/delivery/checks.py is part of today's delivery package; only a checks/ folder is grouped.
    assert quality.module_of(Path("core/delivery/checks.py")) == "core.delivery"
    assert (
        quality.module_of(Path("core/delivery/checks/module_tests.py")) == "core.delivery.checks.module_tests"
    )
    assert (
        quality.module_of(Path("model/user.py")) == "model"
    )  # a project's own model package stays one module


def test_an_init_that_only_marks_a_grouping_folder_is_no_module(tmp_path: Path) -> None:
    moved = _modules(_measure(tmp_path, "moved", MOVED))
    assert not {"entries", "core.merge", "core.merge.ci.__init__"} & moved
    assert "entries.commands.work" in moved  # an init with code stays its module


def test_every_new_path_in_the_rename_table_is_its_own_module() -> None:
    table = renames()
    assert len(set(table.values())) == len(table)  # no two modules land on one path
    for old, new in table.items():
        # each module measured as a package; a file module ``x.py`` is keyed the same as ``x/__init__.py``
        parts = new.split(".")
        path = Path(*parts).with_suffix(".py") if parts[-1] == "__init__" else Path(*parts, "__init__.py")
        assert quality.module_of(path) == new, old
        assert quality.target_module(f"{new.removesuffix('.__init__')}.name", set(table.values())) == new, old
