"""A child pytest never takes CI's worker and coverage options from its parent.

CI sets ``PYTEST_ADDOPTS`` to ``-n auto --cov``. A child run that inherited it
measured coverage in the same folder as the parent's workers, and on 20
December main went red when the child read a half-written coverage file.
"""

from __future__ import annotations

import subprocess
from typing import TYPE_CHECKING, Any

import _nested_run

if TYPE_CHECKING:
    import pathlib

    import pytest


def test_the_child_run_drops_ci_pytest_options(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: dict[str, Any] = {}

    def run(*_args: object, **kwargs: Any) -> subprocess.CompletedProcess[str]:
        seen.update(kwargs["env"])
        return subprocess.CompletedProcess([], 0, "", "")

    monkeypatch.setattr(_nested_run.subprocess, "run", run)
    parent = {
        "PATH": "/bin",
        "PYTEST_ADDOPTS": "-n auto --cov",
        "PYTEST_XDIST_WORKER": "gw1",
        "COV_CORE_SOURCE": "x",
    }
    _nested_run.child_pytest(parent, tmp_path, "tests/test_x.py")
    assert seen == {"PATH": "/bin"}
