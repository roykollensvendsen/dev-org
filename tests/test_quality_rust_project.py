"""A Rust checkout gets its own grades from the command, and other languages are refused (issue #3213)."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

import pytest

from dev_org import cli_shell
from dev_org.agents.quality_python import PythonAdapter
from dev_org.commands import quality as quality_cmd
from dev_org.core.quality import measure as quality

CRATE = Path(__file__).parent / "fixtures" / "rust_checkout"


def _printed(capsys: pytest.CaptureFixture[str]) -> dict[str, Any]:
    assert quality_cmd.quality_command(argparse.Namespace(json=True)) == 0
    return dict(json.loads(capsys.readouterr().out))


def test_a_rust_checkout_prints_one_document_with_every_grade(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(CRATE)
    doc = _printed(capsys)
    assert (doc["schema"], doc["adapter"]) == ("dev-org.quality.v1", "rust")
    assert {row["module"] for row in doc["modules"]} == {"lib", "lane"}
    assert len(doc["layers"]) == 2
    grades = [row["grade"] for row in [*doc["modules"], *doc["layers"], doc["system"]]]
    assert set(grades) <= set("ABCDE")


def test_python_is_measured_as_before_and_other_languages_are_refused_by_name(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    source = tmp_path / "python" / "src" / "dev_org"
    source.mkdir(parents=True)
    (source / "lane.py").write_text("def open(a):\n    return 1 if a else 0\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path / "python")
    doc, plain = _printed(capsys), quality.measure(source, adapter=PythonAdapter())
    assert doc["adapter"] == "python"
    assert doc["system"]["lines"] == plain["system"]["lines"]
    assert doc["system"]["cc_max"] == plain["system"]["cc_max"]
    assert doc["system"]["grades"]["complexity"] == plain["system"]["grades"]["complexity"]

    other = tmp_path / "go"
    other.mkdir()
    (other / "go.mod").write_text("module lane\n", encoding="utf-8")
    monkeypatch.chdir(other)
    with pytest.raises(cli_shell.CliError) as refused:
        quality_cmd.quality_command(argparse.Namespace(json=True))
    assert "Python" in str(refused.value)
    assert "Rust" in str(refused.value)
