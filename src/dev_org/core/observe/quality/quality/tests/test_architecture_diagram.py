"""The layer and import diagram is written from the code and kept current (issue #4141)."""

from __future__ import annotations

import importlib.util
import pathlib
import subprocess
from typing import TYPE_CHECKING

from dev_org.core.observe.quality.quality import diagram
from dev_org.service.journal import quality_reading

if TYPE_CHECKING:
    from collections.abc import Sequence
    from types import ModuleType

ROOT = pathlib.Path(__file__).resolve().parents[7]
SYSTEM_DIAGRAMS = ROOT / "docs" / "architecture" / "system-diagrams.md"


def _script() -> ModuleType:
    spec = importlib.util.spec_from_file_location("layer_diagram", ROOT / "scripts" / "layer_diagram.py")
    assert spec
    assert spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _doc() -> dict[str, object]:
    modules = [
        {"module": "state", "layer": "state"},
        {"module": "core.a", "layer": "core"},
        {"module": "core.b", "layer": "core"},
        {"module": "tui", "layer": "tui"},
    ]
    layers = [
        {"layer": "state", "rank": 0},
        {"layer": "core", "rank": 3},
        {"layer": "tui", "rank": 5},
    ]
    breaks = [{"from": "state", "to": "tui", "imports": 1}]
    return {"modules": modules, "layers": layers, "path_breaks": breaks, "sdp": []}


def test_the_diagram_draws_layers_packages_and_a_rule_break_apart() -> None:
    edges = {("core.a", "state"): 3, ("core.b", "state"): 1, ("state", "tui"): 1, ("core.a", "core.b"): 2}
    page = diagram.render(_doc(), edges, diagram.STAMP.format(commit="abc1234", date="2026-12-25"))
    assert 'subgraph r3["Layer 3: core"]' in page
    assert 'n_core_core["core"]' in page
    assert "n_core_core -->|4| n_state_state" in page
    assert "n_state_state -.->|1| n_tui_tui" in page
    assert f"linkStyle 1 {diagram.BROKEN_STYLE}" in page


def test_the_diagram_names_its_commit_date_and_rule_breaking_edges() -> None:
    edges = {("core.a", "state"): 3, ("state", "tui"): 1}
    page = diagram.render(_doc(), edges, diagram.STAMP.format(commit="abc1234", date="2026-12-25"))
    assert "Made from commit abc1234 on 2026-12-25." in page
    assert "Rule-breaking edges: 1 of 2 package edges (1 module pairs break a rule)." in page
    assert diagram.body(page) == diagram.body(page.replace("abc1234", "fff0000"))


def test_the_committed_layer_diagram_is_linked_and_left_to_main() -> None:
    """A delivery that changes imports passes without redrawing the page (issue #4315)."""
    script = _script()
    assert "(layers-and-imports.md)" in SYSTEM_DIAGRAMS.read_text()
    assert script.PAGE.exists()


def _git(root: pathlib.Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True)


def _commit_import(root: pathlib.Path, name: str) -> None:
    """Add an import on the branch and commit it with the page redrawn from the branch's own code."""
    (root / "src" / "dev_org" / f"{name}.py").write_text(f"from dev_org import base as {name}\n")
    page = root / "docs" / "architecture" / "layers-and-imports.md"
    page.parent.mkdir(parents=True, exist_ok=True)
    page.write_text(quality_reading.layer_diagram(root / "src" / "dev_org", diagram.STAMP))
    _git(root, "add", ".")
    _git(root, "commit", "-qm", name)


def _two_branches(root: pathlib.Path) -> None:
    """A main with a diagram, and branches ``a`` and ``b`` that each add one import."""
    (root / "src" / "dev_org").mkdir(parents=True)
    (root / "src" / "dev_org" / "base.py").write_text("X = 1\n")
    _git(root, "init", "-qb", "main")
    _git(root, "config", "user.email", "t@example.invalid")
    _git(root, "config", "user.name", "t")
    _git(root, "add", ".")
    _git(root, "commit", "-qm", "base")
    for name in ("a", "b"):
        _git(root, "checkout", "-qb", name, "main")
        _commit_import(root, name)
    _git(root, "checkout", "-q", "main")
    _git(root, "merge", "-q", "--ff-only", "a")


def test_an_import_merged_elsewhere_does_not_refuse_another_branch(tmp_path: pathlib.Path) -> None:
    script = _script()
    _two_branches(tmp_path)
    _git(tmp_path, "checkout", "-q", "b")
    assert script.changes_imports(tmp_path, "main")
    _git(tmp_path, "checkout", "-q", "main")
    assert not script.changes_imports(tmp_path, "main"), "main after a merge is never asked to redraw"
    _git(tmp_path, "checkout", "-q", "-b", "c", "main")
    (tmp_path / "src" / "dev_org" / "base.py").write_text("X = 2\n")
    assert not script.changes_imports(tmp_path, "main"), "a branch without import changes passes a stale page"
    assert script.changes_imports(tmp_path, "no-such-base"), "without a base the check stays strict"


