"""A test that appends to the operator's live log is failed by name (issue #617).

LOG-R9 and DEL-R38 fix that tests never write to the operator's live log. The
audit hook refuses a write a test makes in-process, but a subprocess inherits
no audit hook, so a record a test appends through one can land in the live
store and nothing named the test. The per-test guard in ``conftest.py``
compares the store and kept file at the operator's live place before and after
each test, so even that write fails the test on its own name with the path it
wrote. These tests prove the guard in a child pytest whose
``dev_org.foundation.state.forms`` resolves to a stand-in, so the proof never touches the
real operator's log.
"""

from __future__ import annotations

import os
import pathlib
import subprocess
import sys
import uuid
from pathlib import Path

import conftest
from _nested_run import plain_env

from dev_org.core.observe.log.log import KEPT_FILENAME, STORE_FILENAME


def _run_child(
    suite: pathlib.Path, child: pathlib.Path, env: dict[str, str]
) -> subprocess.CompletedProcess[str]:
    """Run one child test file through the project's ``conftest.py`` guard."""
    root = Path(__file__).resolve().parents[7]
    path = os.pathsep.join(p for p in (str(root), str(root / "tests"), os.environ.get("PYTHONPATH", "")) if p)
    return subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "-q",
            *("-p", "no:cacheprovider", "-p", "no:randomly", "-p", "conftest"),
            *("--rootdir", str(suite), str(child)),
        ],
        cwd=suite,
        env={**plain_env(env), "PYTHONPATH": path},
        capture_output=True,
        text=True,
        check=False,
    )


#: A child test that appends one record to the live store through a subprocess,
#: the way a backlog regression writes made-up events into the live trace (#617).
_APPENDS_TO_THE_LIVE_LOG = [
    "from __future__ import annotations",
    "import os, pathlib, subprocess, sys",
    "def test_appends_to_the_live_log():",
    "    store = os.environ['LIVE_STORE']",
    '    code = \'import pathlib, sys; pathlib.Path(sys.argv[1]).open("a").write("{\\"seq\\": 1}\\n")\'',
    "    subprocess.run([sys.executable, '-c', code, store], check=True)",
]

#: A child test that writes to a temporary log of its own through forms.
_WRITES_A_TEMPORARY_LOG = [
    "def test_writes_to_a_temporary_log(tmp_path):",
    "    from dev_org.foundation.state import forms",
    "    store = forms.log_dir(tmp_path) / 'events.jsonl'",
    "    store.parent.mkdir(parents=True, exist_ok=True)",
    "    store.write_text('{\"seq\": 1}\\n', encoding='utf-8')",
]


def test_a_test_that_appends_to_the_live_log_is_failed_by_name(tmp_path: pathlib.Path) -> None:
    """A record appended to the live store fails that test, and a temp log passes.

    The child's ``dev_org.state.forms`` points at a stand-in, so its guard
    watches the stand-in's store; a child test that writes there through a
    subprocess is reported failed with the test's and the store's names, while
    a sibling that writes to a temporary log through forms passes (LOG-R9).
    """
    stand_in = tmp_path / "operator-state"
    live_store = stand_in / "log" / STORE_FILENAME
    live_store.parent.mkdir(parents=True, exist_ok=True)
    suite = tmp_path / "child-suite"
    suite.mkdir()
    child = suite / f"_live_log_proof_{uuid.uuid4().hex}_tmp.py"
    child.write_text("\n".join([*_APPENDS_TO_THE_LIVE_LOG, "", *_WRITES_A_TEMPORARY_LOG]), encoding="utf-8")
    env = {**plain_env(), "DEVORG_STATE_DIR": str(stand_in), "LIVE_STORE": str(live_store)}
    done = _run_child(suite, child, env)
    report = done.stdout + done.stderr
    assert done.returncode != 0, report
    failed = [line for line in report.splitlines() if line.startswith("FAILED ")]
    assert any(f"{child.name}::test_appends_to_the_live_log" in line for line in failed), report
    assert str(live_store) in report, report
    assert not any("test_writes_to_a_temporary_log" in line for line in failed), report


def test_the_live_place_comes_from_forms_not_the_home_folder() -> None:
    """The guard watches the state folder's ``log`` form, never a hand-built path (LOG-R9).

    The per-test fixture moves ``XDG_STATE_HOME`` while a test runs, so the
    guarded place is fixed at import from ``dev_org.foundation.state.forms``. It is the
    ``log`` form of the operator state folder the write-audit guard protects,
    and its store and kept files are the schema's own names — the guard reads
    the live paths from forms and builds none from the home folder or an
    ``XDG_*`` folder itself.
    """
    guarded = conftest._OPERATOR_LOG_PLACE  # noqa: SLF001 - the guard's place, asserted here
    state_forms = [
        folder
        for folder in conftest.OPERATOR_FOLDERS
        if os.path.realpath(guarded) == os.path.realpath(Path(folder) / "log")
    ]
    assert state_forms, f"{guarded} is not the operator state folder's log form"
    assert guarded.name == "log"
    assert (guarded / STORE_FILENAME).name == STORE_FILENAME
    assert (guarded / KEPT_FILENAME).name == KEPT_FILENAME
