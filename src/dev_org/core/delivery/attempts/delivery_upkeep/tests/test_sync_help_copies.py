"""Main's upkeep rewrites the documented copies of commands' help (issue #4424).

Two pull requests that each changed a command and its help copy were green
alone and turned main red together (25.12, PR #4419). These tests show the
rewrite replacing a stale copy from the command's real output, leaving a
failing command's copy alone, and the upkeep pushing the rewrite from main.
"""

from __future__ import annotations

import importlib.util
import pathlib
import subprocess
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[7] / "scripts"))

import sync_help_copies as help_copies

from dev_org.core.delivery.attempts.delivery_upkeep.generators import DRAWN_ON_MAIN, GENERATORS

ROOT = pathlib.Path(__file__).resolve().parents[7]
_PAGE = "# Graph\n\n```console\n$ dev-org graph --help\nusage: old\n\n$ dev-org graph\nleft alone\n```\n"
_CLI = "import sys\n\n\ndef main():\n    print('usage: dev-org ' + ' '.join(sys.argv[1:]))\n    return 0\n"


def _printed(command: str, _root: pathlib.Path) -> str:
    return f"usage: {command}\nnew line"


def test_the_rewrite_replaces_only_the_help_copy() -> None:
    new = help_copies.rewritten(_PAGE, ROOT, _printed)
    copy = "$ dev-org graph --help\nusage: dev-org graph --help\nnew line\n"
    assert f"{copy}$ dev-org graph\nleft alone\n" in new
    kept = help_copies.rewritten(_PAGE, ROOT, lambda _c, _r: None)
    assert kept == _PAGE, "a failing command keeps its copy"


def test_the_owners_pages_are_left_for_a_person() -> None:
    assert help_copies.rewritten_by_upkeep("docs/views-as-json.md")
    assert help_copies.rewritten_by_upkeep("README.md")
    assert not help_copies.rewritten_by_upkeep("spec/surfaces/command-line.md")
    assert not help_copies.rewritten_by_upkeep("dev-org-specification.md")


def test_the_rewrite_is_drawn_on_main_and_never_by_a_delivery() -> None:
    script = "scripts/sync_help_copies.py"
    assert script in {generator.script for generator in DRAWN_ON_MAIN}
    assert script not in {generator.script for generator in GENERATORS}


def _git(root: pathlib.Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True)


def _origin_with_stale_copy(tmp_path: pathlib.Path) -> pathlib.Path:
    """A clone whose origin's main holds a command whose page copies an older help."""
    seed = tmp_path / "seed"
    (seed / "src" / "dev_org").mkdir(parents=True)
    (seed / "src" / "dev_org" / "__init__.py").write_text("")
    (seed / "src" / "dev_org" / "cli.py").write_text(_CLI)
    (seed / "docs" / "architecture").mkdir(parents=True)
    (seed / "docs" / "architecture" / "layers-and-imports.md").write_text("")
    (seed / "docs" / "graph.md").write_text(_PAGE)
    _git(seed, "init", "-qb", "main")
    for key, value in (("user.email", "t@example.invalid"), ("user.name", "t")):
        _git(seed, "config", key, value)
    _git(seed, "add", ".")
    _git(seed, "commit", "-qm", "a command merged without its help copy")
    subprocess.run(["git", "clone", "-q", "--bare", str(seed), str(tmp_path / "origin")], check=True)
    subprocess.run(["git", "clone", "-q", str(tmp_path / "origin"), str(tmp_path / "loop")], check=True)
    for key, value in (("user.email", "t@example.invalid"), ("user.name", "t")):
        _git(tmp_path / "loop", "config", key, value)
    return tmp_path / "loop"


def test_the_upkeep_rewrites_a_stale_help_copy_on_main(tmp_path: pathlib.Path) -> None:
    """Criterion 1 of issue #4424: main's upkeep rewrites the copy from the command's real output."""
    spec = importlib.util.spec_from_file_location("layer_diagram", ROOT / "scripts" / "layer_diagram.py")
    assert spec
    assert spec.loader
    script = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(script)
    loop = _origin_with_stale_copy(tmp_path)
    assert script.redraw_main(loop, gh=lambda _args: (0, "[]")) == "opened"
    shown = ["git", "-C", str(tmp_path / "origin"), "show", f"{script.REDRAW_BRANCH}:docs/graph.md"]
    pushed = subprocess.run(shown, check=True, capture_output=True, text=True).stdout
    assert "$ dev-org graph --help\nusage: dev-org graph --help\n$ dev-org graph\nleft alone\n" in pushed
