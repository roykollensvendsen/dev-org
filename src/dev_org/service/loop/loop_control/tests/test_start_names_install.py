"""The loop's start record names the copy of dev-org it runs from (issue #6114, DEL-R35)."""

from __future__ import annotations

import json
import subprocess
from functools import partial
from typing import TYPE_CHECKING

from dev_org.core.board.loop.board_loop import BoardLoop
from dev_org.entries.commands.work import loop_stop_reason
from dev_org.service.loop.loop_control import install_copy

if TYPE_CHECKING:
    from pathlib import Path


def _git(folder: Path, *args: str) -> str:
    """Run git in ``folder`` and hand back what it printed."""
    done = subprocess.run(["git", "-C", str(folder), *args], capture_output=True, text=True, check=True)
    return done.stdout.strip()


def _checkout(tmp_path: Path) -> Path:
    """A throwaway checkout with a dev_org package folder committed in it."""
    root = tmp_path / "checkout"
    package = root / "src" / "dev_org"
    package.mkdir(parents=True)
    (package / "__init__.py").write_text("", encoding="utf-8")
    _git(root, "init", "-q")
    _git(root, "add", ".")
    _git(root, "-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-qm", "start")
    return package


def _installed(tmp_path: Path) -> Path:
    """A throwaway installed copy: a package folder in no git work tree."""
    package = tmp_path / "site-packages" / "dev_org"
    package.mkdir(parents=True)
    (package / "__init__.py").write_text("", encoding="utf-8")
    return package


def _start_once(package: Path, trace: Path) -> dict[str, object]:
    """Start a real board loop once from ``package`` and read its ``loop.started`` back from the trace."""

    def emit(event_type: str, payload: dict[str, object]) -> None:
        with trace.open("a", encoding="utf-8") as out:
            out.write(json.dumps({"event_type": event_type, "payload": payload}) + "\n")

    loop = BoardLoop(fetch=list, deliver=lambda _issue: None, on_event=emit)
    reasons = loop_stop_reason.StopReasons(loop, emit)
    reasons.install = partial(install_copy.install_facts, package)
    reasons.run(lambda: loop.run(max_cycles=1, interval_s=0))
    records = [json.loads(line) for line in trace.read_text(encoding="utf-8").splitlines()]
    [started] = [record["payload"] for record in records if record["event_type"] == "loop.started"]
    return dict(started)


def test_a_start_from_a_checkout_names_its_root_and_head_commit(tmp_path: Path) -> None:
    package = _checkout(tmp_path)
    started = _start_once(package, tmp_path / "follow.jsonl")
    assert started["install_kind"] == "checkout"
    assert started["install_path"] == str((tmp_path / "checkout").resolve())
    assert started["install_commit"] == _git(package, "rev-parse", "HEAD")


def test_a_start_from_an_installed_copy_names_its_folder_and_no_commit(tmp_path: Path) -> None:
    package = _installed(tmp_path)
    started = _start_once(package, tmp_path / "follow.jsonl")
    assert started["install_kind"] == "installed"
    assert started["install_path"] == str(package.resolve())
    assert started["install_commit"] is None


def test_an_untracked_copy_inside_a_checkout_counts_as_installed(tmp_path: Path) -> None:
    _checkout(tmp_path)
    venv_copy = _installed(tmp_path / "checkout" / ".venv")
    assert install_copy.install_facts(venv_copy)["install_kind"] == "installed"


def test_the_live_loop_hands_its_start_the_install_reader() -> None:
    source = (install_copy.PACKAGE_DIR / "entries" / "commands" / "work" / "__init__.py").read_text(
        encoding="utf-8"
    )
    assert "reasons.install = install_copy.install_facts" in source
