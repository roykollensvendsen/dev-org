"""Write one voice record file whole, so a reader never sees half of it.

Step two of a steer tool polls the log for its yes while the yes is
being written (issue #6704). Writing in place empties the file first,
and a poll in that moment read an empty file. Writing a file beside it
and renaming it over the old one swaps the whole file at once.
"""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any


def write_json(path: Path, data: dict[str, Any]) -> None:
    """Write ``data`` as indented JSON to ``path`` in one swap."""
    handle, temporary = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as stream:
            stream.write(json.dumps(data, indent=2) + "\n")
        Path(temporary).replace(path)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise


__all__ = ["write_json"]
