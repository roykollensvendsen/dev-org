"""The spec surface reader: a page's rules, split built from target.

A proactive split starts by reading a surface page and separating the
rules already ``built`` from the ``target`` rules it must place (task
t-GH-434, the hand-made run of #388-#433). These tests pin that reading:
which file a surface name resolves to, and what the inventory holds.
"""

from __future__ import annotations

import pathlib

import pytest

from dev_org.core.plan.spec.spec_surface import parse_rule_inventory, read_surface, surface_path

ROOT = pathlib.Path(__file__).parent.parent

PAGE = """# A page

**DEMO-R1** `built` The first rule is done.
Proof: `tests/test_x.py::test_done`.

**DEMO-R2** `target` The second rule is not done yet,
and its words run over two lines.

**Example DEMO-E1.** An example, not a rule. Status: target.
<!-- not run: an example -->

```text
nothing
```

**DEMO-R3** `target` The third rule.
"""


def test_parse_rule_inventory_separates_built_from_target():
    rules = parse_rule_inventory(PAGE)
    by_id = {rule.ident: rule for rule in rules}
    assert by_id["DEMO-R1"].status == "built"
    assert by_id["DEMO-R2"].status == "target"
    assert "run over two lines" in by_id["DEMO-R2"].text
    assert "DEMO-E1" not in by_id


def test_read_surface_finds_surfaces_before_spec(tmp_path):
    """spec/surfaces/<name>.md wins; spec/<name>.md is the fallback."""
    (tmp_path / "spec" / "surfaces").mkdir(parents=True)
    (tmp_path / "spec").mkdir(exist_ok=True)
    (tmp_path / "spec" / "surfaces" / "demo.md").write_text(PAGE)
    (tmp_path / "spec" / "demo.md").write_text("**DEMO-R9** `target` The other page.\n")

    surface = read_surface(tmp_path, "demo")
    assert surface.target_ids() == ("DEMO-R2", "DEMO-R3")
    assert surface.built_ids() == ("DEMO-R1",)

    (tmp_path / "spec" / "surfaces" / "demo.md").unlink()
    fallback = read_surface(tmp_path, "demo.md")
    assert fallback.target_ids() == ("DEMO-R9",)
    assert surface_path(tmp_path, "demo").name == "demo.md"


def test_read_surface_names_both_places_it_looked(tmp_path):
    with pytest.raises(FileNotFoundError, match="spec/surfaces"):
        read_surface(tmp_path, "missing-page")


def test_the_board_page_inventory_reads_r30_as_built():
    """The real page: BOARD-R14 and BOARD-R30 are built, R28 stays target."""
    surface = read_surface(ROOT, "board-and-issues")
    assert "BOARD-R14" in surface.built_ids()
    assert "BOARD-R30" in surface.built_ids()
    assert "BOARD-R28" in surface.target_ids()
    assert surface.path.name == "board-and-issues.md"
