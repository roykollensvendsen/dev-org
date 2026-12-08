"""The pull-request half of ``dev-org show --json`` (GIT-R26).

``dev-org show <issue> --json`` carries, beside the issue's own fields, one
``pull_request`` object of schema ``dev-org.pull-request.v1`` that describes
the delivery pull request of that issue: its number, title, branch, author,
state, draft flag, head, and the merge's time and actor. This module owns
that object's shape and the contract its reader must satisfy; choosing the
concrete Git adapter is the caller's job (ADR-DEV-011, ADR-DEV-012).

A value that cannot be known is ``null``, never a guess; a state that cannot
be read is ``unknown``; and an issue with no delivery pull request still
yields a stable object of the schema whose fields are all null and whose
``exists`` is False, so a reader never has to guess whether a missing key
means "no PR", "no value", or a reader that failed.
"""

from __future__ import annotations

from typing import Protocol, runtime_checkable

#: The schema of the pull-request object this module builds (GIT-R26).
PULL_REQUEST_SCHEMA = "dev-org.pull-request.v1"

#: The fields the object always carries, in a stable order for readers.
PULL_REQUEST_FIELDS = (
    "number",
    "title",
    "branch",
    "author",
    "state",
    "draft",
    "head_sha",
    "merged_at",
    "merged_by",
)


@runtime_checkable
class PullRequestSource(Protocol):
    """What ``show`` needs to read one issue's pull request, and nothing more."""

    def pull_request_v1(self, external_id: str) -> dict[str, object] | None:
        """One issue's delivery pull request as a mapping, or None for none."""
        ...


def pull_request_object(source: PullRequestSource, external_id: str) -> dict[str, object]:
    """The show's ``pull_request`` for one issue, always of the schema.

    A pull request the adapter could read is carried as it answered; a
    missing one, or a read that failed, yields the schema with every field
    null and ``exists`` False (and a state that cannot be read is
    ``unknown``, which the adapter reports). The shape is stable either way,
    so the JSON never carries a guessed value.
    """
    try:
        raw = source.pull_request_v1(external_id)
    except Exception:  # noqa: BLE001 - an unreadable source is null, never an error
        raw = None
    if raw is None:
        return {
            "schema": PULL_REQUEST_SCHEMA,
            "exists": False,
            **dict.fromkeys(PULL_REQUEST_FIELDS),
        }
    return {
        "schema": PULL_REQUEST_SCHEMA,
        "exists": True,
        **{field: raw.get(field) for field in PULL_REQUEST_FIELDS},
    }


__all__ = [
    "PULL_REQUEST_FIELDS",
    "PULL_REQUEST_SCHEMA",
    "PullRequestSource",
    "pull_request_object",
]
