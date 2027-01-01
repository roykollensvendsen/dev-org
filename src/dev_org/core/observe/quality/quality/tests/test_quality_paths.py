"""The profile's allowed paths between layers, and the pull request's warning (issue #3326)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.adapters.agents.quality_python import PythonAdapter
from dev_org.core.observe.quality.quality import measure as quality
from dev_org.core.observe.quality.quality import paths
from dev_org.core.observe.quality.quality.profile import Profile, from_table

if TYPE_CHECKING:
    from pathlib import Path

RULES = {
    "layers": {"low": 0, "mid": 1, "top": 2},
    "members": {"low": "low", "mid": "mid", "top": "top"},
    "paths": {"low": [], "mid": ["low"], "top": ["mid"]},
}
BASE = {"low.py": "X = 1\n", "mid.py": "from dev_org import low\n", "top.py": "from dev_org import mid\n"}
HEAD = BASE | {"top.py": "from dev_org import mid, low\n"}


def _measure(tmp_path: Path, name: str, files: dict[str, str], profile: Profile) -> dict:
    root = tmp_path / name / "dev_org"
    root.mkdir(parents=True)
    for file, text in files.items():
        (root / file).write_text(text)
    return quality.measure(root, adapter=PythonAdapter(), profile=profile)


def test_the_profile_reads_the_allowed_paths_per_layer() -> None:
    profile = from_table(RULES)
    assert profile.paths == {"low": (), "mid": ("low",), "top": ("mid",)}
    assert from_table({"layers": {"a": 0}}).paths == {}


def test_the_clean_profile_keeps_the_core_off_the_adapters() -> None:
    profile = Profile()
    assert "agents" not in profile.paths["core"]
    assert "core" not in profile.paths["commands"]
    assert "service" in profile.paths["tui"]


def test_the_measure_lists_each_import_that_breaks_the_paths(tmp_path: Path) -> None:
    doc = _measure(tmp_path, "head", HEAD, from_table(RULES))
    assert [(e["from"], e["to"], e["from_layer"], e["to_layer"]) for e in doc[paths.FIELD]] == [
        ("top", "low", "top", "low")
    ]


def test_a_change_adding_a_rule_break_gets_a_warning_comment(tmp_path: Path) -> None:
    profile = from_table(RULES)
    base = _measure(tmp_path, "base", BASE, profile)
    head = _measure(tmp_path, "head", HEAD, profile)
    text = paths.comment(base, head)
    assert text is not None
    assert text.startswith(paths.MARKER)
    assert "`top` -> `low`: the top layer may not import the low layer" in text
    assert paths.comment(head, head) is None
    assert paths.status(base, head).startswith("This change adds 1 layer rule breaks")


def test_a_profile_without_path_rules_gives_no_comment_and_says_so(tmp_path: Path) -> None:
    profile = from_table({k: v for k, v in RULES.items() if k != "paths"} | {"paths": {}})
    base = _measure(tmp_path, "base", BASE, profile)
    head = _measure(tmp_path, "head", HEAD, profile)
    assert head[paths.FIELD] is None
    assert paths.comment(base, head) is None
    assert paths.status(base, head) == paths.NOT_SET_UP
    assert "not set up" in paths.NOT_SET_UP
