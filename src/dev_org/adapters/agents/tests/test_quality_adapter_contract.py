"""The quality adapters read the language contract from the core (issue #3490, epic #3322).

The language contract lives in ``dev_org.model.contracts.adapter_contracts.language``
(ADR-DEV-043). The Python and Rust quality adapters, and the quality command
that picks between them, import it from there rather than through the old
address ``dev_org.adapters.agents.protocol``. The move changes no grade.
"""

from __future__ import annotations

import argparse
import ast
import importlib
import json
from pathlib import Path
from typing import Any

import pytest

from dev_org.adapters.agents.quality_python import PythonAdapter
from dev_org.adapters.agents.quality_rust import RustAdapter
from dev_org.core.observe.quality.quality import deliveries as quality_deliveries
from dev_org.entries.commands import quality as quality_cmd
from dev_org.model.contracts.adapter_contracts import language

SRC = Path(__file__).resolve().parents[5] / "src" / "dev_org"
READERS = (
    "adapters/agents/quality_python/__init__.py",
    "adapters/agents/quality_python/jobs.py",
    "adapters/agents/quality_rust/__init__.py",
    "adapters/agents/quality_rust/functions.py",
    "entries/commands/quality/__init__.py",
)
NAMES = ("ClassFacts", "FileFacts", "FunctionFacts", "LanguageAdapter", "Unit")
CRATE = {
    "Cargo.toml": '[package]\nname = "trial"\nversion = "0.1.0"\n',
    "src/lib.rs": "mod lane;\nfn run(a: u8) -> u8 {\n    if a > 1 { a } else { 0 }\n}\n",
    "src/lane.rs": "pub struct Lane;\nfn open() -> u8 {\n    1\n}\n",
}
PACKAGE = {
    "pyproject.toml": '[project]\nname = "trial"\n',
    "src/dev_org/__init__.py": "",
    "src/dev_org/lane.py": "class Lane:\n    pass\n\n\n"
    "def open(a):\n    if a:\n        return 1\n    return 0\n",
}


def _imported_from(rel: str) -> set[str]:
    tree = ast.parse((SRC / rel).read_text(encoding="utf-8"))
    return {node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom) and node.module}


def _tree(root: Path, files: dict[str, str]) -> Path:
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")
    return root


def _document(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch, root: Path
) -> dict[str, Any]:
    monkeypatch.setattr(quality_deliveries, "recent", dict)
    monkeypatch.chdir(root)
    assert quality_cmd.quality_command(argparse.Namespace(json=True)) == 0
    doc = dict(json.loads(capsys.readouterr().out))
    # the clock time of each measurement; two runs a second apart differ in it alone
    doc.pop("measured_at", None)
    return doc


@pytest.mark.parametrize("rel", READERS)
def test_the_quality_adapters_read_the_language_contract_from_the_core(rel: str) -> None:
    """Issue #3490 AC1: each reader names the core address and never the old one."""
    modules = _imported_from(rel)
    assert "dev_org.adapters.agents.protocol" not in modules
    assert "dev_org.model.contracts.adapter_contracts.language" in modules


def test_the_quality_document_is_unchanged_by_the_contract_move(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Issue #3490 AC2: the old address names the same types, so the measured document cannot differ."""
    old_address = importlib.import_module("dev_org.adapters.agents.protocol")
    for name in NAMES:
        assert getattr(old_address, name) is getattr(language, name)
    package = _tree(tmp_path / "package", PACKAGE)
    root = package / "src" / "dev_org"
    facts = PythonAdapter().read(root, root / "lane.py")
    assert isinstance(facts, language.FileFacts)
    assert [type(f) for f in facts.functions or ()] == [language.FunctionFacts]
    assert [type(c) for c in facts.classes or ()] == [language.ClassFacts]
    first = _document(capsys, monkeypatch, package)
    assert first["adapter"] == "python"
    assert _document(capsys, monkeypatch, package) == first
    crate = _tree(tmp_path / "crate", CRATE)
    assert isinstance(RustAdapter().read(crate, crate / "src" / "lane.rs"), language.FileFacts)
    rust = _document(capsys, monkeypatch, crate)
    assert rust["adapter"] == "rust"
    assert {row["module"] for row in rust["modules"]} == {"lib", "lane"}
