"""The outside-in specification keeps its form, and its counts are true.

The pages under ``spec/`` say what the operator sees, and say it with examples.
Each rule and example carries an identifier and a status: ``built`` when the
product does it and a test proves it, ``target`` when it is required and not
proven yet. The number of ``target`` examples is the measured gap between the
specification and the product, and the start page prints it.

A number nobody checks is a number that drifts, and the repository standard is
that a rule states its mechanism. This test is the mechanism for four rules of
the specification itself:

* ``built`` names its proof. An example fenced ``console`` is run and compared
  by ``tests/test_documented_commands.py``. Every other built example, and
  every built rule, names the test that proves it, and that test exists;
* every rule, example and decision can be cited, so each has one
  identifier, defined once, and every mention of one points at something real;
* every open decision has its row on the decisions page, and a decision the
  owner settled says who settled it and when, and is listed only as settled;
* the counts on the start page are the counts the pages actually hold.

The reading itself lives in ``scripts/spec_pages.py``, so that a writer can run
it by hand and get the same answer the gate gives.
"""

import importlib.util
import pathlib
import sys

ROOT = pathlib.Path(__file__).parent.parent


def _spec_pages():
    """The reader, loaded by path: scripts/ is not a package."""
    name = "spec_pages"
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts/spec_pages.py")
    module = importlib.util.module_from_spec(spec)
    # Registered before it runs: a dataclass looks its own module up by name.
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


READER = _spec_pages()
PAGES = READER.read_all()


def _read_alone(folder, text):
    """Read one made-up page as if it were the whole specification."""
    page = folder / "page.md"
    page.write_text(text)
    original = READER.SPEC
    READER.SPEC = folder
    try:
        return READER.read(page)
    finally:
        READER.SPEC = original


def test_the_specification_has_pages_with_examples():
    """A reader that found no page would otherwise pass by reading nothing."""
    assert PAGES, "no page under spec/; the outside-in specification was moved or removed"
    assert any(page.examples for page in PAGES), "no page under spec/ holds an example"


def test_every_page_keeps_the_form_a_reader_and_a_test_rely_on():
    """One fault is enough: a caption without a status hides whether the product does it."""
    faults = [fault for page in PAGES for fault in page.faults]
    assert not faults, "the specification pages have lost their form:\n" + "\n".join(faults)


def test_every_identifier_is_defined_once_and_every_mention_points_at_one():
    """A rule cited by an issue or a test must be one rule, and it must exist."""
    faults = READER.across(PAGES)
    assert not faults, "identifiers in the specification do not line up:\n" + "\n".join(faults)


def test_everything_marked_built_names_a_proof_that_exists():
    """Built is a claim about the product, and a claim nothing checks is a hope."""
    faults = READER.unproven(PAGES)
    assert not faults, "marked built with nothing to prove it:\n" + "\n".join(faults)


def test_the_counts_on_the_start_page_are_the_counts_the_pages_hold():
    """The gap between specification and product is a number, so it has to be the real one."""
    shown = READER.counts_on_the_start_page()
    assert shown is not None, "spec/README.md has no counts block between its two markers"
    held = READER.counts_table(PAGES)
    assert shown == held, (
        "the counts in spec/README.md are not the counts the pages hold; "
        "run `python scripts/spec_pages.py --write` and commit the result.\n"
        f"the start page shows:\n{shown}\nthe pages hold:\n{held}"
    )


def test_the_reader_reports_a_page_that_breaks_the_form(tmp_path):
    """A gate that cannot fail guards nothing, so each kind of fault is shown to bite."""
    page = _read_alone(
        tmp_path,
        "**Example CLI-E1.** A caption with no status.\n"
        "```text\n$ dev-org status\n```\n"
        "**CLI-R1** A rule with no status.\n"
        "**Example CLI-E2.** Not built, but run. Status: target.\n"
        "```console\n$ true\n```\n"
        "**Example CLI-E3.** Forty columns, 40 columns. Status: target.\n"
        "<!-- not run: target example -->\n"
        "```text\n" + "x" * 41 + "\n```\n"
        "> **Open decision** with no identifier.\n"
        "\n"
        "> **Settled decision** with no identifier.\n"
        "[a link](missing-page.md)\n",
    )
    said = "\n".join(page.faults)
    for expected in (
        "an example caption must read",
        "a block that is not run must say so",
        "a rule must read",
        "CLI-E2 is target, and a console block is run and compared",
        "41 columns wide and the limit is 40",
        "an open decision must read",
        "a settled decision must read",
        "leads nowhere",
    ):
        assert expected in said, f"the reader stayed silent about: {expected}\nit said:\n{said}"