def test_two_branches_that_each_add_an_import_both_pass(tmp_path: pathlib.Path) -> None:
    script = _script()
    _two_branches(tmp_path)
    for branch in ("b", "main"):  # b left before a merged; main now holds a
        _git(tmp_path, "checkout", "-q", branch)
        assert script.fresh_enough(tmp_path, "main"), branch
    _git(tmp_path, "checkout", "-q", "b")
    (tmp_path / "src" / "dev_org" / "b.py").write_text("from dev_org import a as b\n")
    assert not script.fresh_enough(tmp_path, "main"), "b's own change, not redrawn, is still refused"


def test_the_rewrite_writes_only_a_stale_branch(tmp_path: pathlib.Path) -> None:
    script = _script()
    _two_branches(tmp_path)
    _git(tmp_path, "checkout", "-q", "b")
    page = tmp_path / script.PAGE.relative_to(script.ROOT)
    before = page.read_text()
    assert not script.rewrite(tmp_path, "main"), "a current branch is left untouched"
    assert page.read_text() == before
    (tmp_path / "src" / "dev_org" / "b.py").write_text("from dev_org import a as b\n")
    assert script.rewrite(tmp_path, "main"), "a branch that changes imports gets its drawing redrawn"
    assert page.read_text() != before


def _origin_with_stale_page(tmp_path: pathlib.Path) -> pathlib.Path:
    """A clone whose origin's main holds an import its committed page does not draw."""
    _two_branches(tmp_path / "seed")
    (tmp_path / "seed" / "src" / "dev_org" / "c.py").write_text("from dev_org import a as c\n")
    _git(tmp_path / "seed", "add", ".")
    _git(tmp_path / "seed", "commit", "-qm", "c")  # merged without a redraw
    subprocess.run(
        ["git", "clone", "-q", "--bare", str(tmp_path / "seed"), str(tmp_path / "origin")], check=True
    )
    subprocess.run(["git", "clone", "-q", str(tmp_path / "origin"), str(tmp_path / "loop")], check=True)
    for key, value in (("user.email", "t@example.invalid"), ("user.name", "t")):
        _git(tmp_path / "loop", "config", key, value)
    return tmp_path / "loop"


def test_the_upkeep_redraws_a_stale_main_in_one_pull_request(tmp_path: pathlib.Path) -> None:
    script = _script()
    loop = _origin_with_stale_page(tmp_path)
    asked: list[tuple[str, ...]] = []
    open_prs = ["[]"]

    def gh(args: Sequence[str]) -> tuple[int, str]:
        asked.append(tuple(args[:2]))
        return 0, open_prs[0] if args[:2] == ("pr", "list") else ""

    assert script.redraw_main(loop, gh=gh) == "opened"
    open_prs[0] = '[{"number": 7}]'
    assert script.redraw_main(loop, gh=gh) == "updated", "a second stale look adds to the open pull request"
    assert asked.count(("pr", "create")) == 1
    pushed = subprocess.run(
        [
            "git",
            "-C",
            str(tmp_path / "origin"),
            "show",
            f"{script.REDRAW_BRANCH}:docs/architecture/layers-and-imports.md",
        ],
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    assert "Made from commit " in pushed
    assert diagram.body(pushed) == diagram.body(
        quality_reading.layer_diagram(tmp_path / "seed" / "src" / "dev_org", diagram.STAMP)
    )


_STALE_LIST = "# Modules\n\n<!-- not run: a stale copy -->\n```text\n$ dev-org modules\nMODULES 0\n```\n"


def test_the_upkeep_redraws_a_stale_module_list_on_main_in_one_pull_request(
    tmp_path: pathlib.Path,
) -> None:
    """Criterion 2 of issue #4315: a stale module list on main is redrawn with the diagram."""
    script = _script()
    seed = tmp_path / "seed"
    _two_branches(seed)
    (seed / "src" / "dev_org" / "module.toml").write_text('[module]\nname = "dev_org"\nuses = []\n')
    note = seed / "docs" / "design" / "module-map.md"
    note.parent.mkdir(parents=True)
    note.write_text(_STALE_LIST)
    _git(seed, "add", ".")
    _git(seed, "commit", "-qm", "a module merged without its list")
    subprocess.run(["git", "clone", "-q", "--bare", str(seed), str(tmp_path / "origin")], check=True)
    subprocess.run(["git", "clone", "-q", str(tmp_path / "origin"), str(tmp_path / "loop")], check=True)
    for key, value in (("user.email", "t@example.invalid"), ("user.name", "t")):
        _git(tmp_path / "loop", "config", key, value)

    assert script.redraw_main(tmp_path / "loop", gh=lambda _args: (0, "[]")) == "opened"

    def pushed(path: str) -> str:
        shown = ["git", "-C", str(tmp_path / "origin"), "show", f"{script.REDRAW_BRANCH}:{path}"]
        return subprocess.run(shown, check=True, capture_output=True, text=True).stdout

    assert "MODULES 1" in pushed("docs/design/module-map.md")
    assert "dev_org\n" in pushed("docs/design/module-map.md")
    assert pushed("docs/design/module-map.md") != _STALE_LIST
