"""The needs view gathers its facts in small steps of their own (issue #2531)."""

from __future__ import annotations

from pathlib import Path

from dev_org.adapters.agents.quality_python import PythonAdapter
from dev_org.core.observe.views.views import needs, needs_facts

_VIEWS = Path(needs.__file__).parent
_LIMIT = 10

#: The names the views@1 contract offers from the needs module, before the move.
_PUBLIC = {
    "PAUSE_NEEDS_OPERATOR",
    "STALL_CLEARS",
    "STALL_OPENS",
    "needs_kind",
    "open_stall_rows",
    "open_stalls",
    "window_options",
}


def test_every_fact_gathering_function_stays_at_or_below_ten() -> None:
    root = _VIEWS.parent.parent
    facts = PythonAdapter().read(root, Path(needs_facts.__file__))
    over = {f.name: f.complexity for f in facts.functions or () if (f.complexity or 0) > _LIMIT}
    assert over == {}
    assert {"_facts", "_failures_of"} <= {f.name for f in facts.functions or ()}


def test_the_needs_module_keeps_the_names_it_offered() -> None:
    assert set(dir(needs)) >= _PUBLIC
    assert not hasattr(needs, "_failures_of")
