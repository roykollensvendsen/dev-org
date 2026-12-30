"""Every module directly under the package has a layer by name (issue #4882).

A module the layer map leaves out falls to the default bottom layer, and
every import it takes from above counts as upward. On 26.12 that turned the
coupling grade from C to D for six hours unseen, so the map must name each one.
"""

from __future__ import annotations

import pathlib

from dev_org.core.quality.profile import CLEAN

#: The measured package.
PACKAGE = pathlib.Path(__file__).resolve().parents[5] / "src" / "dev_org"


def top_modules(package: pathlib.Path) -> list[str]:
    """The modules directly under ``package``: its Python files and its sub-packages."""
    files = [p.stem for p in package.glob("*.py") if not p.name.startswith("_")]
    folders = [p.name for p in package.iterdir() if p.is_dir() and any(p.glob("*.py"))]
    return sorted(files + folders)


def unplaced(package: pathlib.Path, members: dict[str, str]) -> list[str]:
    """The top modules of ``package`` that ``members`` gives no layer."""
    return [m for m in top_modules(package) if m not in members]


def test_every_top_module_has_its_layer_in_the_map() -> None:
    missing = unplaced(PACKAGE, CLEAN.members)
    lines = "\n".join(f'    "{m}": "<layer>",' for m in missing)
    assert not missing, (
        "these modules have no layer in src/dev_org/core/quality/profile.py, so they fall to"
        f" the bottom layer and their imports count as upward; add to _CLEAN_MEMBERS:\n{lines}"
    )


def test_the_decouple_skill_asks_for_the_layer_and_both_measures() -> None:
    """A moved module gets its layer in the same pull request; cost and grade are read before and after."""
    text = " ".join((PACKAGE.parent.parent / "skills" / "dev-org-decouple" / "SKILL.md").read_text().split())
    assert "A moved or new module gets its layer in the same pull request" in text
    assert "Read the coupling grade too, before and after" in text
    assert "Put the propagation cost and the coupling grade, before and after" in text


def test_a_new_module_left_out_of_the_map_is_named(tmp_path: pathlib.Path) -> None:
    (tmp_path / "placed.py").write_text("", encoding="utf-8")
    (tmp_path / "fresh.py").write_text("", encoding="utf-8")
    (tmp_path / "parts").mkdir()
    (tmp_path / "parts" / "__init__.py").write_text("", encoding="utf-8")
    assert unplaced(tmp_path, {"placed": "service"}) == ["fresh", "parts"]
