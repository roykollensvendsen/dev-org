"""The note on each interface shortcut agrees with the measure (issue #4258).

``docs/design/interface-shortcuts.md`` states how many shortcuts the checkout
holds, lists them, and sorts the 61 of 23 December by area with a fan-out
verdict per area. These tests measure the source the way ``dev-org quality
--json`` does and fail when the note's total or its rows differ, so the note
cannot go stale silently.
"""

from __future__ import annotations

import ast
import re
from collections import Counter
from functools import cache
from pathlib import Path
from typing import Any

from dev_org.adapters.agents.quality_python import PythonAdapter
from dev_org.core.observe.quality.quality import measure as quality
from dev_org.core.observe.quality.quality import profile as quality_profile

ROOT = Path(__file__).resolve().parents[7]
NOTE = ROOT / "docs" / "design" / "interface-shortcuts.md"


def _text() -> str:
    return NOTE.read_text(encoding="utf-8")


def _rows(heading: str) -> list[list[str]]:
    """The body rows of the table under the level-two ``heading``."""
    lines = _text().splitlines()
    start = lines.index(f"## {heading}")
    rows: list[list[str]] = []
    for line in lines[start + 1 :]:
        if line.startswith("## "):
            break
        if line.startswith("|"):
            rows.append([cell.strip() for cell in line.strip("|").split("|")])
    return rows[2:]


def _file(path: object) -> str:
    tail = Path(str(path)).as_posix().split("src/dev_org/")[-1]
    return f"src/dev_org/{tail}"


@cache
def _document() -> dict[str, Any]:
    """The measure of the checkout, read once for every test in this file."""
    return quality.measure(
        ROOT / "src" / "dev_org", adapter=PythonAdapter(), profile=quality_profile.load(ROOT)
    )


def _measured() -> tuple[int, list[tuple[str, str, str]]]:
    doc = _document()
    lines = [line for module in doc["modules"] for line in module.get("shortcut_lines") or []]
    found = sorted((_file(line["file"]), str(line["line"]), str(line["name"])) for line in lines)
    return doc["system"]["shortcuts"], found


def _fan_out() -> dict[str, int]:
    doc = _document()
    return {module["module"]: module["fan_out"] for module in doc["modules"]}


def test_the_notes_total_is_what_the_measure_finds_on_the_checkout() -> None:
    total, found = _measured()
    noted = re.search(r"Total on this checkout: (\d+) shortcuts", _text())
    assert noted is not None, "the note does not state the checkout's total"
    assert int(noted.group(1)) == total, "the note's total differs from the measure"
    rows = sorted(
        (row[2].strip("`"), row[3], row[4].strip("`")) for row in _rows("Shortcuts on this checkout")
    )
    assert rows == found, "the note's current shortcuts differ from the measure"


def test_the_area_table_counts_every_listed_shortcut_of_23_december() -> None:
    listed = Counter(row[0] for row in _rows("The 61 shortcuts of 23 December, by area"))
    areas = {row[0]: int(row[1]) for row in _rows("Fan-out before and after, by area")}
    assert dict(listed) == areas
    assert sum(areas.values()) == 61


def test_every_listed_shortcut_names_its_owner_or_why_it_stays() -> None:
    rows = _rows("The 61 shortcuts of 23 December, by area")
    unowned = [row for row in rows if not row[5].startswith(("`", "stays"))]
    assert not unowned, unowned


def _is_module(dotted: str) -> bool:
    base = ROOT / "src" / "dev_org" / Path(*dotted.split("."))
    return base.with_suffix(".py").is_file() or (base / "__init__.py").is_file()


def test_every_named_owner_is_a_module_on_the_checkout() -> None:
    rows = _rows("The 61 shortcuts of 23 December, by area")
    owners = {row[5].strip("`") for row in rows if row[5].startswith("`")}
    missing = sorted(owner for owner in owners if not _is_module(owner))
    assert not missing, missing


def test_every_area_gives_its_fan_out_before_after_and_now() -> None:
    rows = _rows("Fan-out before and after, by area")
    assert rows, "the note has no fan-out table"
    for row in rows:
        assert all(cell.isdigit() for cell in row[4:7]), row[0]


def test_an_area_whose_owner_imports_the_adapter_is_marked_not_worth_doing() -> None:
    for row in _rows("Fan-out before and after, by area"):
        passes = row[7].startswith("yes")
        assert row[8] == ("not worth doing" if passes else "worth doing"), row[0]


def test_no_areas_move_lowers_fan_out_by_more_than_one() -> None:
    """The note's finding: a door is one module for one module, so fan-out barely moves."""
    for row in _rows("Fan-out before and after, by area"):
        assert int(row[5]) >= int(row[4]) - 1, row[0]


def test_only_areas_owned_by_the_cores_common_part_are_worth_doing() -> None:
    rows = _rows("Fan-out before and after, by area")
    worth = sorted(row[0] for row in rows if row[8] == "worth doing")
    assert worth == ["Engine contract", "Idle refill"]
    for row in rows:
        if row[8] == "worth doing":
            assert "core-common" in row[3], row[0]


