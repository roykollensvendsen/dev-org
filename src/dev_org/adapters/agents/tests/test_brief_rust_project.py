"""A Rust project's brief names cargo, not uv (issue #3172, part of epic #3152)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.adapters.agents.acp import AcpAdapter
from dev_org.adapters.agents.brief import CARGO_RULE, PYTHON_ENV_RULE, for_folder
from dev_org.adapters.agents.claude_code import ClaudeCodeAdapter

if TYPE_CHECKING:
    import pathlib


def _directives() -> list[str]:
    claude = ClaudeCodeAdapter(client_factory=lambda _options: None).delivery_directive()
    acp = AcpAdapter(command="fake-acp", version="test").delivery_directive()
    return [claude, acp]


def test_a_rust_folder_gets_a_cargo_brief(tmp_path: pathlib.Path) -> None:
    (tmp_path / "Cargo.toml").write_text('[package]\nname = "x"\n')
    for directive in _directives():
        brief = for_folder(directive, str(tmp_path))
        assert CARGO_RULE in brief
        for command in ("cargo build", "cargo test", "cargo clippy"):
            assert command in brief
        assert "uv run" not in brief
        assert "pytest" not in brief


def test_a_rust_brief_never_names_dev_orgs_own_tests(tmp_path: pathlib.Path) -> None:
    """A Rust repository has no ratchet tests and no ``src/dev_org`` (issue #3155)."""
    (tmp_path / "Cargo.toml").write_text('[package]\nname = "x"\n')
    for directive in _directives():
        brief = for_folder(directive, str(tmp_path))
        named = [
            word
            for word in ("test_quality_ratchet", "test_complexity_ratchet", "src/dev_org")
            if word in brief
        ]
        assert (named, CARGO_RULE in brief) == ([], True)


def test_a_python_folder_keeps_its_brief(tmp_path: pathlib.Path) -> None:
    (tmp_path / "pyproject.toml").write_text("[project]\n")
    for directive in _directives():
        assert for_folder(directive, str(tmp_path)) == directive
        assert PYTHON_ENV_RULE in directive
    assert for_folder("unchanged", None) == "unchanged"