def test_the_reader_reports_what_is_marked_built_without_a_proof(tmp_path):
    """Three ways to claim built: with no proof, with a proof that is not there, and honestly."""
    here = "tests/test_spec_examples.py::test_the_reader_reports_what_is_marked_built_without_a_proof"
    page = _read_alone(
        tmp_path,
        "**CLI-R1** `built` A rule that names nothing.\n"
        "\n"
        "**CLI-R2** `built` A rule that names a test nobody wrote.\n"
        "Proven by `tests/test_spec_examples.py::test_nobody_wrote_this`.\n"
        "\n"
        "**CLI-R3** `built` A rule that names a real test.\n"
        f"Proven by `{here}`.\n"
        "\n"
        "**Example CLI-E1.** Built, with nothing to show for it. Status: built.\n"
        "<!-- not run: it only says so -->\n"
        "```text\nnothing\n```\n"
        "**Example CLI-E2.** Built, and a test compares it. Status: built.\n"
        f"<!-- not run: proven by {here} -->\n"
        "```text\nsomething\n```\n"
        "**Example CLI-E3.** Built, and run. Status: built.\n"
        "```console\n$ true\n```\n",
    )
    assert not page.faults, "\n".join(page.faults)
    said = "\n".join(READER.unproven([page]))
    assert "CLI-R1 is marked built and names no test" in said
    assert "CLI-R2 names tests/test_spec_examples.py::test_nobody_wrote_this as its proof" in said
    assert "CLI-E1 is marked built and names no test" in said
    for honest in ("CLI-R3", "CLI-E2", "CLI-E3"):
        assert honest not in said, f"{honest} has a proof and was reported anyway:\n{said}"


def test_a_settled_decision_says_who_settled_it_and_when(tmp_path):
    """An answer the owner gave is marked as one wherever it stands on the page, so it is not asked again."""
    page = _read_alone(
        tmp_path,
        "> **Settled decision OD-CLI-1.** What `dev-org` prints with no\n"
        "> command, asked over two lines.\n"
        "> Settled by the owner on 4 December 2026: the default.\n"
        "> Default: the status overview. Alternative: the help text.\n"
        "\n"
        "> **Settled decision OD-CLI-2.** Whether the daily commands are\n"
        "> renamed now, asked over two lines.\n"
        "> Default: rename now. Alternative: keep today's names.\n"
        "\n"
        "A paragraph after the quote.\n"
        "\n"
        "> **Settled decision OD-CLI-3.** A quote that runs into the next one.\n"
        "> Default: one. Alternative: two.\n"
        "> **Settled decision OD-CLI-4.** The next one, which says when.\n"
        "> Settled by the owner on 5 December 2026: the alternative.\n"
        "\n"
        "> **Open decision OD-CLI-5.** Still open, and says it was settled.\n"
        "> Settled by the owner on 4 December 2026: the default.\n"
        "\n"
        "> Settled by the owner on 4 December 2026: the default.\n"
        "\n"
        "> **Settled decision OD-CLI-6.** The last on the page, and it never says when.\n",
    )
    assert page.settled == ["OD-CLI-1", "OD-CLI-2", "OD-CLI-3", "OD-CLI-4", "OD-CLI-6"]
    assert page.decisions == ["OD-CLI-5"], "a settled decision was counted as open, or the reverse"
    said = "\n".join(page.faults)
    for expected in (
        "page.md:6: OD-CLI-2 is settled and does not say when the owner settled it",
        "page.md:12: OD-CLI-3 is settled and does not say when the owner settled it",
        "page.md:18: OD-CLI-5 is open and says it was settled",
        "page.md:20: a line says a decision was settled, outside any settled decision",
        "page.md:22: OD-CLI-6 is settled and does not say when the owner settled it",
    ):
        assert expected in said, f"the reader stayed silent about: {expected}\nit said:\n{said}"
    for honest in ("OD-CLI-1", "OD-CLI-4"):
        assert honest not in said, f"{honest} says when it was settled and was reported anyway:\n{said}"
    assert len(page.faults) == 5, f"a fault was reported twice, or one too many:\n{said}"


