#!/usr/bin/env python3
"""Read the outside-in specification and say what it holds and whether its form is sound.

The pages under ``spec/`` describe what the operator sees, with examples. Each
rule, example and decision has an identifier, and each rule and example
has a status: ``built`` (the product does this and a test proves it) or
``target`` (required, not proven yet). The number of ``target`` examples is the
measured gap between the specification and the product, so the numbers have to
be true, and a page that drops its form would hide a requirement.

A decision is open until the owner settles it. A settled decision says on its
page who settled it and when. On the decisions page every open decision has
its row, and a settled one stands only among the settled ones, so an answer
the owner gave is never asked for again.

``built`` is a claim, so it names its proof. An example fenced ``console`` is
run and compared by ``tests/test_documented_commands.py``. Every other built
example, and every built rule, names the test that proves it, as
``tests/test_x.py::test_name``, and that test has to exist.

    python scripts/spec_pages.py            # print the counts and any fault
    python scripts/spec_pages.py --write    # also rewrite the counts in spec/README.md

``tests/test_spec_examples.py`` runs the same reading as a gate. A test that
proves an example reads the expected text with ``example("CLI-E3")``, so the
page stays the one place the text is written.
"""

from __future__ import annotations

import dataclasses
import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).parent.parent
SPEC = ROOT / "spec"
START_PAGE = SPEC / "README.md"
DECISIONS_PAGE = SPEC / "open-decisions.md"

FENCE = re.compile(r"^```(.*)$")
KNOWN_FENCES = frozenset({"text", "json", "markdown", "console"})
NOT_RUN = re.compile(r"^<!--\s*not run:\s*(.+?)\s*-->\s*$")
CAPTION = re.compile(r"^\*\*Example ([A-Z]+-E\d+)\.\*\* (.+) Status: (built|target)\.$")
LOOSE_CAPTION = re.compile(r"^\*\*Example\b")
RULE = re.compile(r"^\*\*([A-Z]+-R\d+)\*\* `(built|target)` \S")
LOOSE_RULE = re.compile(r"^\*\*[A-Z]+-R\d+\b")
DECISION = re.compile(r"^> \*\*Open decision (OD-[A-Z]+-\d+)\.\*\* \S")
LOOSE_DECISION = re.compile(r"^>?\s*\*\*Open decision\b")
SETTLED = re.compile(r"^> \*\*Settled decision (OD-[A-Z]+-\d+)\.\*\* \S")
LOOSE_SETTLED = re.compile(r"^>?\s*\*\*Settled decision\b")
#: The line in a settled decision's quote that says who settled it, when, and to what.
SETTLED_BY = re.compile(r"^> Settled by the owner on \d{1,2} [A-Z][a-z]+ \d{4}: \S")
#: Any line that says a decision was settled, in that form or not.
SAYS_SETTLED = re.compile(r"^>?\s*Settled by the owner\b")
SETTLED_FORM = "'> Settled by the owner on <day> <Month> <year>: <the answer>.'"
#: The sections of the decisions page: two list the open decisions, one the settled ones.
READ_FIRST = "## Read these first"
OPEN_LIST = "## Every open decision, page by page"
SETTLED_LIST = "## Settled by the owner"
#: A row of a table on the open decisions page, which lists a decision as open.
LISTED_OPEN = re.compile(r"^\| \[(OD-[A-Z]+-\d+)\]\(")
MENTION = re.compile(r"\b(OD-[A-Z]{2,6}-\d+|[A-Z]{2,6}-[RE]\d+)\b")
LINK = re.compile(r"\[[^\]]+\]\(([^)#\s]+)(?:#[^)]*)?\)")
DECLARED_WIDTH = re.compile(r"\b(\d{2,3}) columns\b")
#: A named proof: the file a test is in and the test's name.
PROOF = re.compile(r"([\w./-]*tests/[\w./-]+\.py)::(test_\w+)")
COUNTS_START = "<!-- counts:start -->"
COUNTS_END = "<!-- counts:end -->"
STANDARD_WIDTH = 80
CAPTION_FORM = "'**Example ID.** title. Status: built|target.'"
CAPTION_REACH = 2  # a caption sits on one of the two lines above its fence


