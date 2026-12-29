"""The core-in-the-middle drawing names the layers the architecture tests check (issue #5596, epic #3322).

The drawing shows the import rule of MOD-R2: interfaces call the core, adapters
fit its contracts. Its interface and adapter boxes each hold one ``layer`` text
per package folder. This test compares those names with the lists the
interface rule itself keeps, so a layer renamed or added in one place and not
the other fails here and is named.
"""

from __future__ import annotations

import pathlib
from xml.etree.ElementTree import Element, XMLPullParser

from tests import test_interfaces_import_no_adapter as rule
from tests.test_interfaces_import_no_adapter import ADAPTER_PACKAGES, INTERFACE_PACKAGES

DRAWING = pathlib.Path(__file__).resolve().parents[1] / "docs" / "architecture" / "core-in-the-middle.svg"
SVG = "{http://www.w3.org/2000/svg}"
#: Each box of the drawing, by its group id, and the layers the architecture tests list for it.
LISTED: dict[str, tuple[str, ...]] = {"interfaces": INTERFACE_PACKAGES, "adapters": ADAPTER_PACKAGES}


def _layer_names(group: Element) -> list[str]:
    texts = group.iter(f"{SVG}text")
    return [(text.text or "").strip() for text in texts if "layer" in text.get("class", "").split()]


def _root(svg: str) -> Element:
    parser: XMLPullParser[Element] = XMLPullParser(events=("start",))
    parser.feed(svg)
    parser.close()
    return next(event[-1] for event in parser.read_events() if isinstance(event[-1], Element))


def drawn_layers(svg: str) -> dict[str, list[str]]:
    """The layer names in each box of the drawing ``svg``, keyed by the box's group id."""
    groups = {group.get("id"): group for group in _root(svg).iter(f"{SVG}g")}
    return {box: _layer_names(groups[box]) if box in groups else [] for box in LISTED}


def _left_out(shown: dict[str, list[str]], kept: dict[str, list[str]], box: str) -> list[str]:
    return [f"{box}: {layer}" for layer in shown[box] if layer not in kept[box]]


def missing_layers(drawn: dict[str, list[str]]) -> list[str]:
    """The listed layers the drawing leaves out, as ``box: layer``."""
    listed = {box: list(layers) for box, layers in LISTED.items()}
    return [line for box in LISTED for line in _left_out(listed, drawn, box)]


def unlisted_layers(drawn: dict[str, list[str]]) -> list[str]:
    """The drawn layers no architecture test lists for their box, as ``box: layer``."""
    listed = {box: list(layers) for box, layers in LISTED.items()}
    return [line for box in LISTED for line in _left_out(drawn, listed, box)]


def test_the_drawing_shows_every_layer_the_architecture_tests_list() -> None:
    missing = missing_layers(drawn_layers(DRAWING.read_text()))
    assert not missing, f"The core-in-the-middle drawing leaves out these layers: {missing}"


def test_the_drawing_names_no_layer_the_architecture_tests_do_not_list() -> None:
    unlisted = unlisted_layers(drawn_layers(DRAWING.read_text()))
    assert not unlisted, f"The core-in-the-middle drawing names layers no architecture test lists: {unlisted}"


def test_a_layer_left_out_of_the_drawing_is_named() -> None:
    svg = DRAWING.read_text().replace(">voice<", "><").replace(">runtime<", "><")
    assert missing_layers(drawn_layers(svg)) == ["interfaces: voice", "adapters: runtime"]


def test_a_layer_no_test_lists_is_named() -> None:
    svg = DRAWING.read_text().replace(">rest<", ">api<").replace(">providers<", ">machines<")
    assert unlisted_layers(drawn_layers(svg)) == ["interfaces: api", "adapters: machines"]


def test_the_lists_come_from_the_interface_rule_itself() -> None:
    assert LISTED["interfaces"] is rule.INTERFACE_PACKAGES
    assert LISTED["adapters"] is rule.ADAPTER_PACKAGES
