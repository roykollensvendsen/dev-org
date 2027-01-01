"""Quality is measured by a language adapter and graded by a profile (issue #1686, ADR-DEV-040)."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import TYPE_CHECKING

from dev_org.adapters.agents.quality_python import PythonAdapter
from dev_org.core.observe.quality.quality import measure as quality
from dev_org.core.observe.quality.quality import profile as quality_profile
from dev_org.core.observe.quality.quality import ratchet
from dev_org.entries.commands import quality as command
from dev_org.model.contracts.adapter_contracts.language import FileFacts, FunctionFacts, LanguageAdapter

if TYPE_CHECKING:
    import pytest

BRANCHY = (
    "def f(x, flag=False):\n"
    + "".join(f"    if x == {i}:\n        return {i}\n" for i in range(12))
    + "    return 0\n"
)


def _tree(root: Path) -> Path:
    """A dev_org-like package: state, core.a (one complex function), cli importing core.a."""
    (root / "foundation" / "state").mkdir(parents=True)
    (root / "core").mkdir()
    # the store's package holds code, as the real one does: an empty init there only groups (ADR-DEV-047)
    (root / "foundation" / "state" / "__init__.py").write_text("class Store:\n    pass\n")
    (root / "core" / "__init__.py").write_text("")
    (root / "core" / "a.py").write_text("from dev_org.foundation.state import thing\n\n\n" + BRANCHY)
    (root / "cli.py").write_text("from dev_org.core import a\n\n\nclass Port:\n    pass\n")
    return root


def test_the_python_adapter_keeps_today_s_numbers(tmp_path: Path) -> None:
    root = _tree(tmp_path / "dev_org")
    adapter = PythonAdapter()
    assert isinstance(adapter, LanguageAdapter)
    facts = adapter.read(root, root / "core" / "a.py")
    (func,) = facts.functions or ()
    assert (func.complexity, func.arguments, func.flag_arguments) == (13, 2, 1)
    assert (func.lines, func.body_lines) == (26, 25)
    assert facts.imports == ("foundation.state.thing",)
    doc = quality.measure(root, adapter=adapter)
    mods = {m["module"]: m for m in doc["modules"]}
    assert (mods["core.a"]["cc_max"], mods["core.a"]["over_10"], mods["core.a"]["functions"]) == (13, 1, 1)
    assert (mods["core.a"]["layer"], mods["foundation.state"]["layer"], mods["cli"]["layer"]) == (
        "core",
        "state",
        "commands",
    )
    assert [row["layer"] for row in doc["layers"]] == ["state", "core", "commands"]
    assert doc["system"]["grades"]["complexity"] == "E"


def test_a_project_setting_changes_a_grade_without_code(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _tree(tmp_path / "src" / "dev_org")
    monkeypatch.chdir(tmp_path)

    def system() -> dict[str, object]:
        args = argparse.Namespace(json=True, record=False, history=False)
        assert command.quality_command(args) == 0
        return dict(json.loads(capsys.readouterr().out)["system"])

    before = system()
    assert before["grades"]["complexity"] == "E"  # type: ignore[index]
    settings = tmp_path / quality_profile.SETTINGS_FILE
    settings.parent.mkdir()
    settings.write_text('[quality]\nname = "lenient"\nversion = 2\n[quality.limits]\ncomplex = 20\n')
    after = system()
    assert after["grades"]["complexity"] == "A"  # type: ignore[index]
    assert after["over_10"] == 0


def test_the_profile_decides_which_grades_make_the_overall_grade(tmp_path: Path) -> None:
    root = _tree(tmp_path / "dev_org")
    only_size = quality_profile.from_table({"overall": ["size"]})
    doc = quality.measure(root, adapter=PythonAdapter(), profile=only_size)
    assert doc["system"]["grade"] == "A"
    assert quality_profile.CLEAN.limits == {"big_file": 800, "long_function": 80, "complex": 10}


def test_without_layers_the_levels_come_from_the_imports(tmp_path: Path) -> None:
    root = tmp_path / "shop"
    root.mkdir()
    (root / "store.py").write_text("X = 1\n")
    (root / "rules.py").write_text("from shop.store import X\n")
    (root / "web.py").write_text("from shop import rules\nfrom shop.store import X\n")
    doc = quality.measure(root, adapter=PythonAdapter())
    layers = {m["module"]: m["layer"] for m in doc["modules"]}
    assert layers == {"store": "level 0", "rules": "level 1", "web": "level 2"}
    assert [(row["layer"], row["rank"]) for row in doc["layers"]] == [
        ("level 0", 0),
        ("level 1", 1),
        ("level 2", 2),
    ]
    assert doc["system"]["upward_imports"] == 0
    no_layers = quality_profile.from_table({"layers": {}})
    dev_tree = quality.measure(_tree(tmp_path / "dev_org"), adapter=PythonAdapter(), profile=no_layers)
    assert {m["module"]: m["layer"] for m in dev_tree["modules"]}["cli"] == "level 2"


class _BlindAdapter:
    """An adapter that reads file sizes only: no functions, no imports."""

    name = "blind"

    def files(self, root: Path) -> list[Path]:
        return sorted(root.glob("*.txt"))

    def read(self, root: Path, path: Path) -> FileFacts:
        assert path.is_relative_to(root)
        lines = path.read_text().count("\n")
        return FileFacts(path=path.name, lines=lines, functions=None, classes=None, imports=None)


def test_the_document_names_its_profile_and_leaves_the_unmeasured_null(tmp_path: Path) -> None:
    (tmp_path / "a.txt").write_text("one\ntwo\n")
    doc = quality.measure(tmp_path, adapter=_BlindAdapter())
    assert doc["profile"] == {"name": "clean", "version": 1}
    assert doc["adapter"] == "blind"
    (mod,) = doc["modules"]
    assert mod["lines"] == 2
    assert (mod["cc_max"], mod["over_10"], mod["functions"], mod["upward_imports"]) == (
        None,
        None,
        None,
        None,
    )
    assert (mod["grades"]["complexity"], mod["grades"]["coupling"], mod["grades"]["size"]) == (
        None,
        None,
        "A",
    )
    assert mod["grade"] == "A"
    assert ratchet.worsenings(doc, doc) == []
    unknown = FunctionFacts("f", 3, None, None, None, None)
    assert unknown.complexity is None


SOURCE = Path(__file__).resolve().parents[7] / "src" / "dev_org"
SHARED_HELPERS = (
    "model.results.actual_files",
    "model.board.dependency_graph",
    "model.results.junit_results",
    "model.results.generation_lock",
)


def test_the_shared_helpers_are_core_common_so_their_users_import_nothing_upward() -> None:
    profile = quality_profile.CLEAN
    for name in SHARED_HELPERS:
        assert profile.layer_of(name) == "core-common", name
    doc = quality.measure(SOURCE, adapter=PythonAdapter())
    upward = {m["module"]: m["upward_imports"] for m in doc["modules"]}
    names = ("model.board.board", "model.board.lifecycle", "foundation.state")
    assert {name: upward[name] for name in names} == {
        "model.board.board": 0,
        "model.board.lifecycle": 0,
        "foundation.state": 0,
    }


def test_the_four_once_real_upward_imports_are_gone() -> None:
    """The store, the runtime, the service and loop control import nothing above them (issue #2229)."""
    doc = quality.measure(SOURCE, adapter=PythonAdapter())
    upward = {m["module"]: m["upward_imports"] for m in doc["modules"]}
    names = (
        "foundation.state",
        "adapters.machines.runtime",
        "service.loop.service",
        "service.loop.loop_control",
        "service.loop.cli_errors",
    )
    assert {name: upward[name] for name in names} == dict.fromkeys(names, 0)
    assert quality_profile.CLEAN.layer_of("service.loop.cli_errors") == "service"


def _upward_from_core_common(root: Path) -> list[str]:
    """Each import from a core-common module of ``root`` into a layer ranked above core-common."""
    profile = quality_profile.CLEAN
    adapter = PythonAdapter()
    known = {quality.module_of(p.relative_to(root), profile) for p in adapter.files(root)}
    floor = profile.ranks["core-common"]
    wrong = []
    for path in sorted(adapter.files(root)):
        module = quality.module_of(path.relative_to(root), profile)
        if profile.layer_of(module) != "core-common":
            continue
        for name in adapter.read(root, path).imports or ():
            target = quality.target_module(name, known, profile)
            above = profile.layer_of(target) if target and target != module else None
            if above and profile.ranks.get(above, 0) > floor:
                wrong.append(f"{module} imports dev_org.{name} (layer {above})")
    return wrong


def test_no_core_common_module_imports_a_higher_layer() -> None:
    assert (SOURCE / "model" / "names" / "labels.py").exists()
    assert _upward_from_core_common(SOURCE) == []


def test_the_core_common_check_names_a_helper_that_imports_upward(tmp_path: Path) -> None:
    root = tmp_path / "dev_org"
    (root / "model" / "names").mkdir(parents=True)
    (root / "core" / "merge" / "steps").mkdir(parents=True)
    (root / "model" / "names" / "labels.py").write_text("from dev_org.core.merge.steps.merge import x\n")
    (root / "core" / "merge" / "steps" / "merge.py").write_text("x = 1\n")
    assert _upward_from_core_common(root) == [
        "model.names.labels imports dev_org.core.merge.steps.merge.x (layer core)"
    ]


COMPOSITION = ("service.delivery.attempts", "service.loop.loop_wiring", "service.loop.service")


def test_the_composition_modules_share_the_service_layer() -> None:
    """docs/design/module-map.md puts attempts, loop wiring and service in one layer.

    A composition module left out of the profile falls to the bottom layer, so
    every import it keeps from the service it left counts as upward, and each
    move out of ``service.py`` raises its upward count on the quality ratchet.
    """
    profile = quality_profile.CLEAN
    assert {name: profile.layer_of(name) for name in COMPOSITION} == dict.fromkeys(COMPOSITION, "service")
    doc = quality.measure(SOURCE, adapter=PythonAdapter())
    upward = {m["module"]: m["upward_imports"] for m in doc["modules"]}
    assert upward["service.loop.loop_wiring"] == 0


MODULE_MAP = SOURCE.parents[1] / "docs" / "design" / "module-map.md"

# The top-level modules issue #2219 placed by their job.
PLACED_BY_JOB = frozenset(
    {
        "entries.cli.quality_refresh",
        "service.journal.quality_backfill",
        "service.delivery.attempt_time",
        "service.loop.checkout_staleness",
        "service.hosts.hub_facts",
        "service.journal.sinks",
        "service.delivery.steer",
        "service.hosts.gh_auth",
        "service.hosts.workspace_wiring",
        "service.delivery.engine_choice",
        "service.loop.loop_control",
        "service.loop.service",
        "adapters.machines.runtime",
        "foundation.state",
    }
)


def _folders_cut_out_of_the_service() -> set[str]:
    """The measured module each service slice (S1, S2, ...) of the module map moves code into, by its first path."""
    folders = set()
    for line in MODULE_MAP.read_text().splitlines():
        cells = [cell.strip() for cell in line.split("|")]
        if len(cells) > 3 and cells[1][:1] == "S" and cells[1][1:].isdigit():
            first = cells[3].split(",")[0].split()[0]
            folders.add(quality.module_of(Path(first + "__init__.py" if first.endswith("/") else first)))
    return folders


def test_no_module_cut_out_of_the_service_falls_to_the_bottom_layer() -> None:
    """A slice that leaves the service is measured in a named layer (issue #2058).

    In the default layer every import it keeps from the service counts as
    upward, so moving code out of ``service.py`` would fail the quality
    ratchet on that count alone, as it did for the loop wiring.
    """
    folders = _folders_cut_out_of_the_service()
    assert {"service.delivery.attempts", "service.loop.loop_wiring"} <= folders
    profile = quality_profile.CLEAN
    fallen = {f for f in folders if profile.layer_of(f) == profile.default_layer}
    assert not fallen


def test_every_module_of_issue_2219_is_named_with_a_reason() -> None:
    """Each module sits in a named layer, and its entry is preceded by a reason (issue #2219)."""
    profile = quality_profile.CLEAN
    lines = (SOURCE / "core" / "observe" / "quality" / "quality" / "profile.py").read_text().splitlines()
    for name in PLACED_BY_JOB:
        assert name in profile.members, name
        at = next(i for i, line in enumerate(lines) if line.strip().startswith(f'"{name}":'))
        assert lines[at - 1].strip().startswith("#"), name


def test_the_system_has_fewer_than_ten_upward_imports() -> None:
    """Placed by their job, the modules leave fewer than ten imports up the layers (issue #2219)."""
    doc = quality.measure(SOURCE, adapter=PythonAdapter())
    assert sum(entry["imports"] for entry in doc["upward"]) < 10


RATCHET_NAMES = ("worsenings", "coverage_falls", "causes", "describe", "RATCHET_MEASURES", "_bars", "_fold")


def test_the_ratchet_lives_in_its_own_file_and_not_in_the_measure() -> None:
    """Comparing, finding causes and wording the refusal are the ratchet's own (issue #5255)."""
    assert [name for name in RATCHET_NAMES if not hasattr(ratchet, name)] == []
    assert [name for name in RATCHET_NAMES if hasattr(quality, name)] == []
