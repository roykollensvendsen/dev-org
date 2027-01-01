"""``dev-org check --shuffle`` runs the suite in a shuffled order it can replay (issue #5548).

DEL-R66 and GEN-R50 say no test may lean on another or on the order they run
in. A plain run keeps one fixed order, so the check can shuffle on request,
print the seed, and run exactly that order again from the seed.
"""

from __future__ import annotations

import pathlib
import shlex
import subprocess
import sys
from typing import TYPE_CHECKING

import pytest
from _nested_run import plain_env

from dev_org import cli
from dev_org.entries.cli.cli_shell import CliError
from dev_org.entries.commands import check
from dev_org.service.hosts import board_wiring

if TYPE_CHECKING:
    import argparse

REPO = pathlib.Path(__file__).resolve().parent.parent
NAMES = [f"test_{index:02d}" for index in range(20)]


def _suite(folder: pathlib.Path) -> pathlib.Path:
    """A small suite of twenty tests, written in a known order."""
    (folder / "test_many.py").write_text("".join(f"def {name}():\n    pass\n\n\n" for name in NAMES))
    return folder


def _order(folder: pathlib.Path, extra: list[str]) -> list[str]:
    """The order pytest runs the small suite in under this repository's own settings."""
    env = {
        key: value
        for key, value in plain_env().items()
        if key not in {"PYTEST_CURRENT_TEST", "PYTEST_ADDOPTS"}
    }
    config = ["-c", str(REPO / "pyproject.toml"), "--rootdir", str(folder)]
    command = [sys.executable, "-m", "pytest", "--collect-only", "-q", "-p", "no:cacheprovider", *config]
    done = subprocess.run(
        [*command, *extra, str(folder)], cwd=folder, env=env, capture_output=True, text=True, check=False
    )
    assert done.returncode == 0, done.stdout + done.stderr
    return [line.split("::")[-1] for line in done.stdout.splitlines() if "::" in line]


def _shuffle_args(seed: int) -> list[str]:
    """The ordering arguments of the command ``dev-org check --shuffle <seed>`` runs."""
    words = shlex.split(check.shuffle_command(seed, 1))
    return words[words.index("-p") : words.index("-n")]


def _shuffled(monkeypatch: pytest.MonkeyPatch, seed: str) -> list[str]:
    """The shuffle gates as an operator's shell would build them, outside pytest."""
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    monkeypatch.setattr(check, "_test_workers", lambda: 3)
    return check.shuffle_gates(seed)


def test_a_plain_run_keeps_the_fixed_order(tmp_path: pathlib.Path) -> None:
    folder = _suite(tmp_path)
    assert _order(folder, []) == NAMES
    assert _order(folder, []) == NAMES


def test_the_same_seed_gives_the_same_order_twice(tmp_path: pathlib.Path) -> None:
    folder = _suite(tmp_path)
    first = _order(folder, _shuffle_args(4711))
    assert first == _order(folder, _shuffle_args(4711))
    assert first != NAMES
    assert sorted(first) == NAMES
    assert _order(folder, _shuffle_args(4712)) != first


def test_shuffle_with_a_seed_runs_that_order_and_prints_how_to_replay_it(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    suite = _shuffled(monkeypatch, "4711")[-1]
    assert check.shuffle_command(4711, 3) in suite
    assert "--splits" not in suite
    printed = capsys.readouterr().out
    assert "shuffle seed: 4711 (replay: dev-org check --shuffle 4711)" in printed


def test_shuffle_without_a_seed_draws_one_and_prints_it(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    suite = _shuffled(monkeypatch, "")[-1]
    printed = capsys.readouterr().out
    seed = int(printed.split("shuffle seed: ", 1)[1].split()[0])
    assert check.shuffle_command(seed, 3) in suite
    assert check.fast_gates() == _shuffled(monkeypatch, "1")[:-1]


def test_a_seed_that_is_not_a_number_is_refused() -> None:
    with pytest.raises(CliError):
        check.shuffle_seed("abc")


def _parsed(*words: str) -> argparse.Namespace:
    return cli.build_parser().parse_args(["check", *words])


def test_dev_org_check_shuffle_runs_the_shuffle_gates(monkeypatch: pytest.MonkeyPatch) -> None:
    ran: list[list[str]] = []
    monkeypatch.setattr(board_wiring, "install_hooks", lambda: None)
    monkeypatch.setattr(check, "shuffle_gates", lambda seed: [f"shuffle {seed}"])
    monkeypatch.setattr(check, "_gates", lambda: ["plain"])
    monkeypatch.setattr(check, "_run_gates", lambda gates, _env, _timer: ran.append(gates) or [])
    for words in (["--shuffle"], ["--shuffle", "42"], []):
        assert check.check(_parsed(*words)) == 0
    assert ran == [["shuffle "], ["shuffle 42"], ["plain"]]
