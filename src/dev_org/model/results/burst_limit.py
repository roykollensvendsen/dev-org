"""Tell GitHub's short burst limit apart from a real loss of access (issue #1715).

On 18 December the loop put issue #1668 in Needs you after three reads of its
open pull request failed with "HTTP Error 403: Forbidden", while both rate
limits had thousands of calls left. GitHub answers a burst of calls with a
403 or 429 that carries a ``retry-after`` header or a body naming a secondary
rate limit. That is a wait, not something a person can fix.

The check reads only what any error offers: a status ``code``, ``headers``,
and its text, along the chain of causes. It knows no HTTP library.
"""

from __future__ import annotations

import re

#: The shortest wait after a burst refusal, in seconds, whatever GitHub says.
MIN_WAIT = 60.0
_LIMITED = frozenset({403, 429})
_STATUS_IN_TEXT = re.compile(r"(?:->|HTTP Error)\s*(403|429)\b")
_SECONDARY = re.compile(r"secondary rate limit", re.IGNORECASE)


def burst_wait(error: BaseException) -> float | None:
    """Seconds to wait before reading again, or None when this is not a burst refusal."""
    chain = _chain(error)
    if not any(_status(link) in _LIMITED for link in chain):
        return None
    asked = [seconds for link in chain if (seconds := _retry_after(link)) is not None]
    if not asked and not any(_SECONDARY.search(_text(link)) for link in chain):
        return None
    return max([MIN_WAIT, *asked])


def refused(error: BaseException) -> bool:
    """Whether GitHub answered 403 or 429 anywhere along the error's chain of causes.

    On 19 December five issues were put in Needs you after 403s that carried no
    ``retry-after`` and no secondary-limit text (issue #1822): any refusal is a wait.
    """
    return any(_status(link) in _LIMITED for link in _chain(error))


def refusal(error: BaseException) -> dict[str, object]:
    """The endpoint that refused, GitHub's message, and its ``retry-after`` header, when known."""
    chain = _chain(error)
    endpoint = next((url for link in chain if (url := _endpoint(link))), "")
    message = next((said.group(1) for link in chain if (said := _MESSAGE.search(str(link)))), "")
    retry_after = next((value for link in chain if (value := _header(link)) is not None), None)
    return {"endpoint": endpoint, "message": message or str(error), "retry_after": retry_after}


_ENDPOINT_IN_TEXT = re.compile(r"github api (\S+ \S+) ->")
_MESSAGE = re.compile(r'"message"\s*:\s*"([^"]*)"')


def _endpoint(error: BaseException) -> str:
    url = getattr(error, "url", None) or getattr(error, "filename", None)
    if isinstance(url, str) and url:
        return url
    found = _ENDPOINT_IN_TEXT.search(str(error))
    return found.group(1) if found else ""


def _header(error: BaseException) -> str | None:
    getter = getattr(getattr(error, "headers", None), "get", None)
    if getter is None:
        return None
    value = getter("retry-after") or getter("Retry-After")
    return None if value is None else str(value)


def _chain(error: BaseException) -> list[BaseException]:
    links: list[BaseException] = []
    current: BaseException | None = error
    while current is not None and current not in links:
        links.append(current)
        current = current.__cause__ or current.__context__
    return links


def _status(error: BaseException) -> int | None:
    code = getattr(error, "code", None)
    if isinstance(code, int):
        return code
    found = _STATUS_IN_TEXT.search(str(error))
    return int(found.group(1)) if found else None


def _retry_after(error: BaseException) -> float | None:
    headers = getattr(error, "headers", None)
    getter = getattr(headers, "get", None)
    if getter is None:
        return None
    value = getter("retry-after") or getter("Retry-After")
    try:
        return float(value) if value is not None else None
    except TypeError, ValueError:
        return MIN_WAIT  # a date or an odd value still asks for a wait


def _text(error: BaseException) -> str:
    return f"{error} {getattr(error, 'reason', '')}"
