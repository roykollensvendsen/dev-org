"""The rewrite of the printed module list keeps the module-map note true (issue #2129).

A delivery that added a use to a ``module.toml`` went red in CI until the note
was edited by hand (PR #2126). These tests change a module's uses in a
throwaway copy and show the documented comparison failing before the rewrite
and passing after it.

Since issue #4315 only main's upkeep runs the rewrite: a delivery that adds
a use passes its checks with the note left as main has it.
"""

import argparse
import pathlib
import shutil
import subprocess
import sys
from typing import TYPE_CHECKING

sys.path.insert(0, str(pathlib.Path(__file__).parent.parent / "scripts"))

import sync_documented_output as sync_script

from dev_org.entries.commands import check

if TYPE_CHECKING:
    import pytest

ROOT = pathlib.Path(__file__).parent.parent
PAGE = ROOT / "docs" / "design" / "module-map.md"
SOURCE = ROOT / "src" / "dev_org"
WORKSPACE = "core/delivery/workspace/workspace/module.toml"


def _copy(tmp_path: pathlib.Path) -> tuple[pathlib.Path, pathlib.Path]:
    """A throwaway page and a source tree holding only the module declarations."""
    source = tmp_path / "dev_org"
    for toml in SOURCE.rglob("module.toml"):
        target = source / toml.relative_to(SOURCE)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(toml, target)
    page = tmp_path / "module-map.md"
    shutil.copy(PAGE, page)
    return page, source


def _add_use(source: pathlib.Path, use: str) -> None:
    toml = source / WORKSPACE
    toml.write_text(toml.read_text().replace("uses = [\n", f'uses = [\n    "{use}",\n', 1))


def _page_says(page: pathlib.Path) -> str:
    """What the page says `dev-org modules` prints, read the way the documented test reads it.

    The documented-command test takes every line after ``$ dev-org modules``
    up to the next command or the end of the fence, and compares it stripped.
    """
    lines = page.read_text().splitlines()
    start = lines.index(sync_script.COMMAND) + 1
    end = next(i for i in range(start, len(lines)) if lines[i].startswith(("```", "$ ")))
    return "\n".join(lines[start:end]).strip()


def _prints(source: pathlib.Path) -> str:
    return "\n".join(sync_script.real_output(source)).strip()


def test_a_new_use_makes_the_page_stale_until_the_rewrite(tmp_path: pathlib.Path) -> None:
    page, source = _copy(tmp_path)
    _add_use(source, "dev_org.core.merge.drafts.ready_pr_guard")
    assert _page_says(page) != _prints(source), "the copy must be stale before the rewrite"
    assert sync_script.main(["--check", "--page", str(page), "--source", str(source)]) == 1
    assert sync_script.main(["--page", str(page), "--source", str(source)]) == 0
    assert _page_says(page) == _prints(source)
    assert "  -> dev_org.core.merge.drafts.ready_pr_guard [module]" in page.read_text()
    assert sync_script.main(["--check", "--page", str(page), "--source", str(source)]) == 0


def test_the_rewrite_leaves_the_rest_of_the_page_alone(tmp_path: pathlib.Path) -> None:
    page, source = _copy(tmp_path)
    before = page.read_text()
    _add_use(source, "dev_org.core.merge.drafts.ready_pr_guard")
    sync_script.sync(page, source)
    after = page.read_text()
    line = f"\n{sync_script.COMMAND}\n"
    head = before.split(line)[0]
    tail = before.split(line)[1].split("```", 1)[1]
    assert after.startswith(head)
    assert after.endswith(tail)


def test_the_stale_check_names_the_rewrite_command(tmp_path: pathlib.Path) -> None:
    page, source = _copy(tmp_path)
    _add_use(source, "dev_org.core.merge.drafts.ready_pr_guard")
    run = subprocess.run(
        [
            sys.executable,
            str(ROOT / "scripts" / "sync_documented_output.py"),
            "--check",
            "--page",
            str(page),
            "--source",
            str(source),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert run.returncode == 1
    assert sync_script.REWRITE in run.stdout


def test_the_real_modules_are_read_but_the_page_is_left_to_main() -> None:
    """A delivery's checks read every ``module.toml``, but never refuse a stale printed list (issue #4315)."""
    assert sync_script.real_output(SOURCE)[0].startswith("MODULES ")
    assert not [gate for gate in check.GENERATOR_GATES if "sync_documented_output" in gate]


def test_dev_org_check_passes_a_stale_page(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    ran: list[str] = []

    def fake_run(gate: str, **_: object) -> subprocess.CompletedProcess[str]:
        ran.append(gate)
        return subprocess.CompletedProcess(gate, 0, "", "")

    monkeypatch.setattr(check.board_wiring, "install_hooks", lambda: None)
    monkeypatch.setattr(check.subprocess, "run", fake_run)
    assert check.check(argparse.Namespace()) == 0
    assert not [gate for gate in ran if sync_script.REWRITE in gate]
    assert "All checks passed!" in capsys.readouterr().out
