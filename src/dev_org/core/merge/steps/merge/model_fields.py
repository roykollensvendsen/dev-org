"""Small readers for the parts of GitHub's pull request data (issue #2537).

GitHub, the adapters and the tests name the same fact in more than one way
(``draft``, ``isDraft``, ``is_draft``). Each reader here takes the first name
that holds a value, exactly as a chain of ``or`` would, so the function that
builds the pull request record stays one flat list of fields.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Mapping


def first(data: Mapping[str, object], *keys: str) -> object:
    """The first key's value that is truthy, else the last key's value (``a or b`` read from ``data``)."""
    for key in keys[:-1]:
        value = data.get(key)
        if value:
            return value
    return data.get(keys[-1])


def text(data: Mapping[str, object], *keys: str, default: str = "") -> str:
    """The first truthy value under ``keys`` as text, or ``default``."""
    value = first(data, *keys)
    return str(value) if value else default


def flag(data: Mapping[str, object], *keys: str) -> bool:
    """Whether any of ``keys`` holds a truthy value."""
    return bool(first(data, *keys))
