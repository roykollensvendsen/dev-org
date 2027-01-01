"""The follow tests run under the same guards as the tests in ``tests/`` (issue #5984).

Pytest gives a fixture of ``tests/conftest.py`` only to the tests below that
folder. This folder takes the same per-test guards from that file, so a moved
test writes nothing into the operator's folders. It takes the throwaway test
database too, which the durable log's tests need.
"""

from __future__ import annotations

import importlib
import sys
from pathlib import Path

#: The shared test folder, put on the path as pytest does when it loads its guide.
SHARED_TESTS = Path(__file__).resolve().parents[6] / "tests"
if str(SHARED_TESTS) not in sys.path:
    sys.path.insert(0, str(SHARED_TESTS))
# The module pytest already loaded for ``tests/``, so its guards keep one record.
shared = importlib.import_module("conftest")

the_machine_is_left_alone = shared.the_machine_is_left_alone
the_operators_views_are_left_alone = shared.the_operators_views_are_left_alone
the_machine_looks_roomy = shared.the_machine_looks_roomy
the_owner_set_every_ready = shared.the_owner_set_every_ready
the_hub_looks_whole = shared.the_hub_looks_whole
no_real_diagnosis_session = shared.no_real_diagnosis_session
the_test_runs_as_the_operator = shared.the_test_runs_as_the_operator
python_children_leave_the_operators_folders_alone = shared.python_children_leave_the_operators_folders_alone
the_operators_github_is_left_alone = shared.the_operators_github_is_left_alone
other_processes_are_not_signalled = shared.other_processes_are_not_signalled
the_operators_loop_is_left_alone = shared.the_operators_loop_is_left_alone
no_test_writes_the_operators_log = shared.no_test_writes_the_operators_log
pg_test_dsn = shared.pg_test_dsn
