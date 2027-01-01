"""``dev-org modules`` reads the Rust trial crate's module rules from the trial note (issue #3179)."""

from __future__ import annotations

import json
import pathlib
import sys
from typing import TYPE_CHECKING, Any

from dev_org import cli
from dev_org.adapters.agents.quality_rust import RustAdapter

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[5] / "scripts"))

import rust_trial_reset as reset

if TYPE_CHECKING:
    import pytest

#: A small fixed crate cut as the note says: one ``mod`` folder per module.
SOURCES = {
    "Cargo.toml": '[package]\nname = "tally"\nversion = "0.1.0"\nedition = "2021"\n',
    "src/main.rs": (
        "mod args;\nmod count;\n\nuse crate::args::Choice;\nuse crate::count::words;\n\n"
        'fn main() {\n    let _ = (Choice::Words, words(""));\n}\n'
    ),
    "src/count/mod.rs": "pub fn words(text: &str) -> usize {\n    text.split_whitespace().count()\n}\n",
    "src/args/mod.rs": "pub enum Choice {\n    Words,\n}\n",
}


def _crate(root: pathlib.Path) -> pathlib.Path:
    files = SOURCES | reset.parse_module_files(reset.NOTE.read_text(encoding="utf-8"))
    for path, text in files.items():
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_text(text, encoding="utf-8")
    return root


def _graph(
    root: pathlib.Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> dict[str, Any]:
    monkeypatch.chdir(root)
    assert cli.main(["modules", "--json"]) == 0
    return dict(json.loads(capsys.readouterr().out))


def test_dev_org_modules_lists_the_trial_crates_modules_and_uses(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    graph = _graph(_crate(tmp_path), monkeypatch, capsys)
    assert graph["schema"] == "dev-org.modules.v1"
    assert [m["name"] for m in graph["modules"]] == ["tally", "tally.args", "tally.count"]
    assert all(m["uses_declared"] for m in graph["modules"])
    edges = [(e["from"], e["to"]) for e in graph["edges"]]
    assert edges == [("tally", "tally.args"), ("tally", "tally.count")]


def test_every_use_crate_line_of_the_crate_is_a_declared_use(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    root = _crate(tmp_path)
    graph = _graph(root, monkeypatch, capsys)
    declared = {(e["from"], e["to"]) for e in graph["edges"]}
    adapter = RustAdapter()
    used = set()
    for path in adapter.files(root):
        facts = adapter.read(root, path)
        folder = path.parent.relative_to(root / "src").parts
        user = ".".join(("tally", *folder))
        used |= {(user, "tally." + name.split(".")[0]) for name in facts.imports or ()}
    assert used == declared


def test_the_note_maps_mod_folders_and_use_crate_lines_to_module_rules() -> None:
    """The note says one ``mod`` folder per module, ``use crate::`` as the import, and each file's lines."""
    text = reset.NOTE.read_text(encoding="utf-8")
    section = text.partition("## Modules and layers")[2]
    assert "**One module is one `mod` folder.**" in section
    assert "**An import is a `use crate::` line.**" in section
    files = reset.parse_module_files(text)
    assert sorted(files) == ["src/args/module.toml", "src/count/module.toml", "src/module.toml"]
    for path, body in files.items():
        folder = pathlib.PurePosixPath(path).parent.relative_to("src").parts
        assert f'name = "{".".join(("tally", *folder))}"' in body
        assert "uses = [" in body


def test_dev_orgs_own_checkout_still_lists_its_own_modules(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    graph = _graph(pathlib.Path(__file__).resolve().parents[5], monkeypatch, capsys)
    assert "dev_org.adapters.gateway" in {m["name"] for m in graph["modules"]}
