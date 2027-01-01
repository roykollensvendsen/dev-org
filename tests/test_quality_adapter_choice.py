"""The quality command measures a Rust checkout as Rust, every other as Python (issue #3225, issue #3377)."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

import pytest

from dev_org.adapters.agents.quality_python import PythonAdapter
from dev_org.adapters.agents.quality_rust import RustAdapter
from dev_org.core.observe.quality.quality import deliveries as quality_deliveries
from dev_org.core.observe.quality.quality import profile as quality_profile
from dev_org.entries.commands import quality as quality_cmd
from dev_org.service.journal import quality_reading

CRATE = {
    "Cargo.toml": '[package]\nname = "trial"\nversion = "0.1.0"\n',
    "src/lib.rs": "mod lane;\nfn run(a: u8) -> u8 {\n    if a > 1 { a } else { 0 }\n}\n",
    "src/lane.rs": "pub struct Lane;\nfn open() -> u8 {\n    1\n}\n",
}
PACKAGE = {
    "pyproject.toml": '[project]\nname = "trial"\n',
    "src/dev_org/__init__.py": "",
    "src/dev_org/lane.py": "def open(a):\n    if a:\n        return 1\n    return 0\n",
}


def _tree(root: Path, files: dict[str, str]) -> Path:
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")
    return root


def _json(capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch, root: Path) -> dict[str, Any]:
    monkeypatch.setattr(quality_deliveries, "recent", dict)
    monkeypatch.chdir(root)
    assert quality_cmd.quality_command(argparse.Namespace(json=True)) == 0
    return dict(json.loads(capsys.readouterr().out))


def test_the_service_layer_door_picks_each_checkouts_adapter_and_its_own_calls(tmp_path: Path) -> None:
    """Issue #3600 AC1: the door sits in the service layer and answers for both languages."""
    assert quality_profile.CLEAN.members["service.journal.quality_reading"] == "service"
    crate = _tree(tmp_path / "crate", CRATE)
    rust = quality_reading.adapter_for(crate)
    assert isinstance(rust, RustAdapter)
    assert quality_reading.is_rust_adapter(rust)
    assert quality_reading.rust_source(crate) == crate / "src"
    assert quality_reading.rust_coverage(crate) is None
    package = _tree(tmp_path / "package", PACKAGE)
    python = quality_reading.adapter_for(package)
    assert isinstance(python, PythonAdapter)
    assert not quality_reading.is_rust_adapter(python)
    root = package / "src" / "dev_org"
    assert [u.name for u in quality_reading.job_units(root, [root / "lane.py"])["lane.py"]] == ["open"]


def test_a_crate_is_measured_as_rust_and_a_python_package_as_before(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    crate = _tree(tmp_path / "crate", CRATE)
    package = _tree(tmp_path / "package", PACKAGE)
    assert isinstance(quality_reading.adapter_for(crate), RustAdapter)
    assert isinstance(quality_reading.adapter_for(package), PythonAdapter)
    rust = _json(capsys, monkeypatch, crate)
    assert {row["module"] for row in rust["modules"]} == {"lib", "lane"}
    python = _json(capsys, monkeypatch, package)
    assert "lane" in {row["module"] for row in python["modules"]}


def test_the_document_names_the_adapter_it_measured_with(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _json(capsys, monkeypatch, _tree(tmp_path / "crate", CRATE))["adapter"] == "rust"
    assert _json(capsys, monkeypatch, _tree(tmp_path / "package", PACKAGE))["adapter"] == "python"


def _refuse(*_args: object) -> None:
    msg = "a measuring path built an adapter of its own"
    raise AssertionError(msg)


#: Stands in for the Rust adapter's class: its name still reads, but building one fails.
REFUSED_RUST = type("Refused", (), {"name": "rust", "__init__": _refuse})


def _spy(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Count each call of the one chooser, and refuse any adapter built beside it."""
    chosen: list[str] = []
    adapter = quality_reading.adapter_for(Path.cwd())

    def counted(_checkout: Path) -> Any:
        chosen.append(adapter.name)
        return adapter

    monkeypatch.setattr(quality_reading, "adapter_for", counted)
    monkeypatch.setattr(quality_reading, "PythonAdapter", _refuse)
    monkeypatch.setattr(quality_reading, "RustAdapter", REFUSED_RUST)
    monkeypatch.setattr(quality_deliveries, "recent", dict)
    return chosen


def _run_each_path(capsys: pytest.CaptureFixture[str]) -> None:
    for args in (
        argparse.Namespace(),
        argparse.Namespace(record=True),
        argparse.Namespace(hotspots=True, json=True),
    ):
        assert quality_cmd.quality_command(args) == 0
    capsys.readouterr()


@pytest.mark.parametrize(("files", "kind"), [(CRATE, "rust"), (PACKAGE, "python")])
def test_the_plain_record_and_hotspots_paths_all_use_the_one_chooser(
    files: dict[str, str],
    kind: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.chdir(_tree(tmp_path, files))
    chosen = _spy(monkeypatch)
    _run_each_path(capsys)
    # No commit outside git, so hotspots measures again instead of reading a kept document.
    assert chosen == [kind, kind, kind]
