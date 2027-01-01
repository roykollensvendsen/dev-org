"""A specification version: one number and one commit, in one text form.

A specification version is a number and a commit, written ``0.42 at 8c41e7a``
(GEN-R2). Every read and every write of a version passes through this module:
:func:`parse` reads the one text form and :meth:`SpecVersion.written` writes
it back, so the number and the commit can never stand on two texts that say
different things. The seven-character commit is the form a freeze uses, so a
full hash and a short one are the same version here.

The one place a freeze keeps the frozen number and commit is the version
file: a file that holds exactly one ``written()`` line. :func:`read_version`
and :func:`write_version` are the only ways in and out of it, so two readers
of the file cannot disagree.

The number changes when a rule or an example changes (GEN-R2). Turning an
example's status from ``target`` to ``built`` is not such a change, and a
``built`` example is never turned back to ``target`` (GEN-R43);
:func:`example_status_move` is the single check that decides a bare build.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import pathlib

#: The one text form of a version: `number at commit`. Read and written only
#: through this module so the number and commit stand on one text.
_WRITTEN = re.compile(r"^(?P<number>[A-Za-z0-9.]{1,40}) at (?P<commit>[0-9a-fA-F]{7,40})$")

#: How many characters of the commit a frozen version is written with.
_COMMIT_WIDTH = 7


@dataclass(frozen=True)
class SpecVersion:
    """A specification version: a number and a seven-character commit.

    The commit is kept in its seven-character short form, whatever was given,
    so :meth:`written` and :meth:`tag` always agree and always use the frozen
    width of GEN-R3.
    """

    number: str
    commit: str

    def __post_init__(self) -> None:
        """Normalize any full hash to the seven-character short form."""
        commit = self.commit
        if not re.fullmatch(r"[0-9a-fA-F]{7,40}", commit):
            msg = f"a version commit must be a hex hash, not {commit!r}"
            raise ValueError(msg)
        if len(commit) > _COMMIT_WIDTH:
            commit = commit[:_COMMIT_WIDTH]
        if commit != self.commit:
            object.__setattr__(self, "commit", commit)

    @classmethod
    def parse(cls, text: str) -> SpecVersion:
        """Read one ``written()`` line into a version, or raise ``ValueError``."""
        match = _WRITTEN.match(text.rstrip("\n"))
        if not match:
            msg = f"{text!r} is not a written specification version"
            raise ValueError(msg)
        return cls(number=match.group("number"), commit=match.group("commit"))

    def written(self) -> str:
        """The text form every freeze and every report prints: `0.42 at 8c41e7a`."""
        return f"{self.number} at {self.commit}"

    def tag(self) -> str:
        """The git tag of the frozen version: ``spec-<number>`` (GEN-R3)."""
        return f"spec-{self.number}"

    @property
    def short(self) -> str:
        """The commit, always written with seven characters."""
        return self.commit


def read_version(path: pathlib.Path) -> SpecVersion:
    """The frozen number and commit from the one version file.

    The file holds exactly one ``written()`` line; :func:`write_version`
    writes it that way, so a second read of the same file always agrees.
    """
    text = path.read_text(encoding="utf-8")
    return SpecVersion.parse(text)


def write_version(path: pathlib.Path, version: SpecVersion) -> None:
    """Write the frozen number and commit to the one version file.

    The file holds exactly the version's own ``written()`` line, nothing more,
    so ``read_version`` reads back the very same ``SpecVersion``.
    """
    path.write_text(f"{version.written()}\n", encoding="utf-8")


def example_status_move(current: str, requested: str, /) -> bool:
    """Whether turning one example's status to the other is a bare build.

    Only ``target`` to ``built`` is a build under GEN-R15 and GEN-R43, and it
    does not change the version number (GEN-R2). Anything that would turn a
    ``built`` example back to ``target`` is never handled as a bare build.
    """
    return current == "target" and requested == "built"


__all__ = [
    "SpecVersion",
    "example_status_move",
    "read_version",
    "write_version",
]