def test_the_decisions_page_lists_the_open_ones_apart_from_the_settled_ones(tmp_path):
    """An open decision has its row there; a settled one stands only among the settled ones."""
    page = _read_alone(
        tmp_path,
        "> **Settled decision OD-CLI-1.** Settled, and still in the table of open ones.\n"
        "> Settled by the owner on 4 December 2026: the default.\n"
        "\n"
        "> **Settled decision OD-CLI-2.** Settled, and still among those to read first.\n"
        "> Settled by the owner on 4 December 2026: the default.\n"
        "\n"
        "> **Settled decision OD-CLI-3.** Settled, named, and not among the settled ones.\n"
        "> Settled by the owner on 4 December 2026: the default.\n"
        "\n"
        "> **Settled decision OD-CLI-4.** Settled, and never named on the decisions page.\n"
        "> Settled by the owner on 4 December 2026: the default.\n"
        "\n"
        "> **Settled decision OD-CLI-5.** Settled, and listed where it belongs.\n"
        "> Settled by the owner on 4 December 2026: the default.\n"
        "\n"
        "> **Open decision OD-CLI-6.** Open, with its row.\n"
        "\n"
        "> **Open decision OD-CLI-7.** Open, named, and without a row.\n",
    )
    assert not page.faults, "\n".join(page.faults)
    listing = tmp_path / "open-decisions.md"
    listing.write_text(
        "OD-CLI-3 and OD-CLI-7 are named here, above every list.\n"
        "\n"
        "## Read these first\n"
        "\n"
        "- OD-CLI-2, settled and still here, and OD-CLI-6.\n"
        "\n"
        "## Every open decision, page by page\n"
        "\n"
        "### The command line\n"
        "\n"
        "| Decision | Question | Default | Alternative |\n"
        "|---|---|---|---|\n"
        "| [OD-CLI-1](page.md) | Settled | The default | The alternative |\n"
        "| [OD-CLI-6](page.md) | Open | The default | The alternative |\n"
        "\n"
        "## Settled by the owner\n"
        "\n"
        "1. OD-CLI-1, OD-CLI-2 and OD-CLI-5.\n"
    )
    original = READER.DECISIONS_PAGE
    READER.DECISIONS_PAGE = listing
    try:
        faults = "\n".join(READER.across([page]))
        listing.write_text("A page with no sections, which names OD-CLI-1.\n")
        bare = "\n".join(READER.across([page]))
    finally:
        READER.DECISIONS_PAGE = original
    for expected in (
        "OD-CLI-1 is settled on spec/page.md and still listed as open on spec/open-decisions.md",
        "OD-CLI-2 is settled on spec/page.md and still listed as open",
        "OD-CLI-3 is settled on spec/page.md and missing from the settled ones",
        "OD-CLI-4 (spec/page.md) is missing from spec/open-decisions.md",
        "OD-CLI-7 is open on spec/page.md and has no row among the open decisions",
    ):
        assert expected in faults, f"the reader stayed silent about: {expected}\nit said:\n{faults}"
    for honest in ("OD-CLI-5", "OD-CLI-6"):
        assert honest not in faults, f"{honest} is listed where it belongs and was reported:\n{faults}"
    assert "spec/open-decisions.md has no section '## Read these first'" in bare
    assert "| 0 | 0 | 0 | 0 | 2 | 5 |" in READER.counts_table([page])


def test_an_example_is_read_back_exactly_as_the_page_shows_it(tmp_path):
    """A test that proves an example compares the product with the page, not with a copy of it."""
    page = _read_alone(
        tmp_path,
        "**Example CLI-E7.** Two lines, the second indented. Status: target.\n"
        "<!-- not run: target example -->\n"
        "```text\nrunning   1\n  #13   checkout\n```\n",
    )
    assert page.bodies == {"CLI-E7": "running   1\n  #13   checkout"}
