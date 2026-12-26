"""Epic drafts: the first look over a file of draft epics, in waiting order (issue #4310, step 4).

Epic #4310 is done only when the epics a project start writes are filed by
command rather than copied by hand. Before anything is filed the command shows
a first look: what would be filed and in what order. This module is that pure
look. It reads the drafts and computes an order where each draft comes after
the drafts it waits for, and refuses a draft that waits for a name no draft
has, or a circle of waits, naming the drafts involved. It holds no board or
engine call, so the command that files in a later slice can call it the same
way (ADR-DEV-011, ADR-DEV-012).
"""

from __future__ import annotations

import re
from dataclasses import dataclass

#: A numbered requirement id an epic names, such as ``R1`` or ``DEL-R1``.
#: ``\b`` keeps ``R7`` from matching inside ``R75``.
_REQUIREMENT = re.compile(r"\b(?:[A-Z]+-)?R\d+\b")


@dataclass(frozen=True)
class EpicDraft:
    """One draft epic read from the file: its name, its requirements, its waits.

    ``title`` is the draft's name, what other drafts wait for by name until
    both have numbers. ``requirements`` holds the requirement ids its
    ``Done when`` bullets name, in first-appearance order. ``waits_for`` holds
    the titles of the drafts that must be filed before it, or is empty when it
    waits for nothing.
    """

    title: str
    requirements: tuple[str, ...]
    waits_for: tuple[str, ...]


class EpicDraftsError(ValueError):
    """The drafts cannot be ordered: an unknown wait or a circle of waits.

    The message names every draft involved, so the first look can refuse by
    name without guessing which wait went wrong.
    """


def read_drafts(text: str) -> list[EpicDraft]:
    """The epic drafts one file holds, in the order they appear.

    Each draft is a level-one heading (``# <title>``) followed by its body.
    The ``## Done when`` section names the requirement ids it covers, and the
    ``## Waits for`` section names the other drafts it waits for by name, one
    per bullet, or the word ``nothing``.
    """
    return [_draft(title, body) for title, body in _blocks(text)]


def waiting_order(drafts: list[EpicDraft]) -> tuple[EpicDraft, ...]:
    """The drafts in an order where each comes after the drafts it waits for.

    Refuses a draft that waits for a name no draft has, or a circle of waits,
    with the names involved, so nothing would be filed from a file that cannot
    be ordered. Drafts that wait for nothing come first, and ties are broken
    by title so the printed order is stable.
    """
    _refuse_unknown_waits(drafts)
    return _ordered(drafts)


def _refuse_unknown_waits(drafts: list[EpicDraft]) -> None:
    """Refuse the drafts when one waits for a name no draft has, naming each."""
    names = {draft.title for draft in drafts}
    missing: dict[str, tuple[str, ...]] = {}
    for draft in drafts:
        unknown = tuple(name for name in draft.waits_for if name not in names)
        if unknown:
            missing[draft.title] = unknown
    if not missing:
        return
    lines = [
        f'"{title}" waits for {", ".join(unknown)}, which no draft has'
        for title, unknown in sorted(missing.items())
    ]
    raise EpicDraftsError("the drafts cannot be ordered: " + "; ".join(lines))


def _ordered(drafts: list[EpicDraft]) -> tuple[EpicDraft, ...]:
    """The drafts placed in rounds of those whose waits are met; a circle is refused."""
    by_name = {draft.title: draft for draft in drafts}
    ordered: list[EpicDraft] = []
    placed: set[str] = set()
    remaining = {draft.title: set(draft.waits_for) for draft in drafts}
    while remaining:
        ready = sorted(title for title, waits in remaining.items() if waits <= placed)
        if not ready:
            raise EpicDraftsError(
                "the drafts cannot be ordered: the waits circle among " + ", ".join(sorted(remaining))
            )
        for title in ready:
            ordered.append(by_name[title])
            placed.add(title)
            del remaining[title]
    return tuple(ordered)


def _blocks(text: str) -> list[tuple[str, str]]:
    """Each draft as ``(title, body)``, split at every level-one heading."""
    blocks: list[tuple[str, str]] = []
    title: str | None = None
    body: list[str] = []
    for line in text.splitlines():
        if line.startswith("# "):
            if title is not None:
                blocks.append((title, "\n".join(body)))
            title = line[2:].strip()
            body = []
        elif title is not None:
            body.append(line)
    if title is not None:
        blocks.append((title, "\n".join(body)))
    return blocks


def _draft(title: str, body: str) -> EpicDraft:
    """One draft read from its title and body."""
    done_when = _section(body, "done when")
    requirements = tuple(dict.fromkeys(_REQUIREMENT.findall(done_when)))
    waits = tuple(name for name in _bullet_names(_section(body, "waits for")) if name.casefold() != "nothing")
    return EpicDraft(title=title, requirements=requirements, waits_for=waits)


def _section(body: str, heading: str) -> str:
    """The text of one ``## heading`` section of a draft body, or empty.

    The section runs from its ``## <heading>`` line to the next ``##`` line.
    The title heading (``# ``) is not a section, so it never closes one.
    """
    inside = False
    lines: list[str] = []
    for line in body.splitlines():
        stripped = line.strip()
        if stripped.startswith("## "):
            if inside:
                break
            inside = stripped[3:].strip().casefold() == heading
            continue
        if inside:
            lines.append(line)
    return "\n".join(lines)


def _bullet_names(section: str) -> tuple[str, ...]:
    """The bulleted names of one section, in order, without the bullet marks."""
    names: list[str] = []
    for line in section.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        if stripped[:1] in "-*":
            names.append(stripped[1:].strip())
    return tuple(names)


__all__ = ["EpicDraft", "EpicDraftsError", "read_drafts", "waiting_order"]
