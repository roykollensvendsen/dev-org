"""Every rule this project enforces has evidence, and the evidence names it.

A rule here is one line of source marked ``# RULE: what it says``. Three things
have to be true of each, and none of them is true by writing the rule:

* it has a row of its own in ``scripts/mutations.toml``, so something switches it off;
* a test carries the rule's own words as its name;
* switching it off turns *that* test red, which ``scripts/mutate.py`` checks.

The second is what makes the third readable. A mutation breaks whatever it
breaks, and a kill only means something when the test that went red is the one
that names the rule — otherwise a documented example that happened to change can
leave a rule looking guarded while nothing guards it.
"""

import importlib.util
import pathlib
import re

ROOT = pathlib.Path(__file__).parent.parent
MARKER = re.compile(r"^[ \t]*#\s*RULE:\s*(.+?)\s*$")


def _mutate():
    """The mutation runner, loaded by path: scripts/ is not a package."""
    spec = importlib.util.spec_from_file_location("mutate", ROOT / "scripts/mutate.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def marked_rules() -> set[str]:
    """Every rule the source marks, by the words the marker gives it."""
    found = set()
    for source in sorted((ROOT / "src").rglob("*.py")):
        if "tests" in source.relative_to(ROOT / "src").parts:
            continue
        for line in source.read_text().splitlines():
            match = MARKER.search(line)
            if match:
                found.add(match.group(1))
    return found


def rowed_rules() -> set[str]:
    """Every rule the mutation rows claim to switch off, one row file each."""
    return {str(rule["name"]) for rule in _mutate().all_rows()}


def defined_test_names() -> set[str]:
    """Every test function this suite defines.

    Not called ``test_names``: pytest collects anything starting with ``test_``,
    and a helper that returns a set would be reported as a test that forgot to
    assert.
    """
    found = set()
    modules = [*(ROOT / "tests").rglob("test_*.py"), *(ROOT / "src").rglob("test_*.py")]
    for module in sorted(modules):
        found.update(re.findall(r"^(?:async )?def (test_\w+)", module.read_text(), re.MULTILINE))
    return found


def test_every_rule_in_the_source_has_a_row_in_the_mutation_table():
    """Without this the evidence falls behind the code and nobody sees it happen."""
    marked, rowed = marked_rules(), rowed_rules()
    assert marked - rowed == set(), f"marked in the source and never switched off: {marked - rowed}"
    assert rowed - marked == set(), f"a row for a rule no longer in the source: {rowed - marked}"


def test_every_row_sits_where_its_rule_puts_it():
    """A row whose target has moved or vanished would switch off nothing."""
    astray = _mutate().misfiled()
    assert not astray, "; ".join(astray)


MADE_UP_TABLE = """\
# A made-up rule file, shaped like scripts/mutations.toml.

[[rule]]
name = "a gone rule"
file = "src/thing.py"
find = 'return limit'
replace = 'return 0'

[[rule]]
name = "a doubled rule"
file = "src/thing.py"
find = 'append\\(x\\)'
replace = 'pass'

[[rule]]
name = "a sound rule"
file = "src/thing.py"
find = 'if ready:'
replace = 'if False:'
"""

MADE_UP_SOURCE = "def f(x, ready):\n    out.append(x)\n    if ready:\n        out.append(x)\n"


def _made_up_misfiled(tmp_path: pathlib.Path) -> list[str]:
    """What the row check says about the made-up rule file above."""
    (tmp_path / "scripts").mkdir()
    (tmp_path / "src").mkdir()
    table = tmp_path / "scripts/mutations.toml"
    table.write_text(MADE_UP_TABLE)
    (tmp_path / "src/thing.py").write_text(MADE_UP_SOURCE)
    return _mutate().misfiled(table, tmp_path)


def test_a_stale_find_names_its_row_in_the_rule_file(tmp_path):
    """Issue #3307 failed twice because the message named only the source file."""
    gone = _made_up_misfiled(tmp_path)[0]
    assert gone.startswith("a gone rule: ")
    assert "scripts/mutations.toml:6" in gone
    assert "'return limit'" in gone
    assert "matches no line in src/thing.py" in gone
    assert "Point find at the line that now carries the rule, in the same change" in gone


def test_a_find_matching_several_lines_says_so_with_the_lines(tmp_path):
    """A pattern that matches twice may switch off the wrong line."""
    astray = _made_up_misfiled(tmp_path)
    assert len(astray) == 2, astray
    doubled = astray[1]
    assert doubled.startswith("a doubled rule: ")
    assert "scripts/mutations.toml:12" in doubled
    assert "matches 2 lines in src/thing.py" in doubled
    assert "line 2: out.append(x)" in doubled
    assert "line 4: out.append(x)" in doubled


def test_every_rule_has_a_test_named_after_it():
    """A kill is only evidence about a rule when the test that went red names it."""
    name_for = _mutate().test_name_for
    named = defined_test_names()
    missing = sorted(rule for rule in marked_rules() if name_for(rule) not in named)
    wanted = ", ".join(f"{name_for(rule)}()" for rule in missing)
    assert not missing, f"rules with no test named after them — write {wanted}"
