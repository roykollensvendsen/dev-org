"""A Rust delivery's brief names the cargo checks it must pass (issue #3205, part of epic #3152)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.adapters.agents.acp import AcpAdapter
from dev_org.adapters.agents.brief import CARGO_EVIDENCE_RULE, EVIDENCE_RULE, for_folder
from dev_org.adapters.agents.claude_code import ClaudeCodeAdapter
from dev_org.core.delivery.steps.delivery.evidence import read_junit_results
from dev_org.model.results.cargo_results import CARGO_OUTPUT, is_rust_project

if TYPE_CHECKING:
    import pathlib


def _directives() -> list[str]:
    claude = ClaudeCodeAdapter(client_factory=None).delivery_directive()
    acp = AcpAdapter(command="fake-acp", version="test").delivery_directive()
    return [claude, acp]


def test_a_rust_brief_names_cargo_test_and_module_paths(tmp_path: pathlib.Path) -> None:
    (tmp_path / "Cargo.toml").write_text('[package]\nname = "x"\n')
    for directive in _directives():
        brief = for_folder(directive, str(tmp_path))
        assert CARGO_EVIDENCE_RULE in brief
        assert EVIDENCE_RULE not in brief
        assert "cargo test" in brief
        assert "`module::test_name`" in brief
        assert "pytest" not in brief


def test_a_python_brief_is_unchanged_word_for_word(tmp_path: pathlib.Path) -> None:
    python = tmp_path / "python"
    python.mkdir()
    (python / "pyproject.toml").write_text("[project]\n")
    both = tmp_path / "both"
    both.mkdir()
    (both / "pyproject.toml").write_text("[project]\n")
    (both / "Cargo.toml").write_text('[package]\nname = "x"\n')
    for directive in _directives():
        assert EVIDENCE_RULE in directive
        assert for_folder(directive, str(python)) == directive
        assert for_folder(directive, str(both)) == directive


def test_the_brief_and_the_evidence_reader_share_one_language_choice(tmp_path: pathlib.Path) -> None:
    (tmp_path / "Cargo.toml").write_text('[package]\nname = "x"\n')
    note = tmp_path / ".devorg" / "junit.xml"
    note.parent.mkdir()
    note.write_text('<testsuite><testcase classname="t" name="stale"/></testsuite>')
    (tmp_path / CARGO_OUTPUT).write_text("test tests::adds ... ok\n")
    assert is_rust_project(tmp_path)
    assert CARGO_EVIDENCE_RULE in for_folder(_directives()[0], str(tmp_path))
    assert read_junit_results(tmp_path) == {"tests::adds": "passed", "adds": "passed"}