def _owner_layers(cell: str) -> dict[str, str]:
    """Each owner named in a fan-out row, with the layer the note gives it."""
    owners: dict[str, str] = {}
    waiting: list[str] = []
    for match in re.finditer(r"`([\w.]+)`|\b(service|core-common)\b", cell):
        if match.group(1):
            waiting.append(match.group(1))
            continue
        owners.update(dict.fromkeys(waiting, match.group(2)))
        waiting = []
    return owners


def test_each_owners_layer_in_the_note_is_its_measured_layer() -> None:
    """The verdicts lean on the owner's layer, so the note must name it as measured."""
    layers = {module["module"]: module["layer"] for module in _document()["modules"]}
    for row in _rows("Fan-out before and after, by area"):
        owners = _owner_layers(row[3])
        assert owners, row[0]
        wrong = {name: layer for name, layer in owners.items() if layers.get(name) != layer}
        assert not wrong, (row[0], wrong)


NOW_DRIFT = 10
"""How far main may move an area's dated *Now* reading before the note is stale."""


def _area_commands(row: list[str]) -> list[str]:
    return [c.strip().strip("`") for c in row[2].split(",") if c.strip()]


def test_each_areas_now_fan_out_is_the_sum_of_its_commands_on_the_checkout() -> None:
    """The dated reading stays near the measure; one new import must not turn it red."""
    fan_out = _fan_out()
    for row in _rows("Fan-out before and after, by area"):
        missing = [c for c in _area_commands(row) if c not in fan_out]
        assert not missing, missing
        measured = sum(fan_out[c] for c in _area_commands(row))
        assert abs(measured - int(row[6])) <= NOW_DRIFT, (row[0], measured)


ADAPTER_LAYERS = {"agents", "gateway", "machines"}


def _imported_modules(dotted: str) -> set[str]:
    base = ROOT / "src" / "dev_org" / Path(*dotted.split("."))
    paths = [base.with_suffix(".py")] if base.with_suffix(".py").is_file() else sorted(base.rglob("*.py"))
    names: set[str] = set()
    for node in (n for p in paths for n in ast.walk(ast.parse(p.read_text(encoding="utf-8")))):
        if isinstance(node, ast.ImportFrom):
            names.add(node.module or "")
        if isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
    return names


def _imports_an_adapter(dotted: str) -> bool:
    parts = (name.split(".") for name in _imported_modules(dotted))
    return any(len(p) > 2 and p[:2] == ["dev_org", "adapters"] and p[2] in ADAPTER_LAYERS for p in parts)


def test_owner_imports_the_adapter_column_is_what_the_owners_import() -> None:
    """The verdict rests on this column, so it must match the owners' own imports."""
    for row in _rows("Fan-out before and after, by area"):
        owners = _owner_layers(row[3])
        noted = row[7].startswith("yes")
        assert any(_imports_an_adapter(owner) for owner in owners) == noted, row[0]


def test_each_acceptance_criterion_is_pinned_on_this_checkout() -> None:
    """All three issue #4258 criteria hold on this checkout at once."""
    _pin_criterion_one()
    _pin_criterion_two()
    _pin_criterion_three()


def _pin_criterion_one() -> None:
    """Each listed shortcut names the module that owns it, or why it stays."""
    owned = _rows("The 61 shortcuts of 23 December, by area")
    assert all(
        row[5].startswith(("`", "stays")) and (row[5].startswith("stays") or _is_module(row[5].strip("`")))
        for row in owned
    ), "every listed shortcut lacks a real owner"


def _pin_criterion_two() -> None:
    """Every area gives a fan-out before and after and a worth-doing verdict."""
    rows = _rows("Fan-out before and after, by area")
    assert rows
    for row in rows:
        assert all(cell.isdigit() for cell in row[4:7]), row[0]
    assert sum(1 for row in rows if row[8] == "worth doing") >= 1


def _pin_criterion_three() -> None:
    """The note's total is what the measure finds on the checkout."""
    shortcuts, _found = _measured()
    total = re.search(r"Total on this checkout: (\d+) shortcuts", _text())
    assert total is not None, "the note does not state the checkout's total"
    assert int(total.group(1)) == shortcuts


def test_the_quality_document_reports_each_area_commands_fan_out() -> None:
    """``dev-org quality --json`` gives each watched command's fan-out and the note's area sums (issue #6936)."""
    reported = _document()["system"]["command_fan_out"]
    fan_out = _fan_out()
    assert reported["modules"]["entries.commands.work"]["fan_out"] == fan_out["entries.commands.work"]
    rows = _rows("Fan-out before and after, by area")
    watched = quality_profile.load(ROOT).watched_commands
    assert {row[0]: tuple(_area_commands(row)) for row in rows} == watched
    assert set(reported["areas"]) == {row[0] for row in rows}
    for row in rows:
        assert reported["areas"][row[0]] == sum(fan_out[c] for c in _area_commands(row)), row[0]


def test_each_import_the_work_command_gained_names_its_owner_and_the_moved_one_is_gone() -> None:
    """The gained imports are listed with owners, and the one marked moved is no longer imported (issue #6936)."""
    rows = _rows("What `entries.commands.work` gained since `a730ce858`")
    imports = _document()["system"]["command_fan_out"]["modules"]["entries.commands.work"]["imports"]
    assert len(rows) == 5
    for row in rows:
        moved = row[3].startswith("yes")
        assert (row[0].strip("`") in imports) != moved, row[0]
        assert row[2].startswith(("`", "stays")), row[0]
