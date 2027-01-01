"""How a delivery runner is set up: its arguments and the values it starts with (issue #2710)."""

from __future__ import annotations

import inspect
import re
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from dev_org.core.delivery.steps.delivery import DeliveryRunner, model_price, run_check
from dev_org.foundation.state import forms

if TYPE_CHECKING:
    import pathlib

#: The arguments a caller must name, and the ones it may leave out.
REQUIRED = ["workspace", "gateway", "engine"]
OPTIONAL = [
    "engine_budget_s",
    "verify_commands",
    "verify_budget_s",
    "last_check_time_s",
    "worktrees_root",
    "event_sink",
    "engine_name",
    "model",
    "phase",
    "price",
    "now",
    "operator_login",
    "scratch_root",
]
#: The longest the constructor may be, its signature and comments included.
CONSTRUCTOR_LINE_CAP = 80
#: A model the built-in catalogue has a price for.
PRICED_MODEL = "engy/deepseek-v4.1-flash"


def test_a_new_runner_starts_with_todays_values(tmp_path: pathlib.Path) -> None:
    """A runner built with only its required arguments has exactly these attributes and values."""
    gateway, engine = object(), object()
    runner = DeliveryRunner(workspace=tmp_path, gateway=gateway, engine=engine)  # type: ignore[arg-type]
    values = dict(vars(runner))
    session_id, clock = values.pop("session_id"), values.pop("_now")

    assert values == {
        "workspace": tmp_path,
        "gateway": gateway,
        "engine": engine,
        "engine_budget_s": 1800,
        "verify_commands": (),
        "verify_budget_s": 1800,
        "last_check_time_s": None,
        "worktrees_root": None,
        "event_sink": None,
        "engine_name": "unknown",
        "model": "unknown",
        "phase": "work",
        "price": None,
        "operator_login": None,
        "scratch_root": forms.scratch_dir(),
        "_active_worktree": None,
        "_started_fresh_after_conflict": False,
        "_step": "started",
        "_attempt_number": 1,
        "_draft_released": False,
        "_draft_kept": False,
        "_ended_facts": {},
        "_delivery_branch": "",
        "_continued_pr": None,
        "ready_author_of": None,
    }
    assert re.fullmatch(r"ses-[0-9a-f]{12}", session_id)
    before = datetime.now(UTC)
    assert before <= clock() <= datetime.now(UTC)
    assert runner.check_runner is run_check

    priced = DeliveryRunner(workspace=tmp_path, gateway=gateway, engine=engine, model=PRICED_MODEL)  # type: ignore[arg-type]
    assert priced.price is not None
    assert priced.price == model_price(PRICED_MODEL)


def test_the_runner_constructor_stays_short() -> None:
    """The constructor fits in 80 lines, and the attempt's state is set in a function of its own."""
    lines, _ = inspect.getsourcelines(DeliveryRunner.__init__)

    assert len(lines) <= CONSTRUCTOR_LINE_CAP
    assert "_set_starting_state" in DeliveryRunner.__init__.__code__.co_names
    # Only the caller's settings are set in the constructor itself, never the running state.
    assert not re.search(r"self\.(_step|_attempt_number|_draft_\w+|_active_worktree)\b", "".join(lines))


def test_the_runner_takes_the_same_arguments() -> None:
    """Callers name the same arguments as before, and only the first three are required."""
    parameters = inspect.signature(DeliveryRunner).parameters.values()

    assert [each.name for each in parameters] == REQUIRED + OPTIONAL
    assert [each.name for each in parameters if each.default is each.empty] == REQUIRED
    assert {each.kind for each in parameters} == {inspect.Parameter.KEYWORD_ONLY}
