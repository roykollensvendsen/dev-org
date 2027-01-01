#!/usr/bin/env python3
"""List the open issues a change to the issue grammar would break (BOARD-R8).

A change to the issue grammar is a change to a contract: every open issue
must still be read the same way, or be rewritten in the same pull request.
This script reads a folder of issue bodies, one ``<number>.md`` file each,
and judges every body twice: with the parser as it stands at the merge-base
with main, and with the branch's own parser. An issue that has a fault under
the branch's parser but had none under the merge-base's is printed with the
new fault codes, and the script exits 1. A note alone is no fault (BOARD-R45).

The branch's parser must also read its own template and worked example as
they are meant: the slice template with its blanks filled, and the body of
BOARD-E2, each with no fault. A fault there is printed and exits 1 as well.

Usage: ``python scripts/grammar_change_check.py BODIES_DIR [--base REF]``.
The bodies can be written with ``gh issue list --state open --json
number,body``; the script itself never calls GitHub.
"""

from __future__ import annotations

import argparse
import importlib.util
import pathlib
import sys
import tempfile
from typing import TYPE_CHECKING, Protocol

from dev_org.foundation.support.git_run import run_git

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping
    from types import ModuleType

ROOT = pathlib.Path(__file__).resolve().parent.parent
PARSER_PATH = "src/dev_org/model/slices/slice_parser.py"
TEMPLATE_PATH = ".github/ISSUE_TEMPLATE/slice.md"
EXAMPLES_PATH = "spec/surfaces/board-and-issues.md"
EXAMPLE_START = "**Example BOARD-E2.**"

#: What the template's blanks are filled with before it is judged.
_FILLED = {
    "## Why": "## Why\n\nA stranger can follow why this is wanted.",
    "- [ ]": "- [ ] One outcome somebody can check.",
    "-": "- src/example.py",
}


class Judged(Protocol):
    """What a parser's ``parse_body`` returns: its faults, each with a code."""

    @property
    def faults(self) -> Iterable[object]:
        """The faults found, each with a ``code``; notes are kept apart."""
        ...


def load_parser(source: str, name: str) -> ModuleType:
    """A parser module made from ``source``, which must offer ``parse_body``."""
    with tempfile.TemporaryDirectory() as folder:
        path = pathlib.Path(folder) / f"{name}.py"
        path.write_text(source, encoding="utf-8")
        spec = importlib.util.spec_from_file_location(name, path)
        if spec is None or spec.loader is None:
            raise ImportError(name)
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        try:
            spec.loader.exec_module(module)
        finally:
            del sys.modules[name]
    return module


def fault_codes(parser: ModuleType, body: str) -> tuple[str, ...]:
    """The codes of the faults ``parser`` finds in ``body``; notes are not faults."""
    judged: Judged = parser.parse_body(body)
    return tuple(str(getattr(fault, "code", fault)) for fault in judged.faults)


def new_faults(bodies: Mapping[str, str], base: ModuleType, branch: ModuleType) -> dict[str, tuple[str, ...]]:
    """Each body with a fault under ``branch`` but none under ``base``, with its codes."""
    broken: dict[str, tuple[str, ...]] = {}
    for name, body in bodies.items():
        codes = fault_codes(branch, body)
        if codes and not fault_codes(base, body):
            broken[name] = codes
    return broken


def read_bodies(folder: pathlib.Path) -> dict[str, str]:
    """Every ``<number>.md`` body in ``folder``, by its number, in number order."""
    files = sorted(folder.glob("*.md"), key=lambda path: (len(path.stem), path.stem))
    return {path.stem: path.read_text(encoding="utf-8") for path in files}


def filled_template(text: str) -> str:
    """The slice template with its blanks filled, as a writer would fill them."""
    lines = text.split("\n")
    if lines and lines[0] == "---":
        end = lines.index("---", 1)
        lines = lines[end + 1 :]
    return "\n".join(_FILLED.get(line.rstrip(), line) for line in lines)


def board_e2(page: str) -> str:
    """The body of the worked example BOARD-E2, taken from its page."""
    lines = page.splitlines()
    start = next(i for i, line in enumerate(lines) if line.startswith(EXAMPLE_START))
    fence = next(i for i in range(start + 1, len(lines)) if lines[i].startswith("```"))
    end = next(i for i in range(fence + 1, len(lines)) if lines[i] == "```")
    return "\n".join(lines[fence + 1 : end]) + "\n"


def own_bodies(root: pathlib.Path) -> dict[str, str]:
    """The template and the example the branch's parser must read with no fault."""
    template = (root / TEMPLATE_PATH).read_text(encoding="utf-8")
    page = (root / EXAMPLES_PATH).read_text(encoding="utf-8")
    return {"the slice template": filled_template(template), "BOARD-E2": board_e2(page)}


def own_faults(root: pathlib.Path, branch: ModuleType) -> dict[str, tuple[str, ...]]:
    """The template or example that has a fault under the branch's parser, with its codes."""
    found = {name: fault_codes(branch, body) for name, body in own_bodies(root).items()}
    return {name: codes for name, codes in found.items() if codes}


def _git(*args: str) -> str:
    """The output of one git command in the repository; a failed command stops the check."""
    code, out = run_git(ROOT, args)
    if code != 0:
        msg = f"git {' '.join(args)} failed with exit code {code}"
        raise RuntimeError(msg)
    return out


def base_source(ref: str) -> str:
    """The parser's source at the merge-base of ``ref`` and the branch."""
    base = _git("merge-base", ref, "HEAD").strip()
    return _git("show", f"{base}:{PARSER_PATH}")


def report(broken: Mapping[str, tuple[str, ...]], own: Mapping[str, tuple[str, ...]]) -> list[str]:
    """The lines printed for the issues and the own bodies the change breaks."""
    lines = [f"#{name}: {', '.join(codes)}" for name, codes in broken.items()]
    lines += [f"{name}: {', '.join(codes)}" for name, codes in own.items()]
    return lines


def main(argv: list[str] | None = None) -> int:
    """Judge the bodies with both parsers; exit 1 when the branch breaks one."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("bodies", type=pathlib.Path, help="folder of <number>.md issue bodies")
    parser.add_argument("--base", default="origin/main", help="the ref whose merge-base is the old parser")
    args = parser.parse_args(argv)
    base = load_parser(base_source(args.base), "_base_slice_parser")
    branch = load_parser((ROOT / PARSER_PATH).read_text(encoding="utf-8"), "_branch_slice_parser")
    lines = report(new_faults(read_bodies(args.bodies), base, branch), own_faults(ROOT, branch))
    sys.stdout.writelines(f"{line}\n" for line in lines)
    return 1 if lines else 0


if __name__ == "__main__":
    sys.exit(main())
