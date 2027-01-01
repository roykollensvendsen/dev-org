"""Find report prose that would turn a delivery's pull request into a draft (issue #4117).

The pull request body quotes ``intent``, ``changed`` and ``weak_points``
from ``.devorg/report.json``. An issue #3784 attempt proved both criteria
and stopped at 517 of 1320 seconds, but its prose held line breaks inside
sentences and a 32-word sentence, so the body check refused it and the
pull request opened as a draft. The stop guard asks here while time is left.
"""

from __future__ import annotations

import json
import pathlib
import re
from typing import Final

#: The prose lists of the report that the pull request body quotes.
PROSE_KEYS: Final = ("intent", "changed", "weak_points")

#: The longest sentence the body check accepts without a warning.
MAX_SENTENCE_WORDS: Final = 30

#: Where one sentence ends and the next begins.
_SENTENCE_SPLIT = re.compile(r"(?<=[.!?])\s+")

#: How much of a faulty sentence the message quotes.
_QUOTED: Final = 60


def _strings(report: object) -> list[str]:
    """The prose strings of a report, in order; none when it is not an object."""
    if not isinstance(report, dict):
        return []
    found: list[str] = []
    for key in PROSE_KEYS:
        value = report.get(key)
        if isinstance(value, list):
            found.extend(item for item in value if isinstance(item, str))
    return found


def string_faults(text: str) -> list[str]:
    """What in one prose string the body check would refuse or warn on."""
    faults: list[str] = []
    if "\n" in text.strip():
        faults.append(f'a line break inside "{text.strip()[:_QUOTED]}"; keep each sentence on one line')
    for sentence in _SENTENCE_SPLIT.split(" ".join(text.split())):
        words = len(sentence.split())
        if words > MAX_SENTENCE_WORDS:
            faults.append(f'a sentence of {words} words: "{sentence[:_QUOTED]}"; split it')
    return faults


def prose_faults(workspace: str) -> list[str]:
    """The faults in the workspace report's prose (none without a readable report)."""
    try:
        report = json.loads((pathlib.Path(workspace) / ".devorg" / "report.json").read_text(encoding="utf-8"))
    except OSError, ValueError:
        return []
    return [fault for text in _strings(report) for fault in string_faults(text)]
