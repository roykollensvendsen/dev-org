"""The quality count of whole-store holders sees the loop wiring (issue #5002)."""

from __future__ import annotations

from dev_org.core.observe.quality.quality.history import whole_store
from dev_org.model.contracts.adapter_contracts.language import FileFacts


def _wiring(imports: tuple[str, ...], type_imports: tuple[str, ...] = ()) -> FileFacts:
    return FileFacts(
        path="service/loop/loop_wiring/merge_pass.py",
        lines=10,
        functions=(),
        classes=(),
        imports=imports,
        type_imports=type_imports,
    )


def test_loop_wiring_taking_the_whole_store_raises_the_count() -> None:
    """A loop wiring file that takes ``Store``, even for type checks only, is counted."""
    assert whole_store([_wiring(("foundation.state.store.Store",))]) == [
        "service/loop/loop_wiring/merge_pass.py"
    ]
    assert whole_store([_wiring((), ("foundation.state.store.Store",))]) == [
        "service/loop/loop_wiring/merge_pass.py"
    ]


def test_loop_wiring_on_record_contracts_is_not_counted() -> None:
    """A loop wiring file naming only the small record contracts adds nothing."""
    assert (
        whole_store([_wiring(("foundation.state.store.TaskStore",), ("foundation.state.store.EventStore",))])
        == []
    )
