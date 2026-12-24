"""The README shows the core-in-the-middle drawing, with one sentence per arrow (issue #3802).

Epic #3322 draws the target architecture: interfaces call the core, adapters
fit its contracts, and everyone may use the foundation. This test pins that
the drawing is in the repository, that the README shows it under its own
architecture heading, and that each of the three arrows has its sentence.
"""

import pathlib
import re

ROOT = pathlib.Path(__file__).parent.parent
DRAWING = "docs/design/core-in-the-middle.svg"
HEADING = "## Architecture: core in the middle"
ARROWS = ("Calls", "Fits", "Foundation")


def _architecture_section() -> str:
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    match = re.search(rf"^{HEADING}\n(.*?)(?=^## )", readme, re.DOTALL | re.MULTILINE)
    assert match, f"the README has no section '{HEADING}'"
    return match.group(1)


def test_the_readme_shows_the_core_in_the_middle_drawing_with_a_sentence_per_arrow() -> None:
    drawing = (ROOT / DRAWING).read_text(encoding="utf-8")
    assert drawing.startswith('<svg xmlns="http://www.w3.org/2000/svg"')
    assert drawing.rstrip().endswith("</svg>")
    labels = set(re.findall(r">([^<>]+)</text>", drawing))
    assert {"Core", "Interfaces", "Adapters", "Foundation", "calls", "fits"} <= labels

    section = _architecture_section()
    assert f"]({DRAWING})" in section, "the section must show the drawing"
    for arrow in ARROWS:
        sentences = re.findall(rf"^- \*\*{arrow}:\*\* ", section, re.MULTILINE)
        assert len(sentences) == 1, f"the section needs one sentence for the arrow '{arrow}'"