@dataclasses.dataclass
class Page:
    """What one page defines, and every fault found in its form."""

    name: str
    rules: dict[str, str] = dataclasses.field(default_factory=dict)
    examples: dict[str, str] = dataclasses.field(default_factory=dict)
    decisions: list[str] = dataclasses.field(default_factory=list)
    #: Decisions the owner has settled: still cited, no longer open.
    settled: list[str] = dataclasses.field(default_factory=list)
    #: The text of each example, by identifier: what a test compares the product with.
    bodies: dict[str, str] = dataclasses.field(default_factory=dict)
    #: Examples fenced console, which the documentation test runs and compares.
    run: set[str] = dataclasses.field(default_factory=set)
    #: The test a rule or example names as its proof, as "tests/x.py::test_y".
    proofs: dict[str, str] = dataclasses.field(default_factory=dict)
    mentions: set[str] = dataclasses.field(default_factory=set)
    faults: list[str] = dataclasses.field(default_factory=list)

    def count(self, kind: str, status: str) -> int:
        """How many rules or examples on this page carry the given status."""
        held = self.rules if kind == "rules" else self.examples
        return sum(1 for value in held.values() if value == status)


def pages() -> list[pathlib.Path]:
    """Every page of the outside-in specification, found rather than listed."""
    return sorted(SPEC.rglob("*.md"))


def _unsettled_form(page: Page, quoted: tuple[str, int]) -> str:
    """The fault for a settled decision whose quote never says who settled it, and when."""
    ident, number = quoted
    said = f"{ident} is settled and does not say when the owner settled it"
    return f"spec/{page.name}:{number}: {said}: {SETTLED_FORM}"


def _settled_outside(where: str, quoted: tuple[str, int] | None) -> str:
    """The fault for a line that says a decision was settled, where no settled decision stands."""
    if quoted is None:
        return f"{where}: a line says a decision was settled, outside any settled decision"
    ident = quoted[0]
    return f"{where}: {ident} is open and says it was settled; it must open '> **Settled decision {ident}.**'"


def read(path: pathlib.Path) -> Page:  # noqa: C901, PLR0912, PLR0915 - one pass over the lines, kept in one place
    """Read one page: what it defines, what it mentions, and where its form is broken."""
    page = Page(name=str(path.relative_to(SPEC)))
    lines = path.read_text(encoding="utf-8").splitlines()
    inside, word, opened_at, limit = False, "", 0, STANDARD_WIDTH
    waiting: tuple[str, str, int] | None = None  # a caption whose block has not opened yet
    shown: str | None = None  # the example whose block is open
    body: list[str] = []
    open_rule: str | None = None  # the rule whose paragraph is being read
    quoted: tuple[str, int] | None = None  # the decision whose quote is being read, and its line
    settling = False  # whether that decision is settled
    said_who = False  # whether a settled decision's quote says who settled it, and when
    for number, line in enumerate(lines, start=1):
        where = f"spec/{page.name}:{number}"
        if quoted and not line.startswith(">"):
            if settling and not said_who:
                page.faults.append(_unsettled_form(page, quoted))
            quoted = None
        fence = FENCE.match(line)
        if fence and not inside:
            inside, word, opened_at, open_rule = True, fence.group(1).strip(), number, None
            if word not in KNOWN_FENCES:
                page.faults.append(f"{where}: a fence must say text, json, markdown or console, not {word!r}")
            marker = NOT_RUN.match(lines[number - 2] if number > 1 else "")
            if word != "console" and not marker:
                page.faults.append(f"{where}: a block that is not run must say so on the line above it")
            if waiting:
                shown, status, at = waiting
                waiting, body = None, []
                if number - at > CAPTION_REACH:
                    page.faults.append(f"{where}: the caption of {shown} is not directly above its block")
                if word == "console":
                    page.run.add(shown)
                    if status != "built":
                        page.faults.append(
                            f"{where}: {shown} is {status}, and a console block is run and compared"
                        )
                elif marker and PROOF.search(marker.group(1)):
                    page.proofs[shown] = "::".join(PROOF.search(marker.group(1)).groups())  # type: ignore[union-attr]
            continue
        if fence and inside:
            if fence.group(1).strip():
                page.faults.append(f"{where}: a fence opens inside the block that began on line {opened_at}")
            if shown:
                page.bodies[shown] = "\n".join(body)
            inside, limit, shown = False, STANDARD_WIDTH, None
            continue
        if inside:
            body.append(line)
            if word in {"text", "console"} and len(line) > limit:
                page.faults.append(f"{where}: the line is {len(line)} columns wide and the limit is {limit}")
            continue
        caption = CAPTION.match(line)
        if caption:
            ident, title, status = caption.groups()
            if ident in page.examples:
                page.faults.append(f"{where}: {ident} is defined twice on this page")
            page.examples[ident] = status
            waiting, open_rule = (ident, status, number), None
            width = DECLARED_WIDTH.search(title)
            limit = int(width.group(1)) if width else STANDARD_WIDTH
            continue
        if LOOSE_CAPTION.match(line):
            page.faults.append(f"{where}: an example caption must read {CAPTION_FORM}")
        rule = RULE.match(line)
        if rule:
            if rule.group(1) in page.rules:
                page.faults.append(f"{where}: {rule.group(1)} is defined twice on this page")
            page.rules[rule.group(1)] = rule.group(2)
            open_rule = rule.group(1)
        elif LOOSE_RULE.match(line):
            page.faults.append(f"{where}: a rule must read '**ID** `built|target` text'")
        elif not line.strip():
            open_rule = None
        proof = PROOF.search(line)
        if open_rule and proof:
            page.proofs[open_rule] = "::".join(proof.groups())
        heading = DECISION.match(line) or SETTLED.match(line)
        if heading:
            if quoted and settling and not said_who:
                page.faults.append(_unsettled_form(page, quoted))
            settling = SETTLED.match(line) is not None
            (page.settled if settling else page.decisions).append(heading.group(1))
            quoted, said_who = (heading.group(1), number), False
        elif LOOSE_DECISION.match(line):
            page.faults.append(f"{where}: an open decision must read '> **Open decision OD-PAGE-n.** text'")
        elif LOOSE_SETTLED.match(line):
            page.faults.append(
                f"{where}: a settled decision must read '> **Settled decision OD-PAGE-n.** text'"
            )
        elif SAYS_SETTLED.match(line):
            if quoted and settling:
                said_who = said_who or SETTLED_BY.match(line) is not None
            else:
                page.faults.append(_settled_outside(where, quoted))
        page.mentions.update(MENTION.findall(line))
        for target in LINK.findall(line):
            if (
                "://" not in target
                and not target.startswith("mailto:")
                and not (path.parent / target).exists()
            ):
                page.faults.append(f"{where}: the link to {target} leads nowhere")
    if quoted and settling and not said_who:
        page.faults.append(_unsettled_form(page, quoted))
    if inside:
        page.faults.append(f"spec/{page.name}:{opened_at}: this block is never closed")
    if waiting:
        page.faults.append(f"spec/{page.name}:{waiting[2]}: {waiting[0]} has a caption and no block")
    return page


