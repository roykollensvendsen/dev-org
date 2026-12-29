"""The voice tests run as the operator, as the tests in ``tests/`` do (issue #5784).

An engine's run carries an attempt mark, and with it every command that signs
in or decides for the operator is refused (DEL-R23). The suite's own guide in
``tests/conftest.py`` lifts the mark only below ``tests/``, so this folder lifts
it for its own tests.
"""

from __future__ import annotations

import pytest

from dev_org.core.adapter_contracts.engine import ATTEMPT_ENV


@pytest.fixture(autouse=True)
def the_test_runs_as_the_operator(monkeypatch: pytest.MonkeyPatch) -> None:
    """Lift the attempt mark; a test of the refusal sets the mark itself."""
    monkeypatch.delenv(ATTEMPT_ENV, raising=False)
