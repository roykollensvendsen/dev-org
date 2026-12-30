"""The shared suite's guards also hold for the follow module's own tests (issue #5984).

Pytest gives a fixture only to the tests below the folder of its
``conftest.py``. The guards that keep a test off the operator's machine, and
the disposable database, live in the shared ``tests/`` folder, so this file
takes them from there. The follow tests drive the command line, so they need
the same guards they had in that folder.
"""

from __future__ import annotations

import importlib
import sys
from pathlib import Path

SHARED_TESTS = Path(__file__).resolve().parents[4] / "tests"

#: The shared fixtures these tests use: every guard that runs on its own, and the database.
SHARED_FIXTURES = (
    "_the_operator_writes_report_is_placed",
    "no_real_diagnosis_session",
    "no_test_writes_the_operators_log",
    "other_processes_are_not_signalled",
    "pg_test_dsn",
    "python_children_leave_the_operators_folders_alone",
    "the_hub_looks_whole",
    "the_machine_is_left_alone",
    "the_machine_looks_roomy",
    "the_operators_github_is_left_alone",
    "the_operators_log_is_left_alone",
    "the_operators_loop_is_left_alone",
    "the_operators_views_are_left_alone",
    "the_owner_set_every_ready",
    "the_test_runs_as_the_operator",
)

if str(SHARED_TESTS) not in sys.path:
    sys.path.insert(0, str(SHARED_TESTS))
_shared = importlib.import_module("conftest")
globals().update({name: getattr(_shared, name) for name in SHARED_FIXTURES})