def read_all() -> list[Page]:
    """Every page, read."""
    return [read(path) for path in pages()]


def example(ident: str) -> str:
    """The text of one example, exactly as its page shows it.

    A test that proves an example compares the product with this, so the
    expected text is written once, on the page.
    """
    for page in read_all():
        if ident in page.bodies:
            return page.bodies[ident]
    raise KeyError(ident)


def across(read_pages: list[Page]) -> list[str]:
    """Faults that only show when the pages are read together."""
    faults: list[str] = []
    owner: dict[str, str] = {}
    for page in read_pages:
        for ident in [*page.rules, *page.examples, *page.decisions, *page.settled]:
            if ident in owner:
                faults.append(f"{ident} is defined on spec/{owner[ident]} and again on spec/{page.name}")
            owner[ident] = page.name
    for page in read_pages:
        faults.extend(
            f"spec/{page.name} refers to {ident}, which no page defines"
            for ident in sorted(page.mentions - owner.keys())
        )
    if DECISIONS_PAGE.exists():
        faults.extend(_listing(read_pages))
    return faults


def _sections(text: str) -> dict[str, list[str]]:
    """The lines under each second-level heading of a page, by the heading."""
    sections: dict[str, list[str]] = {"": []}
    heading = ""
    for line in text.splitlines():
        if line.startswith("## "):
            heading = line.strip()
            sections.setdefault(heading, [])
        else:
            sections[heading].append(line)
    return sections


