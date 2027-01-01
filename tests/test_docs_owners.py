"""``dev-org docs owners``: each heading and design note goes to the module it names most (issue #5766)."""

from __future__ import annotations

import json
from collections import Counter
from typing import TYPE_CHECKING, Any

from dev_org import cli
from dev_org.entries.commands import docs_owners

if TYPE_CHECKING:
    from pathlib import Path

    import pytest

SPEC = """# Fake specification

## Stored records

The records live in `src/dev_org/alpha/` and `dev_org.alpha.store` reads them.
`dev_org.beta` reads them once.

```text
# not a heading, inside a code block
```

## Board reading

`beta/` reads the board; `dev_org.beta.read` keeps the copy.

## Shared words

Both `alpha/` and `beta/` use these words.
"""


def _checkout(root: Path) -> Path:
    """A fake checkout: two declared modules, a three-heading specification and one design note."""
    for name in ("alpha", "beta"):
        folder = root / "src" / "dev_org" / name
        folder.mkdir(parents=True)
        (folder / "module.toml").write_text(f'[module]\nname = "dev_org.{name}"\nuses = []\n')
    (root / "dev-org-specification.md").write_text(SPEC)
    (root / "docs" / "design").mkdir(parents=True)
    (root / "docs" / "design" / "board.md").write_text("# Board\n\nAll of it is in `dev_org.beta`.\n")
    return root


def _run(root: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> dict[str, Any]:
    """``dev-org docs owners --json`` run in ``root``, as the operator would run it."""
    monkeypatch.chdir(root)
    monkeypatch.delenv("DEVORG_ATTEMPT", raising=False)
    assert cli.main(["docs", "owners", "--json"]) == 0
    document: dict[str, Any] = json.loads(capsys.readouterr().out)
    return document


def test_each_heading_and_note_gets_the_module_it_mentions_most(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Criteria 1 and 3: one heading per module, one shared heading, and the note goes to its module."""
    document = _run(_checkout(tmp_path), monkeypatch, capsys)
    owners = {part["title"]: part["owner"] for part in document["parts"]}
    assert owners == {
        "Fake specification": "shared",
        "Stored records": "dev_org.alpha",
        "Board reading": "dev_org.beta",
        "Shared words": "shared",
        "board": "dev_org.beta",
    }
    stored = next(part for part in document["parts"] if part["title"] == "Stored records")
    assert stored["mentions"] == {"dev_org.alpha": 2, "dev_org.beta": 1}


def test_the_output_gives_each_module_the_headings_and_notes_it_owns(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Criterion 2: the document groups the parts by the module that would own them."""
    grouped = _run(_checkout(tmp_path), monkeypatch, capsys)["modules"]
    assert grouped == {
        "dev_org.alpha": {"headings": ["Stored records"], "notes": []},
        "dev_org.beta": {"headings": ["Board reading"], "notes": ["docs/design/board.md"]},
        "shared": {"headings": ["Fake specification", "Shared words"], "notes": []},
    }


def test_a_nested_module_takes_the_mention_of_its_own_folder() -> None:
    """A mention of ``core/quality/`` counts for the inner module, not for ``core``."""
    found = docs_owners.matcher(["dev_org.core", "dev_org.core.observe.quality.quality"])
    text = "see src/dev_org/core/observe/quality/quality/profile.py, dev_org.core.observe.quality.quality and core/"
    assert docs_owners.mentions(text, found) == Counter(
        {"dev_org.core.observe.quality.quality": 2, "dev_org.core": 1}
    )


def test_a_close_race_is_shared() -> None:
    """A module stands out only with twice the runner-up's mentions."""
    assert docs_owners.owner(Counter({"a": 3, "b": 2})) == docs_owners.SHARED
    assert docs_owners.owner(Counter({"a": 4, "b": 2})) == "a"
    assert docs_owners.owner(Counter()) == docs_owners.SHARED


def test_the_plain_output_lists_each_owner_and_its_parts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Without ``--json`` a person reads each owning module, then its headings and notes."""
    monkeypatch.chdir(_checkout(tmp_path))
    monkeypatch.delenv("DEVORG_ATTEMPT", raising=False)
    assert cli.main(["docs", "owners"]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert lines[:3] == ["dev_org.alpha", "  heading Stored records", "dev_org.beta"]
    assert "  note docs/design/board.md" in lines
