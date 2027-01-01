"""A second repository runs its own checks, dev-org keeps its own (issue #3155)."""

from __future__ import annotations

import argparse
import operator
from typing import TYPE_CHECKING

from dev_org.adapters.machines.runtime.check_box import CheckBox
from dev_org.service import settings
from dev_org.service.delivery import delivery_wiring
from dev_org.service.delivery.attempts import run as attempt_run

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
    rust = settings.project_check_commands("roy/rust-demo") or (OWN,)
    own = settings.project_check_commands("roy/dev-org") or (OWN,)
    assert (rust, own) == (RUST, (OWN,))


def test_a_broken_check_list_keeps_dev_orgs_own_check(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _settings(tmp_path, monkeypatch, '[checks."roy/rust-demo"]\ncommands = [1, 2]\n')
    assert settings.project_check_commands("roy/rust-demo") == ()


def test_a_real_rust_delivery_hands_its_cargo_checks_to_the_sealed_box(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The runner as ``dev-org deliver`` builds it runs the Rust checks in the check box."""
    _settings(tmp_path, monkeypatch, '[checks."roy/rust-demo"]\ncommands = ["cargo test"]\n')
    run = operator.attrgetter("_Run")(attempt_run)(
        seams=delivery_wiring,
        args=argparse.Namespace(repo="roy/rust-demo"),
        external_id="GH-1",
        delivered=None,
        workspace=tmp_path / "checkout",
    )
    runner = operator.attrgetter("_runner")(attempt_run)(run, None, None, None)
    assert operator.attrgetter("verify_commands")(runner) == ("cargo test",)
    assert isinstance(operator.attrgetter("check_runner")(runner), CheckBox)