def _listing(read_pages: list[Page]) -> list[str]:
    """Faults in how the decisions page lists each decision: the open ones apart from the settled ones.

    An open decision has its row in the list of every open decision. A settled
    one is named among the settled ones, and neither in that list nor among
    the few to read first.
    """
    text = DECISIONS_PAGE.read_text(encoding="utf-8")
    sections = _sections(text)
    name = f"spec/{DECISIONS_PAGE.name}"
    faults = [
        f"{name} has no section {heading!r}"
        for heading in (READ_FIRST, OPEN_LIST, SETTLED_LIST)
        if heading not in sections
    ]
    named = set(MENTION.findall(text))
    rows = {row.group(1) for row in map(LISTED_OPEN.match, sections.get(OPEN_LIST, [])) if row}
    listed_open = rows | set(MENTION.findall("\n".join(sections.get(READ_FIRST, []))))
    listed_settled = set(MENTION.findall("\n".join(sections.get(SETTLED_LIST, []))))
    for page in read_pages:
        where = f"spec/{page.name}"
        faults.extend(
            f"{ident} ({where}) is missing from {name}"
            for ident in [*page.decisions, *page.settled]
            if ident not in named
        )
        faults.extend(
            f"{ident} is open on {where} and has no row among the open decisions on {name}"
            for ident in page.decisions
            if ident in named and ident not in rows
        )
        faults.extend(
            f"{ident} is settled on {where} and still listed as open on {name}"
            for ident in page.settled
            if ident in listed_open
        )
        faults.extend(
            f"{ident} is settled on {where} and missing from the settled ones on {name}"
            for ident in page.settled
            if ident in named and ident not in listed_settled
        )
    return faults


def defines(proof: str) -> bool:
    """Whether the test a proof names really exists: the file is there and defines it."""
    file, _, name = proof.partition("::")
    source = ROOT / file
    if not source.is_file():
        return False
    text = source.read_text(encoding="utf-8")
    return re.search(rf"^(?:async )?def {re.escape(name)}\b", text, re.MULTILINE) is not None


def unproven(read_pages: list[Page]) -> list[str]:
    """Everything marked built that nothing proves.

    A built example fenced console is proven by being run. Every other built
    example, and every built rule, has to name a test, and the test has to exist.
    """
    faults: list[str] = []
    for page in read_pages:
        claimed = [ident for ident, status in page.rules.items() if status == "built"]
        claimed += [i for i, status in page.examples.items() if status == "built" and i not in page.run]
        for ident in claimed:
            proof = page.proofs.get(ident)
            if proof is None:
                faults.append(f"spec/{page.name}: {ident} is marked built and names no test that proves it")
            elif not defines(proof):
                faults.append(
                    f"spec/{page.name}: {ident} names {proof} as its proof, and no such test exists"
                )
    return faults


def counts_table(read_pages: list[Page]) -> str:
    """The table the start page carries: what each page holds, by status."""
    columns = ["Page", "Rules built", "Rules target", "Examples built", "Examples target"]
    columns += ["Open decisions", "Settled decisions"]
    rows = ["| " + " | ".join(columns) + " |", "|---" * len(columns) + "|"]
    totals = [0, 0, 0, 0, 0, 0]
    for page in read_pages:
        numbers = [
            page.count("rules", "built"),
            page.count("rules", "target"),
            page.count("examples", "built"),
            page.count("examples", "target"),
            len(page.decisions),
            len(page.settled),
        ]
        if not any(numbers):
            continue
        totals = [a + b for a, b in zip(totals, numbers, strict=True)]
        rows.append(f"| [{page.name}]({page.name}) | " + " | ".join(str(n) for n in numbers) + " |")
    rows.append("| **All pages** | " + " | ".join(f"**{n}**" for n in totals) + " |")
    return "\n".join(rows)


def counts_on_the_start_page() -> str | None:
    """The counts the start page shows today, or None when it has no counts block."""
    if not START_PAGE.exists():
        return None
    text = START_PAGE.read_text(encoding="utf-8")
    if COUNTS_START not in text or COUNTS_END not in text:
        return None
    return text.split(COUNTS_START, 1)[1].split(COUNTS_END, 1)[0].strip()


def write_counts(table: str) -> bool:
    """Put the true counts on the start page. Says whether there was a block to fill."""
    if counts_on_the_start_page() is None:
        return False
    text = START_PAGE.read_text(encoding="utf-8")
    before, rest = text.split(COUNTS_START, 1)
    after = rest.split(COUNTS_END, 1)[1]
    START_PAGE.write_text(f"{before}{COUNTS_START}\n{table}\n{COUNTS_END}{after}", encoding="utf-8")
    return True


def main() -> int:
    """Print the counts and every fault; with --write, also fill in the start page."""
    read_pages = read_all()
    faults = [fault for page in read_pages for fault in page.faults]
    faults += across(read_pages) + unproven(read_pages)
    table = counts_table(read_pages)
    if "--write" in sys.argv[1:] and not write_counts(table):
        faults.append("spec/README.md has no counts block to fill in")
    print(table)  # noqa: T201
    for fault in faults:
        print(fault)  # noqa: T201
    return 1 if faults else 0


if __name__ == "__main__":
    sys.exit(main())
