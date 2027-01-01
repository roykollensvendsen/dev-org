"""The whole ``dev-org deploy`` command, through its one door to ``ssh`` itself (issue #3573).

Only the ``ssh`` and ``scp`` programs are stand-ins, found first on ``PATH``.
"""

from __future__ import annotations

import os
from typing import TYPE_CHECKING

from dev_org import cli
from dev_org.entries.commands import deploy

if TYPE_CHECKING:
    import pathlib

    import pytest

#: Logs which step each script is; the hub is there once an install has run.
FAKE_SSH = """#!/bin/sh
here=$(dirname "$0")
for script; do :; done
case "$script" in
  *"test -d"*) echo probe >> "$here/log"; [ -e "$here/hub" ]; exit ;;
  *"git clone"*) echo install >> "$here/log"; touch "$here/hub" ;;
  *"upgrade --checkout"*) echo upgrade >> "$here/log" ;;
  *"chmod 600"*) echo chmod >> "$here/log" ;;
  *"systemctl --user enable"*) echo start >> "$here/log" ;;
  *) echo unknown >> "$here/log" ;;
esac
"""
FAKE_SCP = """#!/bin/sh
for target; do :; done
echo "copy $target" >> "$(dirname "$0")/log"
"""


def _program(folder: pathlib.Path, name: str, text: str) -> None:
    """Write one stand-in program that can be run."""
    path = folder / name
    path.write_text(text, encoding="utf-8")
    path.chmod(0o755)


def test_the_command_sets_up_then_upgrades_a_hub_through_the_door(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """AC3: a first run installs, a second one upgrades, each with the same steps as before."""
    _program(tmp_path, "ssh", FAKE_SSH)
    _program(tmp_path, "scp", FAKE_SCP)
    monkeypatch.setenv("PATH", f"{tmp_path}{os.pathsep}{os.environ['PATH']}")
    key = tmp_path / "app.pem"
    key.write_text("not a real key\n", encoding="utf-8")
    line = ["deploy", "hub-box", "--repo", "acme/widgets", "--key", str(key), "--app-id", "12345"]
    args = cli.build_parser().parse_args(line)
    log = tmp_path / "log"

    assert deploy.deploy(args) == 0
    copied = "copy hub-box:dev-org-hub/widgets/config/dev-org-app.pem"
    assert log.read_text(encoding="utf-8").splitlines() == ["probe", "install", copied, "chmod", "start"]
    assert "the hub for acme/widgets runs on hub-box" in capsys.readouterr().out

    log.unlink()
    assert deploy.deploy(args) == 0
    assert log.read_text(encoding="utf-8").splitlines() == ["probe", "upgrade", "start"]
    assert "upgraded the hub for acme/widgets on hub-box" in capsys.readouterr().out
