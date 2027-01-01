#!/usr/bin/env python3
"""Warn a pull request about the layer rule breaks and clear stability breaks it adds (issue #3326).

Measures the base and the head checkout with the repository's own quality
profile, prints one plain sentence about what it found, and writes the
comment to post to ``--out``: empty when the change adds no break or the
profile names no allowed paths. It always exits 0; the warning never fails
the checks.

    python scripts/layer_warning.py --base BASE_DIR --head HEAD_DIR --out comment.md
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any

from dev_org.adapters.agents.quality_python import PythonAdapter
from dev_org.adapters.agents.quality_rust import RustAdapter, source_dir
from dev_org.core.observe.quality.quality import measure, paths
from dev_org.core.observe.quality.quality import profile as quality_profile


def measured(checkout: Path) -> dict[str, Any]:
    """The quality document of ``checkout``: Rust when it holds a crate, else its Python package."""
    profile = quality_profile.load(checkout)
    if (checkout / "Cargo.toml").is_file():
        return measure.measure(source_dir(checkout), adapter=RustAdapter(), profile=profile)
    python = checkout / "src" / "dev_org"
    root = python if python.is_dir() else checkout
    return measure.measure(root, adapter=PythonAdapter(), profile=profile)


def warning(base: Path, head: Path) -> tuple[str, str]:
    """The sentence for the check's output and the comment text, empty when there is none."""
    old, new = measured(base), measured(head)
    return paths.status(old, new), paths.comment(old, new) or ""


def main(argv: list[str] | None = None) -> int:
    """Print the sentence, write the comment to ``--out``, and always return 0."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--base", type=Path, required=True)
    parser.add_argument("--head", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        status, text = warning(args.base, args.head)
    except (OSError, ValueError, KeyError) as error:
        status, text = f"The layer rules could not be checked: {error}", ""
    sys.stdout.write(status + "\n")
    args.out.write_text(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
