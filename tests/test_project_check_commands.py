"""A second repository runs its own checks, dev-org keeps its own (issue #3155)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org import settings
from dev_org.core.delivery.checks import chosen_check_commands

if TYPE_CHECKING:
    import pathlib

    import pytest

OWN = "uv run --all-extras dev-org check"
RUST = ("cargo fmt --check", "cargo clippy -- -D warnings", "cargo test")


def _settings(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch, text: str) -> None:
    path = tmp_path / "config.toml"
    path.write_text(text, encoding="utf-8")
    monkeypatch.setattr(settings, "PROJECT_SETTINGS_FILE", path)


def test_rust_repository_runs_its_cargo_checks_and_dev_org_keeps_its_own(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _settings(
        tmp_path,
        monkeypatch,
        '[checks."roy/rust-demo"]\n'
        'commands = ["cargo fmt --check", "cargo clippy -- -D warnings", "cargo test"]\n',
    )
    rust = chosen_check_commands(settings.project_check_commands("roy/rust-demo"), OWN)
    own = chosen_check_commands(settings.project_check_commands("roy/dev-org"), OWN)
    assert (rust, own) == (RUST, (OWN,))


def test_a_broken_check_list_keeps_dev_orgs_own_check(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _settings(tmp_path, monkeypatch, '[checks."roy/rust-demo"]\ncommands = [1, 2]\n')
    assert chosen_check_commands(settings.project_check_commands("roy/rust-demo"), OWN) == (OWN,)
