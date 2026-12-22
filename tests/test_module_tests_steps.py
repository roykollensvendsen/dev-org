"""The tests chosen for a change, held while the choice is split into steps (issue #3057)."""

from __future__ import annotations

import pytest

from dev_org.core.module_tests import Module, classify

_STATE = Module("dev_org.state", "src/dev_org/state", (), ("tests/test_state.py", "tests/test_forms.py"))
_LOG = Module("dev_org.log", "src/dev_org/log", ("dev_org.state",), ("tests/test_log.py",))
_VIEW = Module("dev_org.tui", "src/dev_org/tui", (), ("src/dev_org/tui/tests",))
_MODULES = (_VIEW, _STATE, _LOG)

_WHOLE_SUITE = {"code": "true", "docs": "false", "folders": "", "tests": ""}
_NOTHING = {"code": "false", "docs": "false", "folders": "", "tests": ""}

#: What changed, on which event, and the four outputs it gives.
_CASES: dict[str, tuple[tuple[str, ...], str, dict[str, str]]] = {
    "documents only": (("README.md", "docs/guide.md"), "pull_request", _NOTHING | {"docs": "true"}),
    "one declared module": (
        ("src/dev_org/tui/app.py",),
        "pull_request",
        _NOTHING | {"folders": "src/dev_org/tui", "tests": "src/dev_org/tui/tests"},
    ),
    "a module another one uses, and a document": (
        ("src/dev_org/state/store.py", "README.md"),
        "pull_request",
        {
            "code": "false",
            "docs": "true",
            "folders": "src/dev_org/log src/dev_org/state",
            "tests": "tests/test_forms.py tests/test_log.py tests/test_state.py",
        },
    ),
    "a file outside every module": (("src/dev_org/service.py",), "pull_request", _WHOLE_SUITE),
    "a module and a file outside every module": (
        ("src/dev_org/tui/app.py", "src/dev_org/service.py"),
        "pull_request",
        _WHOLE_SUITE,
    ),
    "a push to main": (("src/dev_org/tui/app.py",), "push", _WHOLE_SUITE),
    "a push of documents to main": (("README.md",), "push", _NOTHING | {"docs": "true"}),
    "blank lines alone": (("", ""), "pull_request", _NOTHING),
}


@pytest.mark.parametrize("name", _CASES)
def test_a_change_gives_the_same_four_outputs(name: str) -> None:
    paths, event, expected = _CASES[name]

    assert classify(paths, event, _MODULES) == expected
