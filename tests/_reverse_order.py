"""Run the collected tests in reverse order, when asked with ``--reverse``.

DEL-R66 says the tests are independent of their order. CI shuffles the order
with one seed per run, so a test that leans on another's leftover state is
found only by chance. Reverse order is one order no normal run uses, so one
reverse run always tries it (issue #5279). Run it with ``-p no:randomly``,
or the shuffle that follows decides the order instead.
"""

from __future__ import annotations

import pytest

#: The flag that turns the collection order around.
REVERSE_FLAG = "--reverse"


def pytest_addoption(parser: pytest.Parser) -> None:
    """Add the flag that runs the suite in reverse collection order."""
    parser.addoption(
        REVERSE_FLAG,
        action="store_true",
        default=False,
        help="run the tests in reverse collection order (use with -p no:randomly)",
    )


@pytest.hookimpl(trylast=True)
def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    """Turn the collected list around after every other plugin has ordered it."""
    if config.getoption("reverse"):
        items.reverse()
